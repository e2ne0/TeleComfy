"""Discover available ComfyUI models and resolve workflow model choices."""

import json
from copy import deepcopy
from hashlib import blake2s
from http.client import HTTPException
from zlib import crc32

from app.comfy import state
from app.comfy.api import ComfyError, request_json
from app.comfy.desktop import DesktopError, node_options, without_inactive_hires
from app.comfy.folders import verify_desktop
from app.comfy.process import preview_workflow
from app.setup.assets import CHECKPOINT
from app.workflow.canvas import TUNE_RESULT, canvas_sources, graph_nodes
from app.workflow.checkpoint_use import (
    CHECKPOINT_LOADERS,
    IMAGE_OUTPUTS,
    canvas_widget,
    output_dependencies,
    primitive_value,
    uses_builtin_checkpoint,
)
from app.workflow.upscale import (
    apply_upscalers,
    dynamic_upscaler,
    upscale_assignments,
    upscale_names,
)
from app.workflow.workflow_defaults import (
    CHECKPOINT_PLACEHOLDER,
    SHIPPED_NODES,
    UPSCALER_PLACEHOLDER,
    find_node,
    get_widget,
    set_widget,
    upscale_loaders,
)


def load_workflow(path=None):
    return json.loads((path or state.WORKFLOW).read_text(encoding="utf-8"))


def used_nodes(graph, name, outputs=("SaveImage",)):
    """Return the nodes of one kind that feed the requested output types."""
    pending = [key for kind in outputs for key in graph_nodes(graph, kind)]
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen or key not in graph:
            continue
        seen.add(key)
        for value in graph[key]["inputs"].values():
            if isinstance(value, list) and value and isinstance(value[0], str):
                pending.append(value[0])
    return [graph[key] for key in seen if graph[key]["class_type"] == name]


def custom_checkpoint_outputs(workflow):
    if "nodes" in workflow:
        kinds = {node["type"] for node in workflow["nodes"]}
    else:
        kinds = {node["class_type"] for node in workflow.values()}
    custom = (
        kinds - IMAGE_OUTPUTS - SHIPPED_NODES - CHECKPOINT_LOADERS - {"PrimitiveNode"}
    )
    return {kind for kind in custom if uses_builtin_checkpoint(workflow, {kind})}


def uses_builtin_checkpoint_in_custom_output(workflow):
    """Confirm custom outputs, or return None if their catalog is indeterminate."""
    if not (candidates := custom_checkpoint_outputs(workflow)):
        return False
    try:
        catalog = (
            verify_desktop().catalog()
            if state.desktop_mode()
            else request_json(
                f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/object_info", timeout=5
            )
        )
    except (
        HTTPException,
        OSError,
        AttributeError,
        ValueError,
        DesktopError,
        ComfyError,
    ):
        return None
    if not isinstance(catalog, dict):
        return None
    declared = [
        entry.get("output_node") if isinstance(entry, dict) else None
        for entry in (catalog.get(kind) for kind in candidates)
    ]
    if any(value is True for value in declared):
        return True
    if all(value is False for value in declared):
        return False
    return None


def native_checkpoint_subgraphs(workflow):
    definitions = workflow.get("definitions")
    if not isinstance(definitions, dict) or "nodes" not in workflow:
        return {}
    subgraphs = definitions.get("subgraphs")
    if not isinstance(subgraphs, list) or not subgraphs:
        return {}
    try:
        definitions = {definition["id"]: definition for definition in subgraphs}
        definition_types = set(definitions)
        root_types = {node["type"] for node in workflow["nodes"]}
        # Only expand checkpoint subgraphs and TeleChant's standard image pipeline.
        standard = (
            SHIPPED_NODES | IMAGE_OUTPUTS | CHECKPOINT_LOADERS | {"PrimitiveNode"}
        )
        if (
            not root_types & definition_types
            or root_types - standard - definition_types
        ):
            return {}
        if any(
            node["type"] not in CHECKPOINT_LOADERS | definition_types
            for definition in subgraphs
            for node in definition["nodes"]
        ):
            return {}
        return definitions
    except (KeyError, TypeError, ValueError):
        return {}


def native_output_sources(definition):
    nodes = definition["nodes"]
    if "outputs" not in definition:
        return nodes
    output_links = {link for slot in definition["outputs"] for link in slot["linkIds"]}
    origin = {
        edge["origin_id"] for edge in definition["links"] if edge["id"] in output_links
    }
    return [node for node in nodes if node["id"] in origin]


def possible_native_checkpoints(definitions):
    possible = set()
    dependencies = {}
    for key, definition in definitions.items():
        try:
            for node in native_output_sources(definition):
                if node.get("mode", 0) in (2, 4):
                    continue
                if node["type"] in definitions:
                    dependencies.setdefault(key, set()).add(node["type"])
                elif (
                    not any(
                        slot["name"] == "ckpt_name" and slot.get("link") is not None
                        for slot in node.get("inputs", ())
                    )
                    and canvas_widget(node, "ckpt_name") == CHECKPOINT.name
                ):
                    possible.add(key)
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    while related := {
        key
        for key, upstream in dependencies.items()
        if key not in possible and upstream & possible
    }:
        possible.update(related)
    return possible


def native_checkpoint_input(instance, definition, source):
    """Match a Primitive to an exported checkpoint widget on a native output path."""
    try:
        # Comfy CLI 1.33.0 substitutes even muted Primitives into exported inputs.
        if (
            not definition.get("outputs")
            or primitive_value(source(instance, "ckpt_name"), modes=(0, 2))
            != CHECKPOINT.name
        ):
            return False
        sources = native_output_sources(definition)
        if len(sources) != 1:
            return False
        (loader,) = sources
        if loader["type"] not in CHECKPOINT_LOADERS or loader.get("mode", 0) != 0:
            return False
        exposed = definition["inputs"]
        incoming = {edge["id"]: edge for edge in definition["links"]}
        input_id = definition["inputNode"]["id"]
        for target_slot, slot in enumerate(loader.get("inputs", ())):
            if slot["name"] != "ckpt_name" or slot.get("type") != "COMBO":
                continue
            edge = incoming.get(slot.get("link"))
            if not edge or (
                edge["origin_id"] != input_id
                or edge["target_id"] != loader["id"]
                or edge["target_slot"] != target_slot
            ):
                continue
            index = edge["origin_slot"]
            if type(index) is not int or not 0 <= index < len(exposed):
                continue
            root_slot, public_slot = instance["inputs"][index], exposed[index]
            if (
                root_slot["name"] == public_slot["name"] == "ckpt_name"
                and root_slot.get("type") == public_slot.get("type") == "COMBO"
                and edge["id"] in public_slot["linkIds"]
            ):
                return True
    except (KeyError, IndexError, StopIteration, TypeError, ValueError):
        pass
    return False


def has_native_checkpoint_candidate(workflow, definitions, reachable):
    if not reachable:
        return False
    possible = possible_native_checkpoints(definitions)
    source = canvas_sources(workflow)
    return any(
        instance["type"] in possible
        or native_checkpoint_input(instance, definitions[instance["type"]], source)
        for instance in reachable
    )


def reachable_checkpoint_subgraphs(workflow, definitions):
    if not definitions:
        return []
    return [
        node
        for node, _ in output_dependencies(workflow, IMAGE_OUTPUTS)
        if node["type"] in definitions
    ]


def has_possible_builtin_checkpoint(workflow):
    """Find exact candidates for further inspection without contacting ComfyUI."""
    if uses_builtin_checkpoint(workflow) or custom_checkpoint_outputs(workflow):
        return True
    definitions = native_checkpoint_subgraphs(workflow)
    return has_native_checkpoint_candidate(
        workflow, definitions, reachable_checkpoint_subgraphs(workflow, definitions)
    )


def uses_builtin_checkpoint_in_native_subgraph(workflow):
    """Inspect a supported canvas, or return None if an exact candidate cannot be inspected."""
    if not (definitions := native_checkpoint_subgraphs(workflow)):
        return False
    if not (reachable := reachable_checkpoint_subgraphs(workflow, definitions)):
        return False
    try:
        preview_input = deepcopy(workflow)
        for node in preview_input["nodes"]:
            if node["type"] == "CLIPTextEncode":
                set_widget(node, "text", "")
        graph = preview_workflow(preview_input)
        # Linked or custom switches can select a branch only at execution time.
        return uses_builtin_checkpoint(graph, trace_unknown_switches=False)
    except (
        AttributeError,
        ComfyError,
        DesktopError,
        HTTPException,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ):
        if has_native_checkpoint_candidate(workflow, definitions, reachable):
            return None
        return False


def host_models():
    """Return the checkpoint and the upscalers of the host's own workflow."""
    try:
        workflow = load_workflow()
        node = find_node(workflow, "CheckpointLoaderSimple")
        upscalers = {
            loader["id"]: get_widget(loader, "model_name")
            for loader in upscale_loaders(workflow, include_custom_outputs=True)
        }
        return get_widget(node, "ckpt_name"), upscalers
    except (OSError, LookupError, StopIteration, TypeError, ValueError):
        return None, {}


def short_name(name):
    """Fit a model name into a message, which has a limited length."""
    return name if len(name) <= 200 else f"{name[:100]}…{name[-99:]}"


def use_available_models(workflow, progress):
    """Use the host's models if ComfyUI no longer has the ones that a group chose.

    Settings do not change, so a model that comes back is used again. Images keep the
    checkpoint of their source, so a missing one is reported instead.
    """
    canvas = "nodes" in workflow
    if canvas:
        loaders = [
            n for n in workflow["nodes"] if n["type"] == "CheckpointLoaderSimple"
        ]
        if len(loaders) != 1:
            loaders = []  # Not a workflow that the Bot fills in.
        tuned = (workflow.get("extra") or {}).get(TUNE_RESULT) is True or getattr(
            progress, "fixed_models", False
        ) is True
        names = [get_widget(node, "ckpt_name") for node in loaders]
    else:
        tuned = True
        names = [
            node["inputs"].get("ckpt_name")
            for node in used_nodes(workflow, "CheckpointLoaderSimple")
        ]
    checkpoints = online_checkpoints() if names else None
    desktop = state.desktop_mode()

    def required_upscalers():
        required = set(upscale_names(workflow))
        if desktop and not canvas:
            required.update(
                node["inputs"]["model_name"]
                for node in used_nodes(
                    workflow, "UpscaleModelLoader", ("PreviewImage",)
                )
            )
        return required

    models = required_upscalers()
    upscalers = online_upscalers() if models else None
    progress.check()  # A press on Cancel comes before any problem with a model.
    missing = [
        name for name in names if checkpoints is not None and name not in checkpoints
    ]
    if missing and desktop and not checkpoints:
        raise ComfyError("setup_desktop_models")
    if missing and tuned:
        raise ComfyError("source_model_missing", model=short_name(str(missing[0])))
    notes = []

    def note(key, old, new):
        text = progress.tr(key, old=short_name(old), new=short_name(new))
        if text not in notes:
            notes.append(text)

    checkpoint, host_upscalers = (None, {}) if tuned else host_models()
    if missing:
        if checkpoint not in checkpoints:
            raise ComfyError("host_model_missing", model=short_name(missing[0]))
        set_widget(loaders[0], "ckpt_name", checkpoint)
        note("model_replaced", missing[0], checkpoint)
    if upscalers is not None:
        retained = set()
        if desktop and set(upscale_names(workflow)).difference(upscalers):
            plain = without_inactive_hires(workflow)
            if plain is not workflow:
                if not canvas:
                    # A consumer outside the optional branch can keep its loader.
                    retained.update(
                        name
                        for key, name in upscale_assignments(workflow).items()
                        if key in plain
                    )
                workflow.clear()
                workflow.update(plain)
        if not tuned:
            for node in upscale_loaders(workflow, include_custom_outputs=True):
                chosen = get_widget(node, "model_name")
                if chosen in upscalers:
                    continue
                if desktop and chosen != UPSCALER_PLACEHOLDER:
                    continue
                default = host_upscalers.get(node["id"])
                if default not in upscalers:
                    if desktop:
                        raise ComfyError(
                            "setup_desktop_option", option=progress.tr("setup_upscaler")
                        )
                    raise ComfyError("host_upscaler_missing", model=short_name(chosen))
                set_widget(node, "model_name", default)
                note("upscaler_replaced", chosen, default)
        if not (required_upscalers() | retained).issubset(upscalers):
            if desktop:
                raise ComfyError(
                    "setup_desktop_option", option=progress.tr("setup_upscaler")
                )
            raise ComfyError("upscale_model_missing")
    if notes:  # The check of a finished image must not clear them.
        progress.note = "\n".join(notes)


def restore_hires_upscalers(graph, template):
    """Resolve inherited loaders against the current workflow, not the old image."""
    current = {
        key: None if name == UPSCALER_PLACEHOLDER else name
        for key, name in upscale_assignments(template).items()
    }
    fallback = dynamic_upscaler(template)
    has_current = any(current.values()) or fallback is not None
    for key, original in upscale_assignments(graph).items():
        name = current.get(key) or fallback
        if not name and not has_current and original != UPSCALER_PLACEHOLDER:
            name = original
        if not name:
            raise ComfyError("upscale_model_choose")
        graph[key]["inputs"]["model_name"] = name


def use_current_upscalers(graph, model):
    """Give an older image the upscaler of the settings, or else of the workflow."""
    if not model and "nodes" not in graph:
        try:
            template = load_workflow()
            current, fallback = upscale_assignments(template), dynamic_upscaler(
                template
            )
        except (OSError, LookupError, AttributeError, TypeError, ValueError):
            return  # The image still has its own.
        for key in upscale_assignments(graph):
            name = current.get(key, UPSCALER_PLACEHOLDER)
            if name == UPSCALER_PLACEHOLDER:
                name = fallback
            if name:
                graph[key]["inputs"]["model_name"] = name
            elif any(name != UPSCALER_PLACEHOLDER for name in current.values()):
                raise ComfyError("upscale_model_choose")  # There are several.
    apply_upscalers(graph, model)


def host_upscaler():
    """Return the upscaler of the host's workflow, even for an image without one."""
    try:
        return dynamic_upscaler(load_workflow())
    except (OSError, LookupError, TypeError, ValueError):
        return None


def desktop_options(node, field):
    try:
        return node_options(verify_desktop().catalog(), node, field)
    except (ComfyError, DesktopError):
        return None


def online_checkpoints():
    if state.desktop_mode():
        return desktop_options("CheckpointLoaderSimple", "ckpt_name")
    try:
        info = request_json(
            f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/object_info/CheckpointLoaderSimple",
            timeout=5,
        )
        names = info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
        if not isinstance(names, list) or not all(
            isinstance(name, str) for name in names
        ):
            return None
        return names
    except (HTTPException, OSError, KeyError, IndexError, TypeError, ValueError):
        return None


def checkpoints():
    """代號：模型檔名。按鈕資料上限 64 bytes，檔名可能太長，所以用代號。"""
    names = online_checkpoints()
    if names is None and state.desktop_mode():
        return {}
    if names is None:
        names = sorted(
            str(path.relative_to(state.CHECKPOINTS))
            for path in state.CHECKPOINTS.rglob("*")
            if path.suffix in (".safetensors", ".ckpt")
            and not path.name.startswith(".")
        )
        # Extra model folders are unknown until ComfyUI runs.
        try:
            node = find_node(load_workflow(), "CheckpointLoaderSimple")
            current = get_widget(node, "ckpt_name")
        except (OSError, LookupError, TypeError, ValueError):
            current = CHECKPOINT_PLACEHOLDER
        if current not in (*names, CHECKPOINT_PLACEHOLDER):
            names.append(current)
    return {f"{crc32(name.encode()):08x}": name for name in names}


def online_upscalers():
    if state.desktop_mode():
        return desktop_options("UpscaleModelLoader", "model_name")
    try:
        info = request_json(
            f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/object_info/UpscaleModelLoader",
            timeout=5,
        )
        entry = info["UpscaleModelLoader"]["input"]["required"]["model_name"]
        names = entry[0] if isinstance(entry[0], list) else entry[1]["options"]
        if isinstance(names, list) and all(isinstance(name, str) for name in names):
            return tuple(dict.fromkeys(names))
    except (HTTPException, OSError, KeyError, IndexError, TypeError, ValueError):
        pass
    return None


def upscaler_id(name):
    return blake2s(name.encode(), digest_size=8).hexdigest()


def selected_upscaler(key):
    return next(
        (name for name in online_upscalers() or () if upscaler_id(name) == key), None
    )
