"""Workflow files that the tests share."""

import json
from copy import deepcopy
from pathlib import Path

from app.paths import ASSETS
from app.setup.assets import CHECKPOINT

from app.workflow.workflow_defaults import fill_models, find_node, set_widget

EXAMPLES = ASSETS / "examples"


def filled_example(folder, upscaler="upscale.pth"):
    """Write the example as setup does for a host with an upscaler."""
    workflow = json.loads((EXAMPLES / "text-to-image-hires.json").read_bytes())
    fill_models(workflow, upscaler=upscaler)
    path = Path(folder) / "filled-workflow.json"
    path.write_text(json.dumps(workflow), encoding="utf-8")
    return path


def add_native_checkpoint(workflow):
    """Use a native subgraph for the bundled model and keep the ordinary root loader."""
    loader = find_node(workflow, "CheckpointLoaderSimple")
    set_widget(loader, "ckpt_name", "ordinary.safetensors")
    subgraph_type = "bf77cb60-c635-41a4-860e-aac798eb7305"
    nested_loader = deepcopy(loader)
    set_widget(nested_loader, "ckpt_name", CHECKPOINT.name)
    workflow["definitions"] = {
        "subgraphs": [{"id": subgraph_type, "nodes": [nested_loader]}]
    }
    sampler = find_node(workflow, "KSampler")
    slot = next(slot for slot in sampler["inputs"] if slot["name"] == "model")
    edge = next(link for link in workflow["links"] if link[0] == slot["link"])
    edge[1] = 901
    workflow["nodes"].append({"id": 901, "type": subgraph_type, "inputs": []})
