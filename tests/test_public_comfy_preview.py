"""Compare the filter's dynamic prompt evaluation with the public CLI."""

import os
import socket
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, patch

from app.comfy import comfy_launch, models, process, state
from app.comfy.api import ComfyError
from app.comfy.comfy_launch import LaunchPlan
from app.comfy.process import preview_workflow, public_manager_state
from app.setup.assets import CHECKPOINT
from app.workflow.checkpoint_use import uses_builtin_checkpoint
from app.workflow.prompts import process_dynamic_prompt, settle_prompt
from tests.public_comfy import catalog_server, read_only_server

TEXT_WIDGET = {
    "CLIPTextEncode": {
        "name": "CLIPTextEncode",
        "input": {"required": {"text": ["STRING", {"dynamicPrompts": True}]}},
        "input_order": {"required": ["text"]},
        "output": ["CONDITIONING"],
        "output_node": True,
    }
}


def canvas(nodes):
    return {
        "nodes": [
            {
                "id": index,
                "type": "CLIPTextEncode",
                "mode": 0,
                "widgets_values": [text],
                "inputs": [],
                "outputs": [],
            }
            for index, text in enumerate(nodes, 1)
        ],
        "links": [],
    }


class PromptPreviewTest(unittest.TestCase):
    def test_checkpoint_branch_follows_a_boolean_primitive_as_public_cli_does(self):
        graph_nodes = [
            ("CheckpointLoaderSimple", [], [CHECKPOINT.name]),
            ("CheckpointLoaderSimple", [], ["ordinary.safetensors"]),
            (
                "ComfySwitchNode",
                [("on_true", 1), ("on_false", 2), ("switch", 3)],
                [True],
            ),
            ("PrimitiveNode", [], [False]),
            ("PreviewImage", [("images", 4)], []),
        ]
        workflow = {
            "nodes": [
                {
                    "id": index,
                    "type": kind,
                    "mode": 0,
                    "inputs": [{"name": name, "link": link} for name, link in inputs],
                    "outputs": [],
                    "widgets_values": widgets,
                }
                for index, (kind, inputs, widgets) in enumerate(graph_nodes, 1)
            ],
            "links": [
                [1, 1, 0, 3, 0, "MODEL"],
                [2, 2, 0, 3, 1, "MODEL"],
                [3, 4, 0, 3, 2, "BOOLEAN"],
                [4, 3, 0, 5, 0, "MODEL"],
            ],
        }
        switch = workflow["nodes"][2]
        switch["inputs"][2].update(type="BOOLEAN", widget={"name": "switch"})
        workflow["nodes"][3]["outputs"] = [{"type": "BOOLEAN", "links": [3]}]
        catalog = {
            "CheckpointLoaderSimple": {
                "input": {
                    "required": {
                        "ckpt_name": [[CHECKPOINT.name, "ordinary.safetensors"]]
                    }
                },
                "input_order": {"required": ["ckpt_name"]},
                "output": ["MODEL", "CLIP", "VAE"],
            },
            "ComfySwitchNode": {
                "input": {"required": {"switch": ["BOOLEAN", {"default": True}]}},
                "input_order": {"required": ["switch"]},
                "output": ["MODEL"],
            },
            "PreviewImage": {
                "input": {"required": {"images": ["IMAGE"]}},
                "input_order": {"required": ["images"]},
                "output_node": True,
            },
        }
        with (
            tempfile.TemporaryDirectory() as directory,
            catalog_server(self, Path(directory) / "ComfyUI", catalog) as calls,
        ):
            for selected in (False, True):
                workflow["nodes"][3]["widgets_values"] = [selected]
                before = deepcopy(workflow)
                prompt = preview_workflow(workflow)
                self.assertIs(prompt["3"]["inputs"]["switch"], selected)
                self.assertIs(uses_builtin_checkpoint(workflow), selected)
                self.assertIs(uses_builtin_checkpoint(prompt), selected)
                self.assertEqual(workflow, before)
            self.assertEqual(calls, [("GET", "/object_info")] * 2)

    def test_native_preview_and_custom_catalog_distinguish_temporary_failure(self):
        loader = {
            "id": 1,
            "type": "CheckpointLoaderSimple",
            "widgets_values": [CHECKPOINT.name],
        }
        workflow = {
            "nodes": [
                {"id": 2, "type": "CheckpointGraph", "inputs": []},
                {
                    "id": 3,
                    "type": "PreviewImage",
                    "inputs": [{"name": "images", "link": 1}],
                },
            ],
            "links": [[1, 2, 0, 3, 0, "IMAGE"]],
            "definitions": {
                "subgraphs": [{"id": "CheckpointGraph", "nodes": [loader]}]
            },
        }
        self.assertTrue(models.has_possible_builtin_checkpoint(workflow))
        compiled = {
            "2:1": {
                "class_type": "CheckpointLoaderSimple",
                "inputs": {"ckpt_name": CHECKPOINT.name},
            },
            "3": {"class_type": "PreviewImage", "inputs": {"images": ["2:1", 0]}},
        }
        with patch.object(models, "preview_workflow", return_value=compiled) as preview:
            self.assertIs(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow), True
            )
            preview.side_effect = TimeoutError
            self.assertIsNone(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow)
            )
            loader["widgets_values"] = ["ordinary.safetensors"]
            self.assertFalse(models.has_possible_builtin_checkpoint(workflow))
            self.assertIs(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow), False
            )
            loader["widgets_values"] = [CHECKPOINT.name]
            workflow["nodes"].append({"id": 4, "type": "OpaqueNode"})
            preview.reset_mock()
            self.assertFalse(models.has_possible_builtin_checkpoint(workflow))
            self.assertIs(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow), False
            )
            preview.assert_not_called()

        compiled["3"]["class_type"] = "CustomSave"
        self.assertTrue(models.has_possible_builtin_checkpoint(compiled))
        with (
            patch.object(state, "desktop_mode", return_value=False),
            patch.object(models, "request_json") as catalog,
        ):
            for evidence, expected in ((True, True), (False, False), (None, None)):
                catalog.return_value = {"CustomSave": {"output_node": evidence}}
                self.assertIs(
                    models.uses_builtin_checkpoint_in_custom_output(compiled), expected
                )
            catalog.side_effect = TimeoutError
            self.assertIsNone(models.uses_builtin_checkpoint_in_custom_output(compiled))
            compiled["4"] = {
                "class_type": "ComfySwitchNode",
                "inputs": {"switch": False, "on_true": ["2:1", 0]},
            }
            compiled["3"]["inputs"]["images"] = ["4", 0]
            catalog.reset_mock()
            self.assertFalse(models.has_possible_builtin_checkpoint(compiled))
            self.assertIs(
                models.uses_builtin_checkpoint_in_custom_output(compiled), False
            )
            catalog.assert_not_called()

    def test_native_exported_checkpoint_uses_the_reachable_instances_primitive(self):
        instance = {
            "id": 901,
            "type": "bf77cb60-c635-41a4-860e-aac798eb7305",
            "inputs": [{"name": "ckpt_name", "type": "COMBO", "link": 900}],
        }
        primitive = {
            "id": 902,
            "type": "PrimitiveNode",
            "mode": 0,
            "inputs": [],
            "outputs": [{"type": "COMBO", "links": [900]}],
            "widgets_values": [CHECKPOINT.name],
        }
        definition = {
            "id": instance["type"],
            "inputNode": {"id": -10},
            "outputNode": {"id": -20},
            "inputs": [{"name": "ckpt_name", "type": "COMBO", "linkIds": [22]}],
            "outputs": [{"name": "MODEL", "type": "MODEL", "linkIds": [23]}],
            "links": [
                {
                    "id": 22,
                    "origin_id": -10,
                    "origin_slot": 0,
                    "target_id": 1,
                    "target_slot": 0,
                    "type": "COMBO",
                },
                {
                    "id": 23,
                    "origin_id": 1,
                    "origin_slot": 0,
                    "target_id": -20,
                    "target_slot": 0,
                    "type": "MODEL",
                },
            ],
            "nodes": [
                {
                    "id": 1,
                    "type": "CheckpointLoaderSimple",
                    "inputs": [
                        {
                            "name": "ckpt_name",
                            "type": "COMBO",
                            "link": 22,
                            "widget": {"name": "ckpt_name"},
                        }
                    ],
                    "outputs": [{"name": "MODEL", "type": "MODEL", "links": [23]}],
                    "widgets_values": ["ordinary.safetensors"],
                }
            ],
        }
        output = {
            "id": 3,
            "type": "PreviewImage",
            "inputs": [{"name": "images", "link": 2}],
        }
        workflow = {
            "nodes": [instance, primitive, output],
            "links": [[900, 902, 0, 901, 0, "COMBO"], [2, 901, 0, 3, 0, "MODEL"]],
            "definitions": {"subgraphs": [definition]},
        }
        catalog = {
            "CheckpointLoaderSimple": {
                "input": {
                    "required": {
                        "ckpt_name": [[CHECKPOINT.name, "ordinary.safetensors"]]
                    }
                },
                "input_order": {"required": ["ckpt_name"]},
                "output": ["MODEL", "CLIP", "VAE"],
            },
            "PreviewImage": {
                "input": {"required": {"images": ["IMAGE"]}},
                "output_node": True,
            },
        }
        with (
            tempfile.TemporaryDirectory() as directory,
            catalog_server(self, Path(directory) / "ComfyUI", catalog) as calls,
        ):
            for name, mode, expected in (
                (CHECKPOINT.name, 0, True),
                ("ordinary.safetensors", 0, False),
                (CHECKPOINT.name, 2, True),
                ("ordinary.safetensors", 2, False),
                (CHECKPOINT.name, 4, False),
            ):
                primitive["widgets_values"] = [name]
                primitive["mode"] = mode
                self.assertIs(
                    models.has_possible_builtin_checkpoint(workflow), expected
                )
                self.assertIs(
                    models.uses_builtin_checkpoint_in_native_subgraph(workflow),
                    expected,
                )
            self.assertEqual(calls, [("GET", "/object_info")] * 5)

        primitive["widgets_values"] = [CHECKPOINT.name]
        primitive["mode"] = 0
        with patch.object(
            models, "preview_workflow", side_effect=TimeoutError
        ) as preview:
            self.assertIsNone(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow)
            )
            primitive["mode"] = 2
            self.assertTrue(models.has_possible_builtin_checkpoint(workflow))
            self.assertIsNone(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow)
            )
            primitive["mode"] = 0
            output["inputs"][0]["link"] = None
            preview.reset_mock()
            self.assertFalse(models.has_possible_builtin_checkpoint(workflow))
            self.assertIs(
                models.uses_builtin_checkpoint_in_native_subgraph(workflow), False
            )
            preview.assert_not_called()

    def test_public_dynamic_syntax_and_settled_filter_text(self):
        phrases = [
            r"Cat {brown} /* quiet */ \{braces\} \|",
            "x// quiet\r\ny",
            r"{\{red\}\|blue}",
            "x{a{b}",
            "a}b|c",
            r"a\q",
            "a{b|b",
            "a{}b",
            "/{/}cat",
            "/{*}cat*/",
            r"a\\{b}",
            r"{x\\\}y}",
        ]
        with (
            tempfile.TemporaryDirectory() as directory,
            catalog_server(
                self,
                Path(directory) / "ComfyUI",
                TEXT_WIDGET,
            ) as calls,
        ):
            graph = preview_workflow(canvas(phrases))
            self.assertEqual(calls, [("GET", "/object_info")])
            for index, text in enumerate(phrases, 1):
                with self.subTest(index=index):
                    self.assertEqual(
                        process_dynamic_prompt(text),
                        graph[str(index)]["inputs"]["text"],
                    )
            with patch(
                "app.workflow.prompts.random.choice",
                side_effect=lambda options: options[-1],
            ) as choose:
                sent, fixed = settle_prompt("{red|blue} {red|green}, /{/} feather")
                self.assertEqual(sent, "blue green, // feather")
                self.assertEqual(choose.call_count, 2)
            preview = preview_workflow(canvas([fixed]))
            self.assertEqual(preview["1"]["inputs"]["text"], sent)
            raw = {"1": {"class_type": "CLIPTextEncode", "inputs": {"text": fixed}}}
            self.assertEqual(preview_workflow(raw), raw)
            self.assertEqual(calls, [("GET", "/object_info")] * 2)

    def test_public_manager_diagnostics_do_not_query_any_running_listener(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            read_only_server(self, {"/history": {}}) as (other_port, other_calls),
            catalog_server(
                self, Path(directory) / "ComfyUI", {}, extra={"/history": {}}
            ) as calls,
            patch.dict(
                os.environ,
                {
                    "COMFY_LOCAL_URL": f"http://127.0.0.1:{other_port}",
                    "HTTP_PROXY": f"http://127.0.0.1:{other_port}",
                    "NO_PROXY": "",
                    "no_proxy": "",
                },
            ),
        ):
            workspace = Path(directory) / "ComfyUI"
            selected = LaunchPlan(workspace, Path("python"), None, False, ())
            real_comfy = process.comfy

            def diagnose(*args, **options):
                chosen, port = options["inspection"]
                self.assertEqual(chosen, workspace)
                self.assertNotIn(str(port), {"8188", other_port, state.COMFY_PORT})
                with socket.socket() as contender, self.assertRaises(OSError):
                    contender.bind(("127.0.0.1", port))
                result = real_comfy(*args, **options)
                self.assertTrue(result["ok"])
                self.assertFalse(result["data"]["server"]["running"])
                self.assertEqual(Path(result["data"]["workspace"]["path"]), workspace)
                return result

            with patch.object(process, "comfy", side_effect=diagnose):
                self.assertEqual(
                    public_manager_state(selected), ("not-installed", "none")
                )
            self.assertEqual(calls, [])
            self.assertEqual(other_calls, [])

    def test_preview_requires_positive_identity_and_the_same_listener_afterwards(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            main = workspace / "main.py"
            main.touch()

            def listener(created, script=main):
                return Mock(
                    pid=12,
                    **{
                        "create_time.return_value": created,
                        "is_running.return_value": True,
                        "cmdline.return_value": ["python", str(script)],
                    },
                )

            def preview(*args, progress, **options):
                progress.on_event({"type": "prompt_preview", "data": {"prompt": {}}})
                return {"type": "envelope", "ok": True}

            with (
                patch.multiple(state, COMFY_DIR=workspace, COMFY_PORT="49271"),
                patch.object(comfy_launch, "listener_process") as lookup,
                patch.object(process, "comfy", side_effect=preview) as run,
            ):
                lookup.return_value = None
                with self.assertRaisesRegex(ComfyError, "cli_failed"):
                    preview_workflow({})
                run.assert_not_called()

                other = workspace / "other"
                other.mkdir()
                other_main = other / "main.py"
                other_main.touch()
                lookup.return_value = listener(5.0, other_main)
                with self.assertRaisesRegex(ComfyError, "comfy_other_workspace"):
                    preview_workflow({})
                run.assert_not_called()

                lookup.side_effect = [listener(5.0), listener(6.0)]
                with self.assertRaisesRegex(ComfyError, "cli_failed"):
                    preview_workflow({})
                run.assert_called_once()
