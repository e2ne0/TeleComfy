import io
import json
import tempfile
import time
import unittest
import zlib
from concurrent.futures import Future
from contextlib import ExitStack
from pathlib import Path
from queue import SimpleQueue
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image, PngImagePlugin

from tests.fake_telegram import FakeTransport
from tests.patches import patch_comfy_requests
from tests.workflows import add_native_checkpoint, filled_example
from app.chat import sdxl_consent, shared_prompts, tuning, updates
from app.chat import covers as chat_covers
from app.chat import photos as chat_photos
from app.chat.bot import Bot
from app.chat.bot import jobs as bot_jobs
from app.comfy import api as comfy_api
from app.comfy import images as comfy_images
from app.comfy import jobs as comfy_jobs
from app.comfy import models as comfy_models
from app.comfy import state
from app.comfy import tagger as comfy_tagger
from app.host.live import width
from app.messaging import telegram_api, topic_sessions
from app.setup.assets import CHECKPOINT
from app.translations import LANGUAGES
from app.workflow import canvas as workflow_canvas
from app.workflow import prompts as workflow_prompts
from app.workflow import upscale as workflow_upscale
from app.workflow import workflow_defaults
from app.workflow.tune_graph import MAX_SEED


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def graph(seed=21, count=1):
    return {
        "4": node("CheckpointLoaderSimple", ckpt_name="source.safetensors"),
        "5": node("CLIPTextEncode", text="cat, old-force", clip=["4", 1]),
        "7": node("CLIPTextEncode", text="blur, old-negative", clip=["4", 1]),
        "6": node(
            "KSampler",
            model=["4", 0],
            positive=["5", 0],
            negative=["7", 0],
            latent_image=["10", 0],
            seed=seed,
            steps=25,
            cfg=5.5,
            sampler_name="euler",
        ),
        "8": node("VAEDecode", samples=["6", 0], vae=["4", 2]),
        "10": node("EmptyLatentImage", width=512, height=640, batch_size=count),
        "11": node("ImageScale", image=["8", 0], width=1024, height=1280),
        "12": node("SaveImage", images=["11", 0], filename_prefix="test"),
    }


class TuningTest(unittest.TestCase):
    api = "https://telegram.test/bot"
    bot_id = 999
    chat = -1000000000101
    other_chat = -1000000000102
    topic = 45
    other_topic = 46
    alice, bob = 51, 52
    source_id = 37

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(bot_jobs, "start_comfy"))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        workflow = filled_example(self.root)
        stack.enter_context(patch.object(state, "WORKFLOW", workflow))
        stack.enter_context(patch.object(state, "TAG_WORKFLOW", Path("no-tagger.json")))
        stack.enter_context(patch.object(state, "ROOMS_FILE", self.root / "rooms.json"))
        stack.enter_context(patch.object(state, "OUTPUT", self.root))
        stack.enter_context(
            patch.object(
                tuning,
                "checkpoints",
                return_value={"ab123456": "preferred.safetensors"},
            )
        )
        stack.enter_context(
            patch.object(tuning, "all_samplers", return_value=(["euler", "heun"], True))
        )
        self.requests = stack.enter_context(
            patch_comfy_requests(side_effect=self.request)
        )
        stack.enter_context(
            patch.object(
                telegram_api, "_active_transport", FakeTransport(self.requests)
            )
        )
        self.jobs = stack.enter_context(patch.object(Bot, "queue_job"))
        self.now = stack.enter_context(
            patch.object(time, "monotonic", return_value=5000)
        )
        self.clock = stack.enter_context(patch.object(time, "time", return_value=5000))
        self.next_id, self.next_query = 100, 0
        self.next_thread = {self.chat: 300, self.other_chat: 300}
        self.fail_send = False
        self.fail_entry = False
        self.edit_errors = []
        self.unconfirmed_panel = None
        self.deliveries, self.messages = [], {}
        self.panels = []
        self.deletions, self.deleted_topics = [], []
        self.input_cleanups = []
        self.groups = {
            chat: self.make_group(chat) for chat in (self.chat, self.other_chat)
        }

    def make_group(self, chat):
        group = Bot(self.api, chat, None, None, SimpleQueue())
        group.initialized = True
        group.default_negative = "group-negative"
        group.forced_prompts = {
            "positive": "current-force",
            "negative": "current-negative",
        }
        group.save_rooms()
        return group

    def request(self, url, args=None, **kwargs):
        action = url.rpartition("/")[2]
        if action == "getChatMember":
            return {
                "result": {
                    "status": "administrator",
                    "can_manage_topics": True,
                    "can_delete_messages": True,
                }
            }
        if action == "createForumTopic":
            chat = args["chat_id"]
            self.next_thread[chat] += 1
            return {"result": {"message_thread_id": self.next_thread[chat]}}
        if action == "deleteMessage":
            self.deletions.append(args.copy())
        if action == "deleteMessages":
            self.input_cleanups.append(args.copy())
        if action == "deleteForumTopic":
            self.deleted_topics.append(args.copy())
        if action == "sendMessage":
            if self.fail_send or (
                self.fail_entry and args["message_thread_id"] == self.topic
            ):
                self.fail_send = False
                self.fail_entry = False
                data = json.dumps({"parameters": {"retry_after": 60}}).encode()
                raise HTTPError(url, 429, "", {}, io.BytesIO(data))
            self.next_id += 1
            message = self.message(
                args["chat_id"], args["message_thread_id"], self.next_id, self.bot_id
            )
            message["text"] = args["text"]
            message["entities"] = args.get("entities", [])
            if "reply_markup" in args:
                message["reply_markup"] = args["reply_markup"]
            self.messages[self.next_id] = message
            self.deliveries.append(message)
            if any(
                entry.get("callback_data", "").startswith("u:")
                for row in args.get("reply_markup", {}).get("inline_keyboard", [])
                for entry in row
            ):
                self.panels.append(message)
            return {"result": {"message_id": self.next_id}}
        if action == "editMessageText":
            error = self.edit_errors.pop(0) if self.edit_errors else None
            if error is not None and not error[1]:
                raise self.edit_error(url, error[0])
            original = self.messages[args["message_id"]]
            self.messages[args["message_id"]] = {
                **original,
                "text": args["text"],
                "entities": args.get("entities", []),
                "reply_markup": args["reply_markup"],
            }
            if error is not None:
                self.unconfirmed_panel = self.messages[args["message_id"]]
                raise self.edit_error(url, error[0])
        return {"result": True}

    @staticmethod
    def edit_error(url, code):
        payload = json.dumps({"parameters": {"retry_after": 60}}).encode()
        return HTTPError(url, code, "edit failed", {}, io.BytesIO(payload))

    def message(self, chat, thread, msg_id, user):
        return {
            "chat": {"id": chat, "type": "supergroup", "is_forum": True},
            "message_id": msg_id,
            "message_thread_id": thread,
            "from": {"id": user, "first_name": "Name"},
        }

    def update(self, **event):
        updates.handle_update(
            event, self.groups, self.make_group, self.api, "TestBot", self.bot_id
        )

    def write_png(self, name, workflow, proven=True):
        info = PngImagePlugin.PngInfo()
        if workflow is not None:
            if proven:
                for key, entry in workflow.items():
                    if entry["class_type"] == "CLIPTextEncode":
                        entry["_meta"] = {
                            workflow_canvas.TUNE_PROMPT: entry["inputs"]["text"].split(
                                ", old"
                            )[0],
                        }
            info.add_text("prompt", json.dumps(workflow))
        Image.new("RGB", (8, 8)).save(self.root / name, pnginfo=info)

    def source(
        self, name, *, chat=chat, thread=topic, ref=None, sender=bot_id, native=True
    ):
        message = self.message(chat, thread, self.source_id, sender)
        message["photo"] = [{"file_id": "preview"}]
        toolbar = [[telegram_api.button("Original", f"original:{name}")]]
        if native:
            toolbar.append(
                [telegram_api.button("Tune", "tune:" + ":".join(map(str, ref or ())))]
            )
        message["reply_markup"] = {"inline_keyboard": toolbar}
        return message

    def button(self, message, operation, *, user=alice, query_id=None):
        if query_id is None:
            self.next_query += 1
            query_id = str(self.next_query)
        data = next(
            entry["callback_data"]
            for row in message["reply_markup"]["inline_keyboard"]
            for entry in row
            if entry.get("callback_data", "").endswith(operation)
        )
        self.update(
            callback_query={
                "id": query_id,
                "message": message,
                "from": {"id": user, "first_name": "Name"},
                "data": data,
            }
        )

    def press(self, panel, action, *, user=alice):
        self.button(self.messages[panel], ":" + action, user=user)

    def reply(self, quoted, text, *, user=alice, chat=chat, thread=None, **fields):
        self.next_id += 1
        thread = quoted["message_thread_id"] if thread is None else thread
        message = self.message(chat, thread, self.next_id, user)
        self.update(
            message={**message, "text": text, "reply_to_message": quoted, **fields}
        )
        return message["message_id"]

    def enter(self, panel, field, text, *, user=alice, **fields):
        if field in ("positive", "negative"):
            self.press(panel, "menu:" + field, user=user)
        self.press(panel, "ask:" + field, user=user)
        self.reply(self.deliveries[-1], text, user=user, **fields)

    def test_main_menu_fits_button_rows_in_every_language(self):
        group = self.groups[self.chat]
        panel = tuning.TunePanels(group)
        route = topic_sessions.TopicSession(
            self.topic, 300, self.alice, None, source_image=self.source_id
        )
        draft = tuning.TuneDraft(route, "source.png", None, {}, False)
        expected = {
            "en": [1, 1, 2, 2, 2, 2, 1, 2],
            "ja": [1, 1, 1, 1, 2, 2, 2, 1, 2],
            "zh-Hans": [2, 2, 2, 2, 2, 1, 2],
            "zh-Hant": [2, 2, 2, 2, 2, 1, 2],
        }
        for language in LANGUAGES:
            with self.subTest(language=language):
                group.language = language
                keyboard = panel.view("token", draft)["reply_markup"]["inline_keyboard"]
                self.assertEqual(list(map(len, keyboard)), expected[language])
                for row in keyboard:
                    if len(row) > 1:
                        self.assertLessEqual(
                            max(width(entry["text"]) for entry in row), 18
                        )

    def test_sdxl_agreement_keeps_tune_draft_until_submit_is_pressed_again(self):
        group = self.groups[self.chat]
        group.sdxl_consent = sdxl_consent.SdxlConsent(self.root / "sdxl-consent.json")
        source_graph = graph()
        source_graph["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        self.write_png("source.png", source_graph)
        source = self.source("source.png")
        self.button(source, "tune:")
        panel = self.panels[-1]["message_id"]
        before = self.messages[panel].copy()
        draft = next(iter(group.tuning.drafts.values()))
        notice = {
            **self.message(self.chat, self.topic, 900, self.bot_id),
            "from": {"id": self.bot_id, "is_bot": True},
            "date": 1,
            "document": {
                "file_name": "LICENSE.md",
                "file_size": 14_109,
                "file_unique_id": "fixture-license",
            },
            "reply_to_message": source,
        }

        def upload(_api, _method, fields, _kind, _filename, _content, **_options):
            self.assertEqual(fields["reply_parameters"]["message_id"], self.source_id)
            notice["reply_markup"] = fields["reply_markup"]
            return {"result": notice}

        with patch.object(sdxl_consent, "upload", side_effect=upload) as send:
            self.press(panel, "submit")
            self.press(panel, "submit")
        send.assert_called_once()
        self.jobs.assert_not_called()
        self.assertIn(draft, group.tuning.drafts.values())
        self.assertEqual(self.messages[panel], before)
        data = notice["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.update(
            callback_query={
                "id": "agree",
                "message": notice,
                "from": {"id": self.alice, "is_bot": False},
                "data": data,
            }
        )
        self.assertIn({"chat_id": self.chat, "message_id": 900}, self.deletions)
        self.assertIn(draft, group.tuning.drafts.values())
        self.jobs.assert_not_called()
        self.press(panel, "submit")
        self.jobs.assert_called_once()
        self.assertNotIn(draft, group.tuning.drafts.values())

    def test_tune_native_preflight_and_final_denial_keep_the_same_draft(self):
        group = self.groups[self.chat]
        group.idle = SimpleNamespace(jobs=[])
        group.renderer = Mock()
        group.renderer.submit.side_effect = lambda *_args: Future()
        group.sdxl_consent = sdxl_consent.SdxlConsent(self.root / "sdxl-consent.json")
        workflow = json.loads(state.WORKFLOW.read_bytes())
        add_native_checkpoint(workflow)
        state.WORKFLOW.write_text(json.dumps(workflow), encoding="utf-8")
        self.write_png("blank.png", None)
        source = self.source("blank.png", native=False)
        self.reply(source, "/tune@TestBot")
        panel = self.panels[-1]["message_id"]
        self.press(panel, "defaults")
        self.enter(panel, "positive", "synthetic fox")
        self.enter(panel, "negative", "-")
        token, draft = next(iter(group.tuning.drafts.items()))
        before = self.messages[panel].copy()
        notice = {
            **self.message(self.chat, self.topic, 900, self.bot_id),
            "from": {"id": self.bot_id, "is_bot": True},
            "date": 1,
            "document": {
                "file_name": "LICENSE.md",
                "file_size": 14_109,
                "file_unique_id": "fixture-license",
            },
            "reply_to_message": source,
        }

        def upload(_api, _method, fields, _kind, _filename, _content, **_options):
            self.assertEqual(fields["reply_parameters"]["message_id"], self.source_id)
            notice["reply_markup"] = fields["reply_markup"]
            return {"result": notice}

        def preflight():
            self.press(panel, "submit")
            [(future, _)] = group.tuning.checkpoint_checks.items()
            work, argument = group.renderer.submit.call_args.args
            future.set_result(work(argument))
            group.tuning.pump()

        def render():
            reply, job, canvas = self.jobs.call_args.args
            future, progress = self.jobs.return_value
            job(reply, canvas, progress)
            future.set_result(None)
            group.tuning.pump()

        ordinary = graph()
        builtin = graph()
        builtin["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        progress = Mock(
            owner=self.alice, saved=None, submission_started=False, tr=group.tr
        )
        self.jobs.return_value = Future(), progress
        with (
            patch.object(
                comfy_models,
                "preview_workflow",
                side_effect=[
                    comfy_api.ComfyError("cli_failed"),
                    ordinary,
                    builtin,
                    builtin,
                    builtin,
                ],
            ),
            patch.object(sdxl_consent, "upload", side_effect=upload) as send,
            patch.object(group, "output_folder", return_value=self.root),
            patch.object(bot_jobs, "place_images"),
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                use_available_models=Mock(),
                check_comfy_workspace=Mock(),
                watch_history=Mock(),
                post_comfy=Mock(),
                comfy=Mock(side_effect=comfy_jobs.Cancelled),
            ),
        ):
            preflight()
            self.jobs.assert_not_called()
            send.assert_not_called()
            self.assertEqual(self.deliveries[-1]["text"], group.tr("sdxl_notice_retry"))

            preflight()
            self.jobs.assert_called_once()
            self.press(panel, "submit")
            group.renderer.submit.assert_called()
            self.jobs.assert_called_once()
            render()
            comfy_jobs.comfy.assert_not_called()
            send.assert_called_once()
            self.assertIs(group.tuning.drafts[token], draft)
            self.assertEqual(self.messages[panel], before)
            self.assertNotIn(token, group.tuning.pending_submissions)

            data = notice["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
            self.update(
                callback_query={
                    "id": "agree-native",
                    "message": notice,
                    "from": {"id": self.alice, "is_bot": False},
                    "data": data,
                }
            )
            self.jobs.assert_called_once()
            self.jobs.return_value = Future(), progress
            progress.on_workflow.side_effect = lambda _workflow: setattr(
                progress, "submission_started", True
            )
            preflight()
            self.assertIs(group.tuning.drafts[token], draft)
            render()
            comfy_jobs.comfy.assert_called_once()
        self.assertEqual(self.jobs.call_count, 2)
        self.assertNotIn(token, group.tuning.drafts)

    def test_supported_native_tune_keeps_draft_if_only_final_preview_finds_sdxl(self):
        group = self.groups[self.chat]
        group.renderer = Mock()
        group.sdxl_consent = sdxl_consent.SdxlConsent(self.root / "sdxl-consent.json")
        workflow = json.loads(state.WORKFLOW.read_bytes())
        add_native_checkpoint(workflow)
        nested = workflow["definitions"]["subgraphs"][0]["nodes"][0]
        workflow_defaults.set_widget(nested, "ckpt_name", "ordinary.safetensors")
        self.assertFalse(group.needs_checkpoint_preflight(workflow))
        self.assertTrue(group.has_native_checkpoint_preview(workflow))
        state.WORKFLOW.write_text(json.dumps(workflow), encoding="utf-8")
        self.write_png("blank.png", None)
        self.reply(self.source("blank.png", native=False), "/tune@TestBot")
        panel = self.panels[-1]["message_id"]
        self.press(panel, "defaults")
        self.enter(panel, "positive", "synthetic fox")
        self.enter(panel, "negative", "-")
        token, draft = next(iter(group.tuning.drafts.items()))
        original_panel = self.messages[panel].copy()
        builtin, ordinary = graph(), graph()
        builtin["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        submitted = []

        def render(canvas, progress):
            progress.admit_image_workflow(canvas, resolved=True)
            progress.submission_started = True
            submitted.append(canvas)
            raise comfy_jobs.Cancelled

        def submit_from_panel():
            future = Future()
            progress = Mock(
                owner=self.alice, saved=None, submission_started=False, tr=group.tr
            )
            self.jobs.return_value = future, progress
            self.press(panel, "submit")
            self.assertIs(group.tuning.drafts[token], draft)
            group.renderer.submit.assert_not_called()
            reply, job, canvas = self.jobs.call_args.args
            job(reply, canvas, progress)
            future.set_result(None)
            group.tuning.pump()

        with (
            patch.object(
                comfy_models, "preview_workflow", side_effect=[builtin, ordinary]
            ),
            patch.object(sdxl_consent, "upload", side_effect=OSError) as send,
            patch.object(group, "output_folder", return_value=self.root),
            patch.object(bot_jobs, "place_images"),
            patch.object(bot_jobs, "render", side_effect=render),
        ):
            submit_from_panel()
            send.assert_called_once()
            self.assertEqual(submitted, [])
            self.assertIs(group.tuning.drafts[token], draft)
            self.assertEqual(self.messages[panel], original_panel)
            self.assertNotIn(token, group.tuning.pending_submissions)
            submit_from_panel()
            self.assertEqual(len(submitted), 1)
            send.assert_called_once()
        self.assertNotIn(token, group.tuning.drafts)

    def test_two_people_tune_same_source_and_submit_independent_snapshots(self):
        self.write_png("source.png", graph(count=3))
        group = self.groups[self.chat]
        group.save_topic_settings(
            self.topic, {"steps": 49, "negative": "topic-negative"}
        )
        original_rooms = group.rooms_file.read_bytes()
        original_png = (self.root / "source.png").read_bytes()
        source = self.source("source.png", ref=("12", 1, 3))
        self.button(source, "tune:12:1:3", query_id="open-a")
        a = self.panels[-1]["message_id"]
        self.button(source, "tune:12:1:3", query_id="open-a")
        self.assertEqual(len(self.panels), 1)
        self.button(source, "tune:12:1:3", user=self.bob)
        b = self.panels[-1]["message_id"]
        for panel in (a, b):
            text = self.messages[panel]["text"]
            self.assertIn("Steps: 25", text)
            self.assertIn("Seed: 21", text)
            self.assertIn(group.tr("tune_batch"), text)
            self.assertNotIn("force", text)
        self.press(a, "menu:seed")
        self.press(a, "ask:seed")
        a_prompt = self.deliveries[-1]
        self.press(b, "menu:ckpt_name", user=self.bob)
        self.press(b, "pick:ab123456", user=self.bob)
        self.reply(a_prompt, "99", user=self.bob)  # cannot complete A's edit
        self.reply(a_prompt, str(MAX_SEED))
        stale_b = self.messages[b]
        self.press(b, "submit", user=self.alice)
        self.jobs.assert_not_called()
        self.press(b, "submit", user=self.bob)
        self.button(stale_b, ":submit", user=self.bob)
        self.press(a, "submit")
        self.assertEqual(self.jobs.call_count, 2)
        submitted_b, submitted_a = [call.args[2] for call in self.jobs.call_args_list]
        self.assertEqual(submitted_a["6"]["inputs"]["seed"], MAX_SEED)
        self.assertEqual(submitted_b["6"]["inputs"]["seed"], 21)
        self.assertEqual(submitted_a["4"]["inputs"]["ckpt_name"], "source.safetensors")
        self.assertEqual(
            submitted_b["4"]["inputs"]["ckpt_name"], "preferred.safetensors"
        )
        for call in self.jobs.call_args_list:
            reply, _, workflow = call.args
            self.assertEqual(
                reply,
                {
                    "chat_id": self.chat,
                    "message_thread_id": self.topic,
                    "reply_parameters": {"message_id": self.source_id},
                },
            )
            self.assertEqual(workflow["10"]["inputs"]["batch_size"], 1)
            self.assertEqual(workflow["5"]["inputs"]["text"], "current-force, cat")
            self.assertEqual(workflow["7"]["inputs"]["text"], "current-negative, blur")
        self.assertEqual(group.rooms_file.read_bytes(), original_rooms)
        self.assertEqual((self.root / "source.png").read_bytes(), original_png)

    def test_expired_cross_topic_cross_group_and_cancelled_controls(self):
        self.write_png("source.png", graph())
        self.button(self.source("source.png"), "tune:")
        a = self.panels[-1]
        for chat, thread in (
            (self.other_chat, self.topic),
            (self.chat, self.other_topic),
        ):
            self.button(
                {**a, **self.message(chat, thread, a["message_id"], self.bot_id)},
                ":submit",
            )
        self.button(self.source("source.png"), "tune:", user=self.bob)
        b = self.panels[-1]
        self.button(a, ":cancel")
        self.button(a, ":submit")
        self.button(b, ":submit", user=self.bob)
        self.assertEqual(self.jobs.call_count, 1)
        self.button(self.source("source.png"), "tune:")
        self.clock.return_value += topic_sessions.START_WINDOW
        self.button(self.panels[-1], ":submit")
        self.assertEqual(self.jobs.call_count, 1)

    def test_tuning_keeps_a_hidden_source_hidden_and_uses_the_topic_default(self):
        group = self.groups[self.chat]
        self.write_png("blank.png", None)
        for hidden, default, expected in (
            (False, False, False),
            (True, False, True),
            (False, True, True),
        ):
            with self.subTest(hidden=hidden, default=default):
                group.save_topic_settings(self.topic, {"spoiler": default})
                source = self.source("blank.png", native=False)
                if hidden:
                    source["has_media_spoiler"] = True
                self.reply(source, "/tune@TestBot")
                panel_id = self.panels[-1]["message_id"]
                self.press(panel_id, "defaults")
                # Formatting in a prompt never changes this.
                mark = [{"type": "spoiler", "offset": 0, "length": 3}]
                self.enter(panel_id, "positive", "cat", entities=mark)
                self.assertFalse(self.messages[panel_id].get("entities"))
                self.enter(panel_id, "negative", "-")
                self.jobs.reset_mock()
                self.press(panel_id, "submit")
                self.jobs.assert_called_once()
                self.assertIs(self.jobs.call_args.kwargs["spoiler"], expected)
                self.assertEqual(self.jobs.call_args.kwargs["owner"], self.alice)

    def test_tuning_applies_shared_prompts_without_showing_them(self):
        group = self.groups[self.chat]
        group.shared_prompts = shared_prompts.SharedPrompts(
            self.root / "shared.local.json"
        )
        group.shared_prompts.save_forced_prompts(
            {"positive": "bot-force", "negative": "bot-negative"}
        )
        self.write_png("blank.png", None)
        self.reply(self.source("blank.png", native=False), "/tune@TestBot")
        panel_id = self.panels[-1]["message_id"]
        self.press(panel_id, "defaults")
        self.enter(panel_id, "positive", "new cat, bot-force")
        self.assertIn("new cat, bot-force", self.messages[panel_id]["text"])
        self.enter(panel_id, "positive", "new cat")
        self.enter(panel_id, "negative", "-")
        self.assertNotIn("bot-", self.messages[panel_id]["text"])
        self.press(panel_id, "submit")
        workflow = self.jobs.call_args.args[2]
        for side, text in (
            ("positive", "bot-force, current-force, new cat"),
            ("negative", "bot-negative, current-negative"),
        ):
            prompt = workflow_canvas.prompt_node(workflow, side)
            self.assertEqual(workflow_defaults.get_widget(prompt, "text"), text)

    def test_filter_checks_positive_and_freezes_group_rules_before_uploading_batch(
        self,
    ):
        group = self.groups[self.chat]
        other = self.groups[self.other_chat]
        group.save_generation_settings(
            content_filter_enabled=True,
            content_filter_terms=["blocked subject"],
            tag_threshold=0.55,
        )
        group.forced_prompts = {"negative": "blocked subject"}
        tag_workflow = self.root / "tag-workflow.json"
        tag_workflow.touch()

        def generate(text, *, chat=self.chat):
            message = self.message(chat, self.topic, 301, self.alice)
            self.update(message={**message, "text": text})

        with patch.object(state, "TAG_WORKFLOW", tag_workflow):
            generate("(BLOCKED_subject:1.2)")
            self.jobs.assert_not_called()
            self.assertEqual(
                self.deliveries[-1]["text"], group.tr("filter_prompt_blocked")
            )
            group.forced_prompts["positive"] = "blocked subject"
            generate("unrelated")
            self.jobs.assert_not_called()
            del group.forced_prompts["positive"]
            shared = shared_prompts.SharedPrompts(self.root / "shared.local.json")
            shared.save_forced_prompts({"positive": "blocked subject"})
            group.shared_prompts = shared
            generate("unrelated")
            self.jobs.assert_not_called()
            shared.save_forced_prompts({"negative": "blocked subject"})
            generate("approved")
            reply, job, workflow = self.jobs.call_args.args
            group.save_generation_settings(
                content_filter_terms=["other term"], tag_threshold=0.9
            )
            generate("blocked subject", chat=self.other_chat)
            self.assertEqual(self.jobs.call_args.args[1].func, other.render_and_reply)

        paths = []
        for index in range(2):
            path = self.root / f"image-{index}.png"
            path.write_bytes(b"image")
            output = next(
                str(node["id"])
                for node in workflow["nodes"]
                if node["type"] == "SaveImage"
            )
            paths.append(
                (
                    {"filename": path.name, "subfolder": "", "type": "output"},
                    (output, index, 2),
                )
            )
        for responses, notice in (
            (["fine", "blocked_subject"], "filter_image_blocked"),
            (["fine", OSError("tagging failed")], "filter_unavailable"),
            (["fine", ""], None),
        ):
            with self.subTest(notice=notice):
                progress = Mock(cover=chat_covers.JobState(False))
                with (
                    patch.object(bot_jobs, "render", return_value=paths),
                    patch.object(bot_jobs, "fetch_render_image", return_value=b"image"),
                    patch.object(bot_jobs, "tag_image", side_effect=responses) as tag,
                    patch.object(bot_jobs, "send_photo") as upload,
                ):

                    def send(*args, **kwargs):
                        self.assertEqual(tag.call_count, 2)
                        return {"message_id": 1}, False

                    upload.side_effect = send
                    job(reply, workflow, progress)
                self.assertEqual(
                    [call.args[1] for call in tag.call_args_list], [0.55, 0.55]
                )
                if notice:
                    upload.assert_not_called()
                    progress.show.assert_called_with(group.tr(notice), final=True)
                else:
                    self.assertEqual(upload.call_count, 2)
                    progress.close.assert_called_once_with()
                    for call in upload.call_args_list:
                        destination = call.args[1]
                        self.assertEqual(destination["chat_id"], self.chat)
                        self.assertEqual(destination["message_thread_id"], self.topic)
                        self.assertEqual(
                            destination["reply_parameters"]["message_id"], 301
                        )

    def test_filter_gates_rerender_hires_and_tune_without_consuming_rejected_draft(
        self,
    ):
        group = self.groups[self.chat]
        group.save_generation_settings(
            content_filter_enabled=True,
            content_filter_terms=["cat"],
            tag_threshold=0.55,
        )
        self.write_png("filter-source.png", graph(count=3))
        source = self.source("filter-source.png")
        tag_workflow = self.root / "tag-workflow.json"
        tag_workflow.touch()
        with (patch.object(state, "TAG_WORKFLOW", tag_workflow),):
            for action in ("again", "again4", "hires"):
                before = len(self.deliveries)
                group.handle_image(action, source, self.root / "filter-source.png")
                self.assertEqual(len(self.deliveries), before + 1)
                self.assertEqual(
                    self.deliveries[-1]["text"], group.tr("filter_prompt_blocked")
                )
            self.button(source, "tune:")
            panel = self.panels[-1]["message_id"]
            self.press(panel, "submit")
            self.jobs.assert_not_called()
            self.enter(panel, "positive", "owl")
            self.press(panel, "submit")
            self.jobs.assert_called_once()
            self.assertEqual(
                self.jobs.call_args.args[0]["message_thread_id"], self.topic
            )

    def test_filter_fails_closed_if_tagger_or_image_route_is_unknown(self):
        group = self.groups[self.chat]
        group.save_generation_settings(
            content_filter_enabled=True,
            content_filter_terms=["blocked"],
            tag_threshold=0.55,
        )
        workflow = graph()
        with self.assertRaisesRegex(comfy_api.ComfyError, "^filter_unavailable$"):
            group.prepare_render(workflow)
        tag_workflow = self.root / "tag-workflow.json"
        tag_workflow.touch()
        with patch.object(state, "TAG_WORKFLOW", tag_workflow):
            workflow["11"]["class_type"] = "UnknownImageNode"
            with self.assertRaisesRegex(comfy_api.ComfyError, "^filter_unavailable$"):
                group.prepare_render(workflow)
            workflow["11"]["class_type"] = "ImageScale"
            job = group.prepare_render(workflow)
        progress = Mock()
        with (
            patch.object(
                bot_jobs, "render", return_value=[(self.root / "unverified.png", None)]
            ),
            patch.object(bot_jobs, "send_photo") as upload,
        ):
            job({}, workflow, progress)
        upload.assert_not_called()
        progress.show.assert_called_with(group.tr("filter_unavailable"), final=True)

    def test_filter_does_not_upload_partial_or_malformed_wdtagger_history(self):
        group = self.groups[self.chat]
        group.save_generation_settings(
            content_filter_enabled=True,
            content_filter_terms=["blocked"],
            tag_threshold=0.55,
        )
        clean = graph(count=3)
        tag_workflow = self.root / "tag-workflow.json"
        tag_workflow.touch()
        with patch.object(state, "TAG_WORKFLOW", tag_workflow):
            job = group.prepare_render(clean)
        paths = []
        for index in range(3):
            path = self.root / f"test-{index}.png"
            path.write_bytes(b"image")
            paths.append(
                (
                    {"filename": path.name, "subfolder": "", "type": "output"},
                    ("12", index, 3),
                )
            )
        success = {"status_str": "success", "completed": True}
        for name, status, texts, uploads in (
            (
                "failed with partial output",
                {"status_str": "error", "completed": False},
                ["fine"],
                0,
            ),
            (
                "incomplete despite success",
                {"status_str": "success", "completed": False},
                ["fine"],
                0,
            ),
            ("missing completion status", {"status_str": "success"}, ["fine"], 0),
            ("scalar text", success, "blocked", 0),
            ("extra text", success, ["fine", "blocked"], 0),
            ("one empty string", success, [""], 3),
        ):
            with self.subTest(name=name):
                progress = Mock(cover=chat_covers.JobState(False))
                histories = [
                    {"status": success, "outputs": {"3": {"text": ["fine"]}}},
                    {"status": success, "outputs": {"3": {"text": ["fine"]}}},
                    {"status": status, "outputs": {"3": {"text": texts}}},
                ]
                with (
                    patch.object(bot_jobs, "render", return_value=paths),
                    patch.object(bot_jobs, "fetch_render_image", return_value=b"image"),
                    patch.object(
                        comfy_tagger,
                        "run_workflow",
                        side_effect=[{"prompt_id": str(i)} for i in range(3)],
                    ) as run,
                    patch.object(
                        comfy_tagger,
                        "request_json",
                        side_effect=[
                            {str(i): history} for i, history in enumerate(histories)
                        ],
                    ),
                    patch.object(
                        bot_jobs, "send_photo", return_value=({"message_id": 1}, False)
                    ) as upload,
                ):
                    job(
                        {"reply_parameters": {"message_id": self.source_id}},
                        clean,
                        progress,
                    )
                    self.assertEqual(upload.call_count, uploads)
                self.assertEqual(
                    [
                        call.args[0]["1"]["inputs"]["image"]
                        for call in run.call_args_list
                    ],
                    [f"test-{i}.png [output]" for i in range(3)],
                )
                if uploads:
                    progress.close.assert_called_once_with()
                else:
                    progress.show.assert_called_with(
                        group.tr("filter_unavailable"), final=True
                    )

    def test_selected_hires_keeps_source_and_edits_only_active_stage(self):
        original = graph(count=4)
        self.write_png("selected.png", original)
        hires = comfy_images.add_hires(
            original, self.root / "selected.png", "upscale.pth"
        )
        hires["105"]["inputs"]["seed"] = 42
        self.write_png("hires.png", hires)
        self.button(self.source("hires.png", ref=("12", 0, 1)), "tune:12:0:1")
        panel = self.panels[-1]["message_id"]
        self.assertIn("Seed: 42", self.messages[panel]["text"])
        self.assertIn(
            self.groups[self.chat].tr("tune_hires_stage"), self.messages[panel]["text"]
        )
        self.enter(panel, "size", "768 × 1024")
        self.press(panel, "submit")
        workflow = self.jobs.call_args.args[2]
        self.assertEqual(workflow_canvas.graph_nodes(workflow, "KSampler"), ["105"])
        self.assertEqual(workflow["103"]["inputs"]["width"], 768)
        self.assertEqual(workflow["103"]["inputs"]["height"], 1024)
        selection = workflow[workflow["102"]["inputs"]["image"][0]]
        self.assertEqual(selection["inputs"]["image"], "selected.png [output]")
        (self.root / "selected.png").unlink()
        self.button(self.source("hires.png"), "tune:")
        self.assertEqual(
            self.deliveries[-1]["text"],
            self.groups[self.chat].tr("tune_selected_missing"),
        )
        self.assertEqual(self.jobs.call_count, 1)

    def test_tuned_standard_result_keeps_its_builtin_hires_action_and_parameters(self):
        original = graph()
        original["6"]["inputs"]["scheduler"] = "simple"
        original = comfy_images.add_hires(
            original, self.root / "source.png", "upscale.pth"
        )
        original["105"]["inputs"]["scheduler"] = "karras"
        original["108"] = node(
            "ComfySwitchNode", switch=False, on_false=["8", 0], on_true=["107", 0]
        )
        original["11"]["inputs"]["image"] = ["108", 0]
        self.write_png("source.png", original)
        group = self.groups[self.chat]
        group.save_topic_settings(self.topic, {"negative": "topic-negative"})

        self.button(self.source("source.png"), "tune:")
        panel = self.panels[-1]["message_id"]
        self.press(panel, "menu:ckpt_name")
        self.press(panel, "pick:ab123456")
        self.press(panel, "menu:sampler_name")
        self.press(panel, f"pick:{zlib.crc32(b'heun'):08x}")
        self.press(panel, "menu:seed")
        self.press(panel, "ask:seed")
        self.reply(self.deliveries[-1], "71")
        for field, value in (
            ("steps", "36"),
            ("cfg", "8.25"),
            ("size", "768×1024"),
            ("positive", "owl"),
            ("negative", "mist"),
        ):
            self.enter(panel, field, value)
        self.press(panel, "submit")

        tuned = self.jobs.call_args.args[2]
        self.assertFalse(tuned["108"]["inputs"]["switch"])
        self.assertEqual(tuned["11"]["inputs"]["image"], ["108", 0])
        self.write_png("tuned.png", tuned, proven=False)
        with patch.object(chat_photos, "upload") as upload:
            chat_photos.send_photo(
                self.api,
                {"chat_id": self.chat, "message_thread_id": self.topic},
                self.root / "tuned.png",
                group.tr,
            )
        image = self.source("tuned.png")
        image["reply_markup"] = upload.call_args.args[2]()["reply_markup"]
        group.forced_prompts = {
            "positive": "later-force",
            "negative": "later-negative",
        }
        self.button(image, "hires:tuned.png")

        self.assertEqual(self.jobs.call_count, 2)
        reply, _, hires = self.jobs.call_args.args
        self.assertEqual(reply["reply_parameters"]["message_id"], self.source_id)
        self.assertTrue(hires["108"]["inputs"]["switch"])
        self.assertEqual(hires["10"]["inputs"]["batch_size"], 1)
        self.assertEqual(hires["4"]["inputs"]["ckpt_name"], "preferred.safetensors")
        for key, steps in (("6", 36), ("105", 18)):
            sampler = hires[key]["inputs"]
            self.assertEqual(
                (
                    sampler["seed"],
                    sampler["cfg"],
                    sampler["sampler_name"],
                    sampler["scheduler"],
                    sampler["steps"],
                ),
                (71, 8.25, "heun", "simple", steps),
            )
        self.assertEqual(
            [hires["103"]["inputs"][axis] for axis in ("width", "height")],
            workflow_upscale.hires_size(768, 1024),
        )
        self.assertEqual(hires["5"]["inputs"]["text"], "later-force, owl")
        self.assertEqual(hires["7"]["inputs"]["text"], "later-negative, mist")
        self.assertEqual(
            group.topic_overrides(self.topic)["negative"], "topic-negative"
        )

    def test_rendered_photo_keyboard_opens_exact_output_with_canvas_provenance(self):
        actual = graph(seed=313)
        plan = workflow_prompts.build_workflow(comfy_models.load_workflow(), "owl")
        workflow_prompts.apply_group_prompts(
            plan,
            "soft focus",
            {"positive": ["opaque force"], "negative": []},
            record_base=("positive", "negative"),
        )
        self.assertNotIn(
            workflow_canvas.TUNE_PROMPT, comfy_models.load_workflow().get("extra", {})
        )
        actual["5"]["inputs"]["text"] = "owl, opaque force"
        actual["7"]["inputs"]["text"] = "soft focus"
        positive_id = str(workflow_canvas.prompt_node(plan, "positive")["id"])
        mapped_base = {
            "5": plan["extra"][workflow_canvas.TUNE_PROMPT][positive_id],
            "7": "soft focus",
        }
        info = PngImagePlugin.PngInfo()
        info.add_text("prompt", json.dumps(actual))
        info.add_text(
            "workflow",
            json.dumps({"extra": {workflow_canvas.TUNE_PROMPT: mapped_base}}),
        )
        path = self.root / "canvas.png"
        Image.new("RGB", (8, 8)).save(path, pnginfo=info)
        with (patch.object(chat_photos, "upload") as upload,):
            chat_photos.send_photo(
                self.api,
                {"chat_id": self.chat, "message_thread_id": self.topic},
                path,
                self.groups[self.chat].tr,
                ("12", 0, 1),
                can_upscale=True,
            )
        args = upload.call_args.args
        self.assertEqual(args[1], "sendPhoto")
        keyboard = args[2]()["reply_markup"]
        self.assertEqual(
            {
                entry["callback_data"].split(":")[0]
                for row in keyboard["inline_keyboard"]
                for entry in row
            },
            {"again", "again4", "hires", "original", "tune", "cover"},
        )
        source = self.source("canvas.png")
        source["reply_markup"] = keyboard
        self.button(source, "tune:12:0:1")
        card = self.panels[-1]["text"]
        for value in ("313", "owl", "soft focus"):
            self.assertIn(value, card)
        self.assertNotIn("opaque force", card)


if __name__ == "__main__":
    unittest.main()
