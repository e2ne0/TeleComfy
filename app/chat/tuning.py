"""Telegram panels and drafts for tuning generated images."""

import html
import logging
import random
import re
import time
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, replace
from http.client import HTTPException
from math import ceil
from urllib.error import HTTPError
from uuid import uuid4
from zlib import crc32

from app.chat.panels import all_samplers
from app.comfy import state
from app.comfy.api import ComfyError
from app.comfy.images import output_file
from app.comfy.models import checkpoints, use_current_upscalers
from app.messaging.telegram_api import (
    button,
    fit_button_rows,
    force_reply,
    rows,
    target,
    telegram_error,
)
from app.messaging.telegram_api import request as telegram_request
from app.messaging.topic_sessions import TopicSession, forum_message_link
from app.translations import LANGUAGES, translate
from app.workflow.canvas import (
    HIRES_RESIZE,
    HIRES_SAMPLER,
    TUNE_RESULT,
    graph_nodes,
    hires_node,
    load_graph_with_base,
    prompt_node,
)
from app.workflow.prompts import apply_group_prompts
from app.workflow.settings import get_scale, set_size, workflow_size
from app.workflow.tune_graph import FIELDS as TUNE_FIELDS
from app.workflow.tune_graph import (
    MissingSelectedImage,
    Source,
    inspect_output,
    parse_input,
)
from app.workflow.upscale import hires_size, hires_steps, sync_hires
from app.workflow.workflow_defaults import find_node, get_widget, set_widget

TUNE_PROMPT_FIELDS = ("positive", "negative")
TUNE_OPTION_FIELDS = ("ckpt_name", "sampler_name")
TUNE_PAGED_FIELDS = (*TUNE_PROMPT_FIELDS, *TUNE_OPTION_FIELDS)
TUNE_SOURCE_PROMPTS = ("source:positive", "source:negative")


@dataclass
class TuneDraft:
    route: TopicSession
    image_name: str
    source: Source | None
    values: dict
    batch: bool
    revision: int = 0
    issued_revision: int = 0
    page: str = "main"
    option_page: int = 0
    template: dict | None = None
    prompt_id: int | None = None
    field: str | None = None
    source_hidden: bool = False


class TunePanels:
    """Owns per-user drafts and rate-limited panel requests on the polling thread."""

    option_page_size = 8
    prompt_page_size = 1800

    def __init__(self, group):
        self.group = group
        self.drafts = {}
        self.pending_edits = {}
        self.checkpoint_checks = {}
        self.pending_submissions = {}
        self.opening_triggers = set()
        self.requests = deque()
        self.not_before = 0
        self.draining = False

    def tr(self, key, **values):
        return self.group.tr(key, **values)

    def request(
        self,
        method,
        fields,
        *,
        valid=None,
        success=None,
        failure=None,
        retry_gateway=False,
    ):
        self.requests.append(
            (method, fields, valid, success, failure, retry_gateway, 0)
        )
        self.pump()

    def pump(self):
        if self.draining:
            return
        self.draining = True
        try:
            self.finish_checkpoint_checks()
            self.finish_submissions()
            while self.requests and time.monotonic() >= self.not_before:
                method, fields, valid, success, failure, retry_gateway, attempt = (
                    self.requests.popleft()
                )
                if valid is not None and not valid():
                    if failure is not None:
                        failure()
                    continue
                try:
                    result = telegram_request(
                        self.group.api,
                        method,
                        fields() if callable(fields) else fields,
                        timeout=5,
                    )["result"]
                except HTTPError as error:
                    with error:
                        if method == "editMessageText" and error.code == 400:
                            description, _ = telegram_error(error)
                            if description.startswith(
                                "bad request: message is not modified"
                            ):
                                if success is not None:
                                    success(True)
                                continue
                        limited = error.code == 429
                        if limited:
                            _, delay = telegram_error(error)
                            self.not_before = time.monotonic() + delay
                        if (limited and attempt < 3) or (
                            retry_gateway
                            and attempt == 0
                            and error.code in (502, 503, 504)
                        ):
                            self.requests.appendleft(
                                (
                                    method,
                                    fields,
                                    valid,
                                    success,
                                    failure,
                                    retry_gateway,
                                    attempt + 1,
                                )
                            )
                            continue
                        logging.warning(
                            "Telegram tune %s failed (HTTP %s)", method, error.code
                        )
                except (
                    HTTPException,
                    OSError,
                    KeyError,
                    TypeError,
                    ValueError,
                ) as error:
                    logging.warning(
                        "Telegram tune %s failed (%s)", method, type(error).__name__
                    )
                else:
                    if success is not None:
                        success(result)
                    continue
                if failure is not None:
                    failure()
        finally:
            self.draining = False

    def defer_checkpoint(self, workflow, complete):
        if self.group.checkpoint_preflight_stopping():
            return
        saved = getattr(self.group, "saved_jobs", None)
        update_id = saved.update_id if saved is not None else None
        try:
            future = self.group.renderer.submit(
                self.group.preflight_checkpoint, workflow
            )
        except RuntimeError:
            complete(None)
            return
        self.group.idle.jobs.append(future)
        self.checkpoint_checks[future] = (saved, update_id, complete)

    def finish_checkpoint_checks(self):
        for future, (saved, update_id, complete) in list(
            self.checkpoint_checks.items()
        ):
            if not future.done():
                continue
            del self.checkpoint_checks[future]
            if self.group.checkpoint_preflight_stopping():
                continue
            try:
                result = future.result()
            except Exception as error:
                logging.warning(
                    "Could not verify the SDXL checkpoint (%s)", type(error).__name__
                )
                result = None
            if saved is None:
                complete(result)
            else:
                previous = saved.update_id
                saved.update_id = update_id
                try:
                    complete(result)
                finally:
                    saved.update_id = previous

    def finish_submissions(self):
        for token, (draft, queued) in list(self.pending_submissions.items()):
            if queued is None:
                continue
            future, progress = queued
            if progress.submission_started:
                if (
                    self.drafts.get(token) is draft
                    and self.group.topic_sessions.usable(draft.route)
                    and not self.close(token, draft, submitted=True)
                ):
                    continue
            elif not future.done():
                continue
            del self.pending_submissions[token]

    def poll_timeout(self):
        timeout = (
            max(0, ceil(self.not_before - time.monotonic())) if self.requests else 25
        )
        return (
            min(timeout, 1)
            if self.checkpoint_checks or self.pending_submissions
            else timeout
        )

    def prune(self):
        self.drafts = {
            token: draft
            for token, draft in self.drafts.items()
            if self.group.topic_sessions.usable(draft.route)
        }
        self.pending_edits = {
            token: draft
            for token, draft in self.pending_edits.items()
            if token in self.drafts
        }

    def current(self, token, revision):
        draft = self.drafts.get(token)
        return (
            draft is not None
            and self.group.topic_sessions.usable(draft.route)
            and draft.revision == revision
            and self.group.is_generation_topic(draft.route.source)
        )

    def send(self, reply, key):
        self.request("sendMessage", {**reply, "text": self.tr(key)})

    def answer(self, query, key=None):
        fields = {"callback_query_id": query["id"]}
        if key:
            fields["text"] = self.tr(key)
        self.request("answerCallbackQuery", fields)

    def reply(self, draft):
        return {
            "chat_id": self.group.chat_id,
            "message_thread_id": draft.route.source,
            "reply_parameters": {"message_id": draft.route.source_image},
        }

    def own_message(self, message):
        sender = message.get("from") or {}
        return (
            self.group.bot_id is not None
            and sender.get("id") == self.group.bot_id
            and not message.get("sender_chat")
            and not message.get("forward_origin")
        )

    @staticmethod
    def toolbar(message):
        data = [
            entry.get("callback_data", "")
            for row in message.get("reply_markup", {}).get("inline_keyboard", [])
            for entry in row
        ]
        paths = [
            value.removeprefix("original:")
            for value in data
            if value.startswith("original:")
        ]
        output_ref = None
        for value in data:
            match = re.fullmatch(r"tune:([0-9]+):([0-9]+):([0-9]+)", value)
            if match:
                node, index, count = match.groups()
                output_ref = node, int(index), int(count)
                break
        return (paths[0] if len(paths) == 1 else None), output_ref

    @staticmethod
    def selected_exists(image):
        if image is None:
            return True
        return (
            isinstance(image, str)
            and image.endswith(" [output]")
            and output_file(image.removesuffix(" [output]"), workflow_source=True)
            is not None
        )

    def open(self, source, user, reply, request_key):
        self.prune()
        thread = reply.get("message_thread_id")
        owner = user.get("id")
        if (
            type(owner) is not int
            or owner <= 0
            or user.get("is_bot")
            or not self.group.is_generation_topic(thread)
            or not self.own_message(source)
            or not source.get("photo")
            or target(source)
            != {"chat_id": self.group.chat_id, "message_thread_id": thread}
        ):
            self.send(reply, "tune_source")
            return
        trigger = ":".join(map(str, request_key))
        registry = self.group.topic_sessions
        image_id = source["message_id"]
        if trigger in self.opening_triggers or any(
            route.trigger == trigger for route in registry.sessions.values()
        ):
            return
        if not forum_message_link(self.group.chat_id, thread, image_id):
            self.send(reply, "tune_source")
            return
        name, output_ref = self.toolbar(source)
        try:
            path = self.group.image_file(source, name, strict=True) if name else None
        except ComfyError as error:
            self.send(reply, str(error))
            return
        if path is None:
            self.send(reply, "image_missing")
            return
        name = path.relative_to(state.OUTPUT).as_posix()

        try:
            graph, base, _ = load_graph_with_base(path)
            plan = inspect_output(graph, base, output_ref, self.selected_exists)
        except MissingSelectedImage:
            self.send(reply, "tune_selected_missing")
            return
        except (
            OSError,
            KeyError,
            StopIteration,
            IndexError,
            TypeError,
            ValueError,
            AttributeError,
            RecursionError,
        ):
            plan = None

        token = uuid4().hex[:16]
        self.opening_triggers.add(trigger)
        draft = None

        def fields(route):
            nonlocal draft
            values = (
                plan.values.copy() if plan is not None else dict.fromkeys(TUNE_FIELDS)
            )
            draft = TuneDraft(
                route,
                name,
                plan,
                values,
                plan is not None and plan.batch,
                source_hidden=source.get("has_media_spoiler") is True,
            )
            return self.view(token, draft)

        opening = registry.opening(
            thread,
            owner,
            self.group.bot_id,
            fields,
            source_image=image_id,
            trigger=trigger,
        )

        def valid():
            return (
                self.group.is_generation_topic(thread) and output_file(name) is not None
            )

        def failed():
            opening.close()
            self.opening_triggers.discard(trigger)
            if self.group.is_generation_topic(thread):
                self.send(reply, "tune_session_unavailable")

        def advance(result=None):
            try:
                method, fields = opening.send(result)
            except StopIteration as complete:
                if complete.value is None:
                    failed()
                    return
                self.opening_triggers.discard(trigger)
                self.drafts[token] = draft
                registry.opened(complete.value)
            except (HTTPException, OSError, KeyError, TypeError, ValueError) as error:
                logging.warning(
                    "Could not open temporary tune Topic (%s)", type(error).__name__
                )
                failed()
            else:
                self.request(
                    method,
                    {"chat_id": self.group.chat_id, **fields},
                    valid=valid,
                    success=advance,
                    failure=failed,
                )

        advance()

    def label(self, field):
        return self.tr("tune_" + field)

    def display(self, field, value):
        if value is None:
            return self.tr("tune_unknown")
        if value == "":
            return self.tr("none")
        if field == "seed" and value == "random":
            return self.tr("tune_random")
        if field == "size":
            return " × ".join(map(str, value))
        return str(value)

    def parameter_text(self, values):
        lines = []
        for field in TUNE_FIELDS:
            value = self.display(field, values.get(field))
            preview = value[:100] + ("…" if len(value) > 100 else "")
            lines.append(f"{self.label(field)}: {preview}")
        return "\n".join(lines)

    def view(self, token, draft):
        def action(label, operation):
            return button(label, f"u:{token}:{draft.revision:x}:{operation}")

        source_values = draft.source.values if draft.source is not None else {}
        source_link = {
            "text": self.tr("tune_origin_link"),
            "url": forum_message_link(
                self.group.chat_id, draft.route.source, draft.route.source_image
            ),
        }
        if draft.page == "seed":
            keyboard = [
                [
                    action(self.tr("tune_random"), "random"),
                    action(self.tr("tune_type"), "ask:seed"),
                ]
            ]
            if draft.source is not None and draft.source.values["seed"] is not None:
                keyboard.append([action(self.tr("tune_keep"), "keep")])
            text = self.label("seed")
        elif draft.page == "source":
            text = (
                self.tr("tune_origin_values")
                + "\n\n"
                + self.parameter_text(source_values)
            )
            keyboard = [[source_link]]
            for field in TUNE_PROMPT_FIELDS:
                if source_values.get(field):
                    keyboard.append([action(self.label(field), f"menu:source:{field}")])
            if draft.batch:
                text += "\n\n" + self.tr("tune_batch")
            if draft.source is not None and draft.source.hires:
                text += "\n\n" + self.tr("tune_hires_stage")
        elif draft.page in (*TUNE_PAGED_FIELDS, *TUNE_SOURCE_PROMPTS):
            field = draft.page.removeprefix("source:")
            text = self.label(field)
            if field in TUNE_PROMPT_FIELDS:
                original = draft.page in TUNE_SOURCE_PROMPTS
                values = source_values if original else draft.values
                value = self.display(field, values.get(field))
                size = self.prompt_page_size
                start = draft.option_page * size
                pages = ceil(len(value) / size)
                if pages > 1:
                    text += f" ({draft.option_page + 1}/{pages})"
                text += "\n\n" + value[start : start + size]
                keyboard = (
                    [] if original else [[action(self.tr("tune_edit"), f"ask:{field}")]]
                )
            else:
                options = self.options(draft.page)
                size = self.option_page_size
                start = draft.option_page * size
                pages = ceil(len(options) / size)
                entries = list(options.items())[start : start + size]
                keyboard = [
                    [action(value[:60], f"pick:{key}")] for key, value in entries
                ]
            navigation = []
            if draft.option_page:
                navigation.append(action("‹", f"page:{draft.option_page - 1}"))
            if draft.option_page + 1 < pages:
                navigation.append(action("›", f"page:{draft.option_page + 1}"))
            if navigation:
                keyboard.append(navigation)
        else:
            text = self.tr("tune_title") + "\n\n" + self.parameter_text(draft.values)
            entries = []
            for field in TUNE_FIELDS:
                operation = (
                    f"menu:{field}"
                    if field in (*TUNE_PAGED_FIELDS, "seed")
                    else f"ask:{field}"
                )
                entries.append(action(self.label(field), operation))
            if draft.batch:
                text += "\n\n" + self.tr("tune_batch")
            if draft.source is not None and draft.source.hires:
                text += "\n\n" + self.tr("tune_hires_stage")
            if draft.source is None and draft.template is None:
                text += "\n\n" + self.tr("tune_unknown_source")
            elif any(draft.values[side] is None for side in ("positive", "negative")):
                text += "\n\n" + self.tr("tune_prompt_unknown")
            keyboard = rows(entries, 2)
            keyboard.insert(
                0, [source_link, action(self.tr("tune_origin_values"), "menu:source")]
            )
            keyboard.append([action(self.tr("tune_defaults"), "defaults")])
            keyboard.append(
                [
                    action(self.tr("tune_generate"), "submit"),
                    action(self.tr("tune_cancel"), "cancel"),
                ]
            )
            return {
                "text": text,
                "reply_markup": {"inline_keyboard": fit_button_rows(keyboard)},
            }
        back = "menu:source" if draft.page in TUNE_SOURCE_PROMPTS else "menu:main"
        keyboard.append([action(self.tr("back"), back)])
        return {"text": text, "reply_markup": {"inline_keyboard": keyboard}}

    def options(self, field):
        if field == "ckpt_name":
            return checkpoints()
        names, _ = all_samplers()
        return {f"{crc32(name.encode()):08x}": name for name in names}

    def panel_edit(self, token, draft):
        return {
            "chat_id": self.group.chat_id,
            "message_id": draft.route.panel,
            **self.view(token, draft),
        }

    def restore_panel(self, token, draft):
        fields = self.panel_edit(token, draft)
        fields["text"] = self.tr("tune_panel_retry") + "\n\n" + fields["text"]
        self.request(
            "editMessageText",
            fields,
            valid=lambda: self.current(token, draft.revision)
            and token not in self.pending_edits,
        )

    def publish(self, token, candidate, *, note="", on_success=None, on_failure=None):
        visible = self.drafts[token]
        visible.issued_revision += 1
        candidate.revision = candidate.issued_revision = visible.issued_revision
        fields = self.panel_edit(token, candidate)
        if note:
            fields["text"] = note + "\n\n" + fields["text"]
        self.pending_edits[token] = candidate

        def pending():
            return self.pending_edits.get(token) is candidate and self.current(
                token, visible.revision
            )

        def failed():
            if self.pending_edits.get(token) is candidate:
                del self.pending_edits[token]
                if self.current(token, visible.revision):
                    self.restore_panel(token, visible)
                    if on_failure is not None:
                        on_failure()

        def delivered(result):
            if not result or not pending():
                failed()
                return
            del self.pending_edits[token]
            self.drafts[token] = candidate
            if on_success is not None:
                on_success()

        self.request(
            "editMessageText", fields, valid=pending, success=delivered, failure=failed
        )

    def ask(self, token, draft, user, field):
        name = html.escape(user.get("first_name") or str(draft.route.owner))
        mention = f'<a href="tg://user?id={draft.route.owner}">{name}</a>'
        hint = self.tr("tune_hint_" + field)
        revision = draft.revision

        def delivered(result):
            if type(message_id := result.get("message_id")) is int and message_id > 0:
                draft.prompt_id = message_id
                draft.field = field

        self.request(
            "sendMessage",
            {
                "chat_id": self.group.chat_id,
                "message_thread_id": draft.route.workspace,
                "text": f"{self.tr('tune_input')}\n{mention}\n{html.escape(hint)}",
                "parse_mode": "HTML",
                "reply_markup": force_reply(selective=True),
            },
            valid=lambda: self.current(token, revision)
            and token not in self.pending_edits,
            success=delivered,
        )

    def defaults(self, draft):
        template = self.group.generation_workflow(draft.route.source)
        sampler = find_node(template, "KSampler")
        seed = get_widget(sampler, "seed")
        if get_widget(sampler, "control_after_generate") == "randomize":
            seed = "random"
        defaults = {
            "ckpt_name": get_widget(
                find_node(template, "CheckpointLoaderSimple"), "ckpt_name"
            ),
            "sampler_name": get_widget(sampler, "sampler_name"),
            "steps": get_widget(sampler, "steps"),
            "cfg": get_widget(sampler, "cfg"),
            "seed": seed,
            "size": tuple(workflow_size(template)[:2]),
        }
        for field, value in defaults.items():
            if draft.values[field] is None:
                draft.values[field] = value
        if draft.source is None:
            draft.template = template

    def workflow(self, draft):
        values = draft.values.copy()
        if values["seed"] == "random":
            values["seed"] = random.randrange(2**64)
        if draft.source is not None:
            workflow = draft.source.workflow(values)
            if draft.source.standby_hires:
                source = workflow[draft.source.sampler]["inputs"]
                standby = workflow[str(HIRES_SAMPLER)]["inputs"]
                for field in (
                    "model",
                    "positive",
                    "negative",
                    "seed",
                    "cfg",
                    "sampler_name",
                    "scheduler",
                ):
                    if field in source:
                        standby[field] = source[field]
                standby["steps"] = hires_steps(values["steps"])
                resize = workflow[str(HIRES_RESIZE)]["inputs"]
                resize["width"], resize["height"] = hires_size(*values["size"])
            for key in graph_nodes(workflow, "KSampler"):
                workflow[key]["_meta"] = {
                    **(workflow[key].get("_meta") or {}),
                    TUNE_RESULT: True,
                }
        else:
            workflow = deepcopy(draft.template)
            if workflow.get("extra") is None:
                workflow["extra"] = {}
            workflow["extra"][TUNE_RESULT] = True
            sampler = find_node(workflow, "KSampler")
            for name in ("sampler_name", "steps", "cfg", "seed"):
                set_widget(sampler, name, values[name])
            set_widget(
                find_node(workflow, "CheckpointLoaderSimple"),
                "ckpt_name",
                values["ckpt_name"],
            )
            set_widget(find_node(workflow, "EmptyLatentImage"), "batch_size", 1)
            scale = get_scale(workflow)
            set_size(workflow, *values["size"], scale)
            for stage in (sampler, hires_node(workflow, HIRES_SAMPLER)):
                if stage is not None:
                    set_widget(
                        prompt_node(workflow, "positive", stage),
                        "text",
                        values["positive"],
                    )
            sync_hires(workflow)
        apply_group_prompts(
            workflow,
            values["negative"],
            self.group.forced_layers(),
            record_base=("positive", "negative"),
        )
        return workflow

    def close(self, token, draft, *, submitted=False):
        if self.group.topic_sessions.close(draft.route, submitted=submitted):
            del self.drafts[token]
            return True
        return False

    def callback(self, query, data, session):
        self.prune()
        message = query["message"]
        user = query["from"]
        token, _, rest = data.partition(":")
        revision, _, operation = rest.partition(":")
        draft = self.drafts.get(token)
        if (
            draft is None
            or draft.route is not session
            or draft.route.owner != user.get("id")
            or draft.route.panel != message["message_id"]
            or not self.own_message(message)
            or target(message)
            != {
                "chat_id": self.group.chat_id,
                "message_thread_id": draft.route.workspace,
            }
            or not self.group.is_generation_topic(draft.route.source)
        ):
            self.answer(query, "tune_stale")
            return
        version = self.parse_revision(revision)
        if token in self.pending_edits or token in self.pending_submissions:
            self.answer(query, "tune_panel_retry")
            return
        if version != draft.revision:
            self.answer(query, "tune_stale")
            if version is not None and version > draft.revision:
                self.restore_panel(token, draft)
            return

        action, _, argument = operation.partition(":")
        if action == "submit":
            if not all(value is not None for value in draft.values.values()) or (
                draft.source is None and draft.template is None
            ):
                self.answer(query, "tune_incomplete")
                return
            if output_file(draft.image_name) is None or (
                draft.source is not None
                and not self.selected_exists(draft.source.selected_image)
            ):
                self.answer(query, "tune_selected_missing")
                return
            try:
                workflow = self.workflow(draft)
                reply = self.reply(draft)
                model, _ = self.group.upscale_selection(reply.get("message_thread_id"))
                use_current_upscalers(workflow, model)
                job = self.group.prepare_render(workflow)
            except ComfyError as error:
                self.answer(query, str(error))
                return
            except (
                OSError,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
                StopIteration,
            ):
                self.answer(query, "workflow_failed")
                return

            answered = False

            def close_for_queue():
                nonlocal answered
                closed = self.close(token, draft, submitted=True)
                self.answer(query, None if closed else "tune_stale")
                answered = True
                return closed

            # Someone may have changed the source image since the panel was opened.
            hidden = self.group.covers.state(
                self.group.chat_id, draft.route.source_image
            )
            if hidden is None:
                hidden = draft.source_hidden
            spoiler = hidden or self.group.spoiler_default(draft.route.source)
            owner = user["id"] if user.get("is_bot") is not True else None
            preflight = self.group.needs_checkpoint_preflight(workflow)
            if preflight or self.group.has_native_checkpoint_preview(workflow):
                self.pending_submissions[token] = (draft, None)
                self.answer(query)

                def track(queued):
                    self.pending_submissions[token] = (draft, queued)

                def complete(result):
                    try:
                        if (
                            self.drafts.get(token) is draft
                            and self.current(token, version)
                            and output_file(draft.image_name) is not None
                            and (
                                draft.source is None
                                or self.selected_exists(draft.source.selected_image)
                            )
                            and self.group.allow_checkpoint_result(reply, owner, result)
                        ):
                            self.group.queue_image_reply(
                                reply,
                                workflow,
                                job,
                                spoiler=spoiler,
                                owner=owner,
                                detail=True,
                                on_queued=track,
                            )
                    finally:
                        if self.pending_submissions.get(token) == (draft, None):
                            self.pending_submissions.pop(token, None)

                if preflight:
                    self.defer_checkpoint(workflow, complete)
                else:
                    complete(False)
                return
            self.group.queue_image_reply(
                reply,
                workflow,
                job,
                spoiler=spoiler,
                owner=owner,
                detail=True,
                before_queue=close_for_queue,
            )
            if not answered:
                self.answer(query)
            return
        if action == "cancel":
            self.answer(query, None if self.close(token, draft) else "tune_stale")
            return

        draft = replace(draft, values=draft.values.copy())
        if action == "menu" and argument in (
            "main",
            "seed",
            "source",
            *TUNE_SOURCE_PROMPTS,
            *TUNE_PAGED_FIELDS,
        ):
            draft.page, draft.option_page = argument, 0
        elif (
            action == "page"
            and draft.page in (*TUNE_PAGED_FIELDS, *TUNE_SOURCE_PROMPTS)
            and argument.isdecimal()
        ):
            draft.option_page = int(argument)
        elif action == "pick" and draft.page in TUNE_OPTION_FIELDS:
            if choice := self.options(draft.page).get(argument):
                draft.values[draft.page] = choice
                draft.page = "main"
            else:
                self.answer(query, "tune_stale")
                return
        elif action == "defaults":
            try:
                self.defaults(draft)
            except (
                OSError,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
                StopIteration,
            ):
                self.answer(query, "workflow_failed")
                return
        elif action == "random":
            draft.values["seed"], draft.page = "random", "main"
        elif action == "keep" and draft.source is not None:
            draft.values["seed"], draft.page = draft.source.values["seed"], "main"
        elif action != "ask" or argument not in (
            "positive",
            "negative",
            "steps",
            "cfg",
            "seed",
            "size",
        ):
            self.answer(query, "tune_stale")
            return

        if not self.group.topic_sessions.record_activity(draft.route):
            self.answer(query, "tune_stale")
            return
        draft.prompt_id = draft.field = None
        self.answer(query)
        self.publish(
            token,
            draft,
            on_success=(
                (lambda: self.ask(token, draft, user, argument))
                if action == "ask"
                else None
            ),
        )

    @staticmethod
    def parse_revision(text):
        try:
            return int(text, 16)
        except ValueError:
            return None

    def handle_input(self, message, text, reply, session=None):
        original = message.get("reply_to_message") or {}
        if not self.own_message(original):
            return False
        self.prune()
        prompt_id = original.get("message_id")
        for token, draft in self.drafts.items():
            if draft.prompt_id != prompt_id or prompt_id is None:
                continue
            sender = message.get("from") or {}
            if (
                draft.route.owner != sender.get("id")
                or message.get("sender_chat")
                or draft.route is not session
                or message.get("message_thread_id") != draft.route.workspace
                or not self.group.is_generation_topic(draft.route.source)
            ):
                self.send(reply, "tune_stale")
                return True
            if token in self.pending_edits or token in self.pending_submissions:
                self.send(reply, "tune_panel_retry")
                return True
            value = parse_input(draft.field, text)
            if value is None:
                self.send(reply, "tune_hint_" + draft.field)
                return True
            if not self.group.topic_sessions.record_activity(draft.route):
                self.send(reply, "tune_stale")
                return True
            candidate = replace(
                draft,
                values={**draft.values, draft.field: value},
                prompt_id=None,
                field=None,
                page="main",
            )
            self.publish(
                token,
                candidate,
                note=self.group.input_confirmation(self.label(draft.field), value),
                on_success=lambda: self.group.clean_input(prompt_id, message),
                on_failure=lambda: self.send(reply, "tune_panel_retry"),
            )
            return True
        heading = original.get("text", "").partition("\n")[0]
        if any(heading == translate(language, "tune_input") for language in LANGUAGES):
            self.send(reply, "tune_stale")
            return True
        return False
