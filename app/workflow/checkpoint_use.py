"""Find explicit checkpoint selections on paths to image outputs."""

from app.setup.assets import CHECKPOINT
from app.workflow.canvas import canvas_sources
from app.workflow.tune_graph import reference
from app.workflow.workflow_defaults import get_widget

IMAGE_OUTPUTS = {
    "SaveImage",
    "PreviewImage",
    "SaveAnimatedPNG",
    "SaveAnimatedWEBP",
    "SaveVideo",
}
CHECKPOINT_LOADERS = {
    "CheckpointLoaderSimple",
    "CheckpointLoader",
    "unCLIPCheckpointLoader",
}


def canvas_widget(node, name):
    if node["type"] in ("CheckpointLoader", "unCLIPCheckpointLoader"):
        # The full loader's first widget is its config, followed by the model.
        values = node.get("widgets_values", ())
        if isinstance(values, dict):
            return values.get(name)
        index = 1 if node["type"] == "CheckpointLoader" else 0
        return values[index] if len(values) > index else None
    return get_widget(node, name)


def primitive_value(node, *, modes=(0,)):
    if (
        node is not None
        and node["type"] == "PrimitiveNode"
        and node.get("mode", 0) in modes
    ):
        values = node.get("widgets_values")
        if isinstance(values, list) and values:
            return values[0]


def output_dependencies(workflow, outputs, *, trace_unknown_switches=True):
    canvas = "nodes" in workflow
    if canvas:
        nodes = {node["id"]: node for node in workflow["nodes"]}
        kind = "type"
        # Comfy CLI follows input link IDs even if a canvas has stale reverse slots.
        source = canvas_sources(workflow)

        def inputs(node):
            return {
                slot["name"]: parent["id"]
                for slot in node.get("inputs", ())
                if slot.get("link") is not None
                and (parent := source(node, slot["name"])) is not None
            }

        def value(node, name, upstream):
            if name not in upstream:
                return canvas_widget(node, name)
            return primitive_value(nodes[upstream[name]])

    else:
        nodes = workflow
        kind = "class_type"

        def inputs(node):
            return {
                name: parent
                for name, value in node.get("inputs", {}).items()
                if (parent := reference(value)) is not None
            }

        def value(node, name, upstream):
            if name not in upstream:
                return node.get("inputs", {}).get(name)

    pending = [key for key, node in nodes.items() if node.get(kind) in outputs]
    seen = set()
    while pending:
        key = pending.pop()
        if key in seen or key not in nodes:
            continue
        seen.add(key)
        node = nodes[key]
        mode = node.get("mode", 0) if canvas else 0
        if mode == 2:
            continue
        try:
            upstream = inputs(node)
            if mode != 4:
                node_type = node.get(kind)
                selected = (
                    value(node, "ckpt_name", upstream)
                    if node_type in CHECKPOINT_LOADERS
                    else None
                )
                if node_type == "ComfySwitchNode":
                    switch = value(node, "switch", upstream)
                    if type(switch) is bool:
                        upstream.pop("on_false" if switch else "on_true", None)
                    elif not trace_unknown_switches:
                        upstream.pop("on_true", None)
                        upstream.pop("on_false", None)
                yield node, selected
        except (KeyError, IndexError, StopIteration, TypeError, ValueError):
            # Invalid links or widget layouts are handled by normal workflow validation.
            continue
        pending.extend(upstream.values())


def uses_builtin_checkpoint(
    workflow, outputs=IMAGE_OUTPUTS, *, trace_unknown_switches=True
):
    return any(
        checkpoint == CHECKPOINT.name
        for _, checkpoint in output_dependencies(
            workflow, outputs, trace_unknown_switches=trace_unknown_switches
        )
    )
