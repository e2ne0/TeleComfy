"""Submit and monitor ComfyUI jobs and retrieve their rendered images."""

import io
import json
import logging
import os
import tempfile
import threading
import time
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import urlopen

from app.comfy import state
from app.comfy.api import ComfyError, comfy_json, job_path_id, post_comfy, request_json
from app.comfy.desktop import DesktopError
from app.comfy.folders import verify_desktop
from app.comfy.models import use_available_models
from app.comfy.process import SavedJobExpired, check_comfy_workspace, comfy, start_comfy
from app.storage.output_folders import safe_path
from app.workflow.upscale import upscale_names


class Cancelled(Exception):
    pass


def observe_history(prompt_id, deadline):
    """Check the exact job once, returning history and its active queue state."""
    if state.desktop_mode():
        check_comfy_workspace()
    path = f"history/{job_path_id(prompt_id)}"

    def read(route):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        return comfy_json(route, timeout=min(5, remaining))

    def read_history():
        try:
            return read(path)
        except HTTPError as error:
            if error.code != 404:
                raise
            error.close()
            return {}

    history = read_history()
    if prompt_id not in history:
        queue = read("queue")
        for status in ("running", "pending"):
            if any(item[1] == prompt_id for item in queue[f"queue_{status}"]):
                return None, status
        # The engine can move the job to history between these requests.
        history = read_history()
    record = history.get(prompt_id)
    if (
        record is not None
        and ("prompt" not in record or record["prompt"][1] == prompt_id)
        and record["status"]["completed"] is True
        and record["status"]["status_str"] == "success"
    ):
        return record, None
    return None, None


def watch_history(progress, stop, finished):
    """comfy CLI 只靠 websocket 的一則通知判斷完成。只要有一個客戶端（例如被瀏覽器凍結的分頁）
    不讀資料，ComfyUI 的通知就會全部塞住，CLI 會空等到逾時，所以另外查工作紀錄。"""
    while not stop.wait(3):
        if not progress.prompt_id:
            continue
        try:
            if state.desktop_mode():
                check_comfy_workspace()
            history = request_json(
                f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/history/{progress.prompt_id}",
                timeout=5,
            )
        except (ComfyError, OSError, ValueError):
            continue
        if progress.prompt_id in history:
            if stop.wait(5):  # 通知正常時 CLI 會自己結束
                return
            logging.warning(
                "comfy CLI missed the completion event. Reading the result from ComfyUI history."
            )
            finished.update(history[progress.prompt_id])
            progress.process.terminate()
            return


def history_result(prompt_id, history):
    """從工作紀錄挑出要傳送的圖片，保留各圖在原節點的索引。"""
    if history["status"]["status_str"] != "success":
        detail = next(
            (
                data
                for kind, data in history["status"]["messages"]
                if kind == "execution_error"
            ),
            {},
        )
        # 事件的 current_inputs 與錯誤訊息可能帶有提示詞，只記節點與錯誤類型
        logging.error(
            "ComfyUI job failed (%s: %s)",
            detail.get("node_type"),
            detail.get("exception_type"),
        )
        if detail.get("node_type") == "UpscaleModelLoader":
            raise ComfyError("upscale_model_load_failed")
        raise ComfyError("generation_failed")
    images = [
        (image, (node_id, index, len(items)))
        for node_id, node in history["outputs"].items()
        if (items := node.get("images"))
        for index, image in enumerate(items)
        if image["type"] in ("output", "temp")
    ]
    outputs = [entry for entry in images if entry[0]["type"] == "output"]
    return {"prompt_id": prompt_id, "images": outputs or images}


def run_workflow(workflow, progress):
    progress.prompt_id = progress.process = None
    start_comfy(progress)
    use_available_models(workflow, progress)
    if (admit := getattr(progress, "admit_image_workflow", None)) is not None:
        admit(workflow, resolved=True)
    progress.show(progress.tr("preparing"))
    progress.check()  # Showing the text can take a while.
    check_comfy_workspace()
    if (on_workflow := getattr(progress, "on_workflow", None)) is not None:
        on_workflow(workflow)
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "workflow.json"
        path.write_text(json.dumps(workflow), encoding="utf-8")
        stop, finished = threading.Event(), {}
        watcher = threading.Thread(
            target=watch_history, args=(progress, stop, finished), daemon=True
        )
        watcher.start()
        expired = False
        try:
            envelope = comfy(
                "run",
                "--workflow",
                path,
                "--wait",
                "--json",
                "--where",
                "local",
                "--host",
                state.COMFY_HOST,
                "--port",
                state.COMFY_PORT,
                "--timeout",
                str(state.TIMEOUT),
                timeout=state.TIMEOUT,
                progress=progress,
            )
        except SavedJobExpired:
            expired = True
            raise
        except (RuntimeError, ValueError):
            if not finished:
                if state.desktop_mode():
                    check_comfy_workspace()
                raise
        finally:
            stop.set()
            watcher.join()
            prompt_id = progress.prompt_id
            progress.prompt_id = progress.process = None
            if not expired and not state.desktop_mode():
                # 每個工作結束都卸載模型、清掉節點快取，不留到下一張
                progress.check()  # 取消會讓 CLI 中斷，這時的錯誤不算失敗
                post_comfy("free", {"unload_models": True, "free_memory": True})
                progress.check()
    if state.desktop_mode():
        check_comfy_workspace()
    if finished:
        return history_result(prompt_id, finished)
    if not envelope["ok"]:
        error = envelope["error"]
        logging.error("comfy CLI failed (%s)", error["code"])  # 錯誤訊息可能帶有提示詞
        if upscale_names(workflow) and prompt_id:
            try:
                history = request_json(
                    f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/history/{prompt_id}",
                    timeout=5,
                )
                status = history[prompt_id]["status"]
            except (HTTPException, OSError, KeyError, TypeError, ValueError):
                pass
            else:
                if status.get("status_str") == "error":
                    return history_result(prompt_id, history[prompt_id])
        raise ComfyError("generation_failed")
    return envelope["data"]


IMAGE_FETCH_SECONDS = 30
MAX_RENDER_IMAGE_BYTES = 512 * 1024 * 1024


def retry_image_request(request, progress):
    deadline = time.monotonic() + IMAGE_FETCH_SECONDS
    while True:
        progress.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ComfyError("image_retrieve_failed")
        try:
            result = request(min(5, remaining), deadline)
        except (HTTPException, OSError, KeyError, ValueError):
            progress.check()
            time.sleep(max(0, min(0.25, deadline - time.monotonic())))
        else:
            progress.check()
            return result


def render(workflow, progress):
    result = run_workflow(workflow, progress)
    if "images" not in result:
        prompt_id = result["prompt_id"]

        def history(timeout, _deadline):
            if state.desktop_mode():
                check_comfy_workspace()
            return request_json(
                f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/history/{prompt_id}",
                timeout=timeout,
            )[prompt_id]

        result = history_result(prompt_id, retry_image_request(history, progress))
    if not result["images"]:
        raise ComfyError("generation_failed")
    return result["images"]


def fetch_render_image(image, progress):
    query = urlencode({key: image[key] for key in ("filename", "subfolder", "type")})

    def download_image(timeout, deadline):
        instance = verify_desktop() if state.desktop_mode() else None
        with urlopen(
            f"http://{state.COMFY_HOST}:{state.COMFY_PORT}/view?{query}",
            timeout=timeout,
        ) as response:
            length = response.headers.get("Content-Length")
            data = io.BytesIO()
            while chunk := response.read1(64 * 1024):
                progress.check()
                if data.tell() + len(chunk) > MAX_RENDER_IMAGE_BYTES:
                    raise ComfyError("image_retrieve_failed")
                if time.monotonic() >= deadline:
                    raise TimeoutError
                data.write(chunk)
            if length is not None and data.tell() != int(length):
                raise OSError("Incomplete ComfyUI image response")
        if instance is not None:
            try:
                instance.verify()
            except DesktopError as error:
                raise ComfyError(str(error)) from None
        return data.getvalue()

    return retry_image_request(download_image, progress)


def render_image_name(image):
    folder = image["subfolder"]
    if os.name == "nt":
        folder = folder.replace("\\", "/")
    return "/".join(filter(None, (folder, image["filename"])))


def matching_render_path(image, content):
    if image["type"] != "output":
        return None
    try:
        if state.desktop_mode():
            check_comfy_workspace()
        path = safe_path(state.OUTPUT, render_image_name(image))
        if path is not None and path.is_file() and path.stat().st_size == len(content):
            with path.open("rb") as file:
                view = memoryview(content)
                if all(
                    file.read(65536) == view[index : index + 65536]
                    for index in range(0, len(view), 65536)
                ) and not file.read(1):
                    return path
    except (ComfyError, OSError):
        pass
    return None


def submitter_id(message):
    """Return who sent a message, or None if Telegram hides the person."""
    sender = message.get("from") or {}
    if sender.get("is_bot") or message.get("sender_chat"):
        return None
    return sender.get("id")
