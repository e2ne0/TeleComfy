"""Exercise image admission through real dispatch with synthetic workflows."""

import hashlib
import io
import json
import tempfile
import unittest
from concurrent.futures import Future
from contextlib import ExitStack
from pathlib import Path
from queue import SimpleQueue
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image, PngImagePlugin

from app.chat import sdxl_consent, updates
from app.chat.bot import Bot
from app.chat.bot import jobs as bot_jobs
from app.chat.delivery import Delivery, PreparedImage, PreparedReply
from app.chat.progress import Progress
from app.chat.saved_jobs import SavedJobs
from app.comfy import jobs as comfy_jobs
from app.comfy import models, state
from app.comfy.idle import IdleTimer
from app.messaging import telegram_api
from app.setup.assets import CHECKPOINT
from app.translations import LANGUAGES
from app.workflow.workflow_defaults import fill_models, find_node, set_widget
from tests.fake_telegram import FakeTransport, ForumMessages
from tests.test_tuning import graph, node
from tests.workflows import add_native_checkpoint, filled_example


class SdxlConsentTest(unittest.TestCase):
    chat, other_chat = -101, -102
    thread = 15
    alice, bob = 51, 52
    api = "https://telegram.test/bot"
    bot_id = 9

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.template = filled_example(self.root)
        self.host_checkpoint(CHECKPOINT.name)
        self.tag_template = self.root / "tags.json"
        self.store = sdxl_consent.SdxlConsent(self.root / "agreement.json")
        self.jobs = SavedJobs(self.root / "jobs")
        self.renderer = Mock()
        self.renderer.submit.side_effect = lambda *args, **kwargs: Future()
        self.forum = ForumMessages(self.fallback)
        self.uploads, self.answers = [], []
        self.unknown_upload = False
        self.next_query = 0
        stack.enter_context(
            patch.multiple(
                state,
                DATA=self.root,
                WORKFLOW=self.template,
                TAG_WORKFLOW=self.tag_template,
                OUTPUT=self.root,
                ROOMS_FILE=self.root / "rooms.json",
            )
        )
        stack.enter_context(
            patch.object(telegram_api, "_active_transport", FakeTransport(self.forum))
        )
        self.start = stack.enter_context(patch.object(bot_jobs, "start_comfy"))
        self.groups = {chat: self.group(chat) for chat in (self.chat, self.other_chat)}

    def host_checkpoint(self, name):
        template = json.loads(self.template.read_bytes())
        fill_models(template, checkpoint=name, missing=(CHECKPOINT.name,))
        self.template.write_text(json.dumps(template), encoding="utf-8")

    def stale_output_destination(self, index):
        template = json.loads(self.template.read_bytes())
        slot = next(
            slot
            for slot in find_node(template, "SaveImage")["inputs"]
            if slot["name"] == "images"
        )
        edge = next(link for link in template["links"] if link[0] == slot["link"])
        edge[index] = 9999
        self.template.write_text(json.dumps(template), encoding="utf-8")

    def group(self, chat):
        idle = SimpleNamespace(pending_render=lambda: 0, jobs=[])
        group = Bot(
            self.api, chat, idle, self.renderer, SimpleQueue(), sdxl_consent=self.store
        )
        group.initialized = True
        group.language = "en"
        group.saved_jobs = self.jobs
        return group

    def fallback(self, url, fields, **options):
        if url.endswith("/getChat"):
            return {"result": {"title": "Fixture group"}}
        if url.endswith("/sendDocument"):
            kind, filename, content = options["file"]
            self.assertEqual((kind, filename), ("document", "LICENSE.md"))
            self.assertEqual(len(content), 14109)
            self.assertEqual(
                hashlib.sha256(content).hexdigest(),
                "19b6998b569b53ac1fc2158a8a3202c8699a9a4605b47075715d9c96be7fb6d0",
            )
            notice = self.forum.add(
                fields["chat_id"],
                fields["message_thread_id"],
                date=1,
                document={
                    "file_name": filename,
                    "file_size": len(content),
                    "file_unique_id": "fixture-license",
                },
                reply_to_message=self.forum.messages[
                    (fields["chat_id"], fields["reply_parameters"]["message_id"])
                ],
                **{
                    name: fields[name]
                    for name in ("caption", "reply_markup", "reply_parameters")
                },
            )
            self.uploads.append(notice)
            if self.unknown_upload:
                raise TimeoutError
            return {"result": notice.copy()}
        if url.endswith("/answerCallbackQuery"):
            self.answers.append(fields.get("text"))
            return {"result": True}
        self.fail(f"Unexpected request to {url}")

    def dispatch(self, **update):
        updates.handle_update(
            update, self.groups, self.group, self.api, "TestBot", self.bot_id
        )

    def prompt(self, user=alice, chat=chat, **fields):
        message = self.forum.add(
            chat, self.thread, sender=user, text="synthetic fixture", **fields
        )
        self.dispatch(message=message)
        return message

    def press(self, message, user=alice, *, data=None, bot=False):
        self.next_query += 1
        if data is None:
            data = message["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.dispatch(
            callback_query={
                "id": str(self.next_query),
                "message": message,
                "from": {"id": user, "is_bot": bot},
                "data": data,
            }
        )

    def test_notice_identity_persistence_and_restart(self):
        for language in LANGUAGES:
            self.groups[self.chat].language = language
            original = self.prompt()
            notice = self.uploads[-1]
            self.assertEqual(
                notice["caption"], self.groups[self.chat].tr("sdxl_agreement")
            )
            self.assertEqual(notice["message_thread_id"], self.thread)
            self.assertEqual(notice["chat"], original["chat"])
            self.assertEqual(
                notice["reply_parameters"]["message_id"], original["message_id"]
            )
            self.assertEqual(original["from"]["id"], self.alice)
            self.dispatch(message=original)
            self.assertIs(self.uploads[-1], notice)
        self.assertEqual(len(self.uploads), len(LANGUAGES))
        denied = (
            ({**notice, "message_id": notice["message_id"] + 1}, self.alice),
            ({**notice, "message_thread_id": self.thread + 1}, self.alice),
            ({**notice, "chat": {**notice["chat"], "id": self.other_chat}}, self.alice),
            ({**notice, "forward_origin": {"type": "user"}}, self.alice),
            ({**notice, "from": {"id": self.bob, "is_bot": True}}, self.alice),
            ({**notice, "date": 0}, self.alice),
            ({**notice, "document": None}, self.alice),
            (
                {
                    **notice,
                    "document": {**notice["document"], "file_unique_id": "different"},
                },
                self.alice,
            ),
            ({**notice, "reply_to_message": None}, self.alice),
            (
                {
                    **notice,
                    "reply_to_message": {
                        **original,
                        "message_id": original["message_id"] + 1,
                    },
                },
                self.alice,
            ),
            (notice, self.bob),
        )
        for message, user in denied:
            self.press(message, user)
        self.press(notice, bot=True)
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.forum.deleted, set())
        self.renderer.submit.assert_not_called()
        self.assertEqual(list(self.jobs.read()), [])
        self.start.assert_not_called()

        with patch.object(sdxl_consent, "write_json", side_effect=PermissionError):
            self.press(notice)
        self.assertEqual(
            self.answers[-1], self.groups[self.chat].tr("sdxl_agreement_retry")
        )
        self.assertEqual(self.forum.deleted, set())
        self.press(notice)
        self.press(notice)
        self.assertEqual(
            json.loads(self.store.path.read_bytes()),
            {sdxl_consent.TERMS_DIGEST: [self.alice]},
        )
        self.assertEqual(self.forum.deleted, {(self.chat, notice["message_id"])})
        self.assertIn((self.chat, original["message_id"]), self.forum.messages)
        self.renderer.submit.assert_not_called()

        self.store = sdxl_consent.SdxlConsent(self.store.path)
        self.groups = {chat: self.group(chat) for chat in self.groups}
        self.press(self.uploads[0])
        self.assertEqual(
            self.answers[-1], self.groups[self.chat].tr("sdxl_notice_stale")
        )
        self.prompt(chat=self.other_chat)
        self.prompt(user=self.bob, chat=self.other_chat)
        self.prompt(sender_chat={"id": self.chat})
        self.assertEqual(self.renderer.submit.call_count, 1)
        self.assertEqual(len(list(self.jobs.read())), 1)
        self.assertEqual(len(self.uploads), len(LANGUAGES) + 1)

    def test_saved_agreement_retries_cleanup_only_for_the_same_requester_and_notice(
        self,
    ):
        calls = []
        persisted = []
        send = sdxl_consent.request
        for index, outcome in enumerate(("deleted", "already_absent", "exhausted")):
            with self.subTest(outcome=outcome):
                owner = self.alice + 10 + index
                persisted.append(owner)
                original = self.prompt(owner)
                notice = self.uploads[-1]
                target = (self.chat, notice["message_id"])
                calls.clear()

                def request(api, method, fields, **kwargs):
                    if method == "deleteMessage":
                        calls.append((fields["chat_id"], fields["message_id"]))
                        self.assertEqual(
                            json.loads(self.store.path.read_bytes()),
                            {sdxl_consent.TERMS_DIGEST: persisted},
                        )
                        if len(calls) == 1 or outcome == "exhausted":
                            raise TimeoutError
                        if outcome == "already_absent":
                            raise HTTPError(
                                api,
                                400,
                                "",
                                {},
                                io.BytesIO(
                                    b'{"description":"Bad Request: message to delete not found"}'
                                ),
                            )
                    return send(api, method, fields, **kwargs)

                with (
                    patch.object(sdxl_consent, "request", side_effect=request),
                    patch.object(
                        sdxl_consent, "write_json", wraps=sdxl_consent.write_json
                    ) as save,
                ):
                    self.press(notice, owner)
                    self.assertIn(target, self.forum.messages)
                    self.assertEqual(calls, [target])
                    self.press(notice, self.bob)
                    self.press(
                        {**notice, "message_id": notice["message_id"] + 1}, owner
                    )
                    self.press({**notice, "message_thread_id": self.thread + 1}, owner)
                    self.press({**notice, "forward_origin": {"type": "user"}}, owner)
                    self.assertEqual(calls, [target])
                    if outcome == "already_absent":
                        del self.forum.messages[target]
                    for _ in range(sdxl_consent.MAX_DELETE_ATTEMPTS + 1):
                        self.press(notice, owner)
                    save.assert_called_once()

                attempts = (
                    sdxl_consent.MAX_DELETE_ATTEMPTS if outcome == "exhausted" else 2
                )
                self.assertEqual(calls, [target] * attempts)
                self.assertEqual(target in self.forum.messages, outcome == "exhausted")
                self.assertEqual(
                    self.answers[-1], self.groups[self.chat].tr("sdxl_notice_stale")
                )
                self.assertIn((self.chat, original["message_id"]), self.forum.messages)
        self.assertEqual(len(self.uploads), 3)
        self.renderer.submit.assert_not_called()
        self.assertEqual(list(self.jobs.read()), [])

    def test_unknown_upload_requires_original_document_and_never_submits(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        image = self.image_buttons(source)
        self.unknown_upload = True
        self.press(image)
        self.press(image)
        self.assertEqual(len(self.uploads), 1)
        notice = self.uploads[-1]
        for changes in (
            {"date": None},
            {"date": 0},
            {"message_thread_id": self.thread + 1},
            {"chat": {**notice["chat"], "id": self.other_chat}},
            {"reply_to_message": None},
            {"reply_to_message": {**image, "message_id": image["message_id"] + 1}},
            {
                "reply_to_message": {
                    **image,
                    "chat": {**image["chat"], "id": self.other_chat},
                }
            },
            {"reply_to_message": {**image, "message_thread_id": self.thread + 1}},
            {"document": None},
            {"document": {**notice["document"], "file_size": 1}},
            {"document": {**notice["document"], "file_name": "copy.md"}},
            {"from": {"id": self.bob, "is_bot": True}},
            {"sender_chat": notice["chat"]},
            {"forward_origin": {"type": "user"}},
            {"via_bot": notice["from"]},
        ):
            with self.subTest(changes=changes):
                self.press({**notice, **changes})
                self.assertFalse(self.store.path.exists())
        data = notice["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
        self.press(
            {
                **notice,
                "reply_markup": {
                    "inline_keyboard": [[telegram_api.button("Fake", data + "0")]]
                },
            }
        )
        self.press(notice, user=self.bob)
        self.assertFalse(self.store.path.exists())
        self.assertEqual(self.forum.deleted, set())
        with patch.object(sdxl_consent, "write_json", side_effect=PermissionError):
            self.press(notice)
        self.assertFalse(self.store.path.exists())
        self.press({**notice, "message_id": notice["message_id"] + 1})
        self.press({**notice, "document": None})
        self.press(
            {
                **notice,
                "document": {**notice["document"], "file_unique_id": "different"},
            }
        )
        self.press({**notice, "reply_to_message": None})
        self.assertFalse(self.store.path.exists())
        self.press(notice)
        self.press(notice)
        self.assertEqual(self.forum.deleted, {(self.chat, notice["message_id"])})
        self.assertIn((self.chat, image["message_id"]), self.forum.messages)
        self.renderer.submit.assert_not_called()
        self.press(image)
        self.renderer.submit.assert_called_once()
        self.assertEqual(len(self.uploads), 1)

    def test_corrupt_store_fails_closed(self):
        self.store.path.write_text("broken", encoding="utf-8")
        self.prompt()
        self.press(self.uploads[-1])
        self.assertEqual(
            self.answers[-1], self.groups[self.chat].tr("sdxl_agreement_retry")
        )
        self.renderer.submit.assert_not_called()
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "broken")

    def image_buttons(self, workflow):
        path = self.root / "sample.png"
        meta = PngImagePlugin.PngInfo()
        meta.add_text("prompt", json.dumps(workflow))
        Image.new("RGB", (8, 8)).save(path, pnginfo=meta)
        lookup = patch.object(Bot, "image_file", return_value=path)
        lookup.start()
        self.addCleanup(lookup.stop)
        return self.forum.add(
            self.chat,
            self.thread,
            photo=[{"file_id": "fixture"}],
            reply_markup={
                "inline_keyboard": [
                    [
                        telegram_api.button(action, f"{action}:sample.png")
                        for action in ("again", "again4", "hires")
                    ]
                ]
            },
        )

    def test_reruns_hires_and_custom_graph(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["20"] = node("CustomImageTransform", image=["11", 0])
        source["12"]["inputs"]["images"] = ["20", 0]
        image = self.image_buttons(source)
        for action in ("again", "again4", "hires"):
            self.press(image, data=f"{action}:sample.png")
        self.assertEqual(len(self.uploads), 1)
        self.renderer.submit.assert_not_called()
        self.assertEqual(list(self.jobs.read()), [])
        self.press(self.uploads[-1])
        self.renderer.submit.assert_not_called()
        self.press(image, data="again4:sample.png")
        self.assertEqual(self.renderer.submit.call_count, 4)
        self.press(image, data="hires:sample.png")
        self.press(image)
        self.assertEqual(self.renderer.submit.call_count, 6)
        self.assertEqual(len(list(self.jobs.read())), 6)
        self.assertIn((self.chat, image["message_id"]), self.forum.messages)

    def test_again4_resolves_once_before_any_sibling_and_keeps_original_update_id(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["12"]["class_type"] = "CustomSave"
        source["20"] = node("LoadImage", image="existing.png")
        source["21"] = node("PreviewImage", images=["20", 0])
        image = self.image_buttons(source)
        group = self.groups[self.chat]

        def resolve(update_id):
            self.jobs.update_id = update_id
            self.press(image, data="again4:sample.png")
            self.assertEqual(list(self.jobs.read()), [])
            [(future, _)] = group.tuning.checkpoint_checks.items()
            work, argument = self.renderer.submit.call_args.args
            future.set_result(work(argument))
            self.jobs.update_id = update_id + 1
            group.tuning.pump()
            self.assertEqual(self.jobs.update_id, update_id + 1)

        with (
            patch.object(models, "request_json") as catalog,
            patch.object(state, "desktop_mode", return_value=False),
        ):
            catalog.side_effect = OSError
            resolve(401)
            self.assertEqual(self.uploads, [])
            self.assertTrue(
                any(
                    message.get("text") == group.tr("sdxl_notice_retry")
                    for message in self.forum.messages.values()
                )
            )
            self.assertEqual(list(self.jobs.read()), [])
            catalog.side_effect = None
            catalog.return_value = {"CustomSave": {"output_node": True}}
            resolve(410)
            self.assertEqual(len(self.uploads), 1)
            self.assertEqual(list(self.jobs.read()), [])
            self.press(self.uploads[0])
            group.tuning.pump()
            self.assertEqual(list(self.jobs.read()), [])
            resolve(420)

        self.assertEqual(catalog.call_count, 3)
        self.assertEqual(self.start.call_count, 3)
        self.assertEqual(
            self.renderer.submit.call_count, 7
        )  # Three probes and four jobs.
        self.assertEqual(
            [saved.data["update_id"] for saved in self.jobs.read()], [420] * 4
        )

    def test_again4_late_catalog_change_denies_remaining_live_siblings(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["12"]["class_type"] = "CustomSave"
        source["20"] = node("LoadImage", image="existing.png")
        source["21"] = node("PreviewImage", images=["20", 0])
        image = self.image_buttons(source)
        group = self.groups[self.chat]
        with (
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                check_comfy_workspace=Mock(),
                use_available_models=Mock(),
                comfy=Mock(side_effect=comfy_jobs.Cancelled),
            ),
            patch.object(models, "request_json") as catalog,
            patch.object(state, "desktop_mode", return_value=False),
        ):
            catalog.return_value = {"CustomSave": {"output_node": False}}
            self.press(image, data="again4:sample.png")
            [(future, _)] = group.tuning.checkpoint_checks.items()
            work, argument = self.renderer.submit.call_args.args
            future.set_result(work(argument))
            group.tuning.pump()
            siblings = self.renderer.submit.call_args_list[1:]
            self.assertEqual(len(siblings), 4)

            catalog.return_value = {"CustomSave": {"output_node": True}}
            job, reply, workflow, progress = siblings[0].args
            job(reply, workflow, progress)
            self.assertEqual(len(self.uploads), 1)
            self.press(self.uploads[0])
            for sibling in siblings[1:]:
                job, reply, workflow, progress = sibling.args
                job(reply, workflow, progress)
            self.assertEqual(catalog.call_count, 2)
            comfy_jobs.comfy.assert_not_called()

    def test_again4_stops_creating_siblings_when_worker_denies_during_handoff(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["12"]["class_type"] = "CustomSave"
        image = self.image_buttons(source)
        group = self.groups[self.chat]
        with (
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                check_comfy_workspace=Mock(),
                use_available_models=Mock(),
                comfy=Mock(side_effect=comfy_jobs.Cancelled),
            ),
            patch.object(models, "request_json") as catalog,
            patch.object(state, "desktop_mode", return_value=False),
        ):
            catalog.return_value = {"CustomSave": {"output_node": False}}
            self.press(image, data="again4:sample.png")
            [(future, _)] = group.tuning.checkpoint_checks.items()
            work, argument = self.renderer.submit.call_args.args
            future.set_result(work(argument))

            def run_first_job(job, reply, workflow, progress):
                done = Future()
                done.set_result(job(reply, workflow, progress))
                return done

            self.renderer.submit.side_effect = run_first_job
            catalog.return_value = {"CustomSave": {"output_node": True}}
            group.tuning.pump()
            self.assertEqual(self.renderer.submit.call_count, 2)
            self.assertEqual(len(self.uploads), 1)
            comfy_jobs.comfy.assert_not_called()

    def test_again4_preflight_completion_does_not_admit_during_shutdown(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["12"]["class_type"] = "CustomSave"
        image = self.image_buttons(source)
        group = self.groups[self.chat]
        self.press(image, data="again4:sample.png")
        [(future, _)] = group.tuning.checkpoint_checks.items()
        future.set_result(False)
        group.delivery = SimpleNamespace(ending=False, stop_requested=lambda: True)
        group.tuning.pump()
        self.renderer.submit.assert_called_once()
        self.assertEqual(list(self.jobs.read()), [])
        self.assertEqual(self.uploads, [])
        self.assertIn((self.chat, image["message_id"]), self.forum.messages)

    def test_unused_checkpoint_and_tagging_do_not_require_agreement(self):
        self.host_checkpoint("similar-sd_xl_base_1.0.safetensors")
        self.prompt()
        source = graph()
        source["20"] = node("CheckpointLoaderSimple", ckpt_name=CHECKPOINT.name)
        source["21"] = node("VAEDecode", samples=["6", 0], vae=["20", 2])
        source["108"] = node(
            "ComfySwitchNode", on_false=["11", 0], on_true=["21", 0], switch=False
        )
        source["12"]["inputs"]["images"] = ["108", 0]
        self.press(self.image_buttons(source))
        self.groups[self.chat].generation_settings["tag_threshold"] = 0.35
        with patch("app.chat.bot.messages.tag_workflow_configured", return_value=True):
            photo = self.forum.add(
                self.chat, self.thread, sender=self.alice, photo=[{"file_id": "wd"}]
            )
            self.dispatch(message=photo)
        self.assertEqual(self.renderer.submit.call_count, 3)
        self.assertEqual(self.uploads, [])
        source["108"]["inputs"]["switch"] = True
        self.press(self.image_buttons(source))
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(self.renderer.submit.call_count, 3)

    def test_actual_engine_fallback_requires_agreement_before_submission(self):
        self.stale_output_destination(4)
        group = self.groups[self.chat]
        group.idle = IdleTimer(5)
        group.generation_settings["ckpt_name"] = "gone.safetensors"
        tasks = []

        def schedule(work):
            future = Future()
            tasks.append((work, future))
            return future

        def prepare():
            work, future = tasks.pop(0)
            future.set_result(work())

        with (
            Delivery() as delivery,
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                check_comfy_workspace=Mock(),
                watch_history=Mock(),
                post_comfy=Mock(),
                comfy=Mock(side_effect=comfy_jobs.Cancelled),
            ),
            patch.object(models, "online_checkpoints", return_value=[CHECKPOINT.name]),
            patch.object(models, "online_upscalers", return_value=["upscale.pth"]),
            patch.object(state, "desktop_mode", return_value=False),
        ):
            self.renderer.submit.side_effect = schedule
            group.delivery = delivery
            original = self.prompt()
            self.assertEqual(self.uploads, [])
            self.start.assert_not_called()
            [(rendered, progress)] = group.running.values()
            self.assertEqual(progress.saved.data["stage"], "queued")
            prepare()
            comfy_jobs.comfy.assert_not_called()
            self.assertTrue(rendered.done())
            self.assertIsNotNone(progress.closed)
            self.assertIn((self.chat, progress.message_id), self.forum.deleted)
            self.assertFalse(progress.submission_started)
            self.assertEqual(list(self.jobs.read()), [])
            self.assertEqual(
                self.uploads[-1]["reply_parameters"]["message_id"],
                original["message_id"],
            )
            self.press(self.uploads[-1])
            self.assertEqual(self.renderer.submit.call_count, 1)
            self.prompt()
            prepare()
            comfy_jobs.comfy.assert_called_once()

    def test_legacy_reverse_destination_does_not_bypass_admission(self):
        initial = self.template.read_bytes()
        for index in (3, 4):
            with self.subTest(index=index):
                self.template.write_bytes(initial)
                self.stale_output_destination(index)
                self.prompt()
        self.assertEqual(len(self.uploads), 2)
        self.assertEqual(list(self.jobs.read()), [])
        self.renderer.submit.assert_not_called()
        self.start.assert_not_called()

    def test_linked_primitive_selects_checkpoint_before_queueing(self):
        workflow = json.loads(self.template.read_bytes())
        loader = find_node(workflow, "CheckpointLoaderSimple")
        slot_index, slot = next(
            (index, slot)
            for index, slot in enumerate(loader["inputs"])
            if slot["name"] == "ckpt_name"
        )
        slot.update(link=900, widget={"name": "ckpt_name"})
        primitive = {
            "id": 901,
            "type": "PrimitiveNode",
            "mode": 0,
            "inputs": [],
            "outputs": [{"name": "COMBO", "type": "COMBO", "links": [900]}],
            "widgets_values": [CHECKPOINT.name],
        }
        workflow["nodes"].append(primitive)
        workflow["links"].append([900, 901, 0, loader["id"], slot_index, "COMBO"])
        set_widget(loader, "ckpt_name", "ordinary.safetensors")
        self.template.write_text(json.dumps(workflow), encoding="utf-8")

        original = self.prompt()
        self.assertEqual(len(self.uploads), 1)
        self.assertEqual(
            self.uploads[0]["reply_parameters"]["message_id"], original["message_id"]
        )
        self.renderer.submit.assert_not_called()
        self.assertEqual(list(self.jobs.read()), [])
        self.assertEqual(
            self.forum.ids(self.chat, self.thread),
            {original["message_id"], self.uploads[0]["message_id"]},
        )

        set_widget(loader, "ckpt_name", CHECKPOINT.name)
        primitive["widgets_values"] = ["ordinary.safetensors"]
        self.template.write_text(json.dumps(workflow), encoding="utf-8")
        self.prompt()
        self.renderer.submit.assert_called_once()
        self.assertEqual(len(list(self.jobs.read())), 1)
        self.assertEqual(len(self.uploads), 1)
        self.start.assert_not_called()

    def test_restored_unsubmitted_job_checks_terms_and_recovery_keeps_receipts(self):
        self.host_checkpoint("old.safetensors")
        self.prompt()
        _, reply, workflow, progress = self.renderer.submit.call_args.args
        set_widget(
            find_node(workflow, "CheckpointLoaderSimple"), "ckpt_name", CHECKPOINT.name
        )
        progress.saved.save(argument=workflow)
        # Reopen the job as an earlier build would have stored it.
        (saved,) = self.jobs.read()
        group = self.group(self.chat)
        group.bot_id = self.bot_id
        group.delivery = object()
        job = group.prepare_render(saved.data["argument"])

        def restored():
            return Progress(
                self.api, reply, "queued", group.tr, owner=self.alice, restored=saved
            )

        pending = restored()
        self.assertIsNone(
            group.prepare_job(reply, job, workflow, pending, restored=True)
        )
        self.start.assert_not_called()
        self.assertEqual(len(self.uploads), 1)
        self.assertFalse(pending.submission_started)
        self.assertIsNone(saved.data["prompt_id"])

        saved.save(stage="running", prompt_id="existing-prompt")
        saved.rendered(
            PreparedReply(images=[PreparedImage(None, None, message_id=2001)], total=1),
            receipt=True,
        )
        with patch.object(self.store, "require") as require:
            result = group.prepare_job(reply, job, workflow, restored(), restored=True)
        require.assert_not_called()
        self.start.assert_not_called()
        self.assertEqual(result.images[0].message_id, 2001)
        self.assertEqual(saved.result().images[0].message_id, 2001)

    def test_native_checkpoint_subgraph_is_checked_without_submitting_preview_graph(
        self,
    ):
        workflow = json.loads(self.template.read_bytes())
        add_native_checkpoint(workflow)
        self.template.write_text(json.dumps(workflow), encoding="utf-8")
        self.prompt()
        self.assertEqual(self.uploads, [])
        self.renderer.submit.assert_called_once()
        self.start.assert_not_called()

        flattened = graph()
        flattened["901:4"] = node("CheckpointLoaderSimple", ckpt_name=CHECKPOINT.name)
        flattened["6"]["inputs"]["model"] = ["901:4", 0]
        actual_submissions = []

        def submit(*args, **kwargs):
            actual_submissions.append(json.loads(args[2].read_bytes()))
            raise comfy_jobs.Cancelled

        with (
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                check_comfy_workspace=Mock(),
                watch_history=Mock(),
                post_comfy=Mock(),
                comfy=Mock(side_effect=submit),
            ),
            patch.object(
                models,
                "online_checkpoints",
                return_value=["ordinary.safetensors", CHECKPOINT.name],
            ),
            patch.object(models, "online_upscalers", return_value=["upscale.pth"]),
            patch.object(models, "preview_workflow", return_value=flattened) as preview,
            patch.object(state, "desktop_mode", return_value=False),
        ):
            job, reply, canvas, progress = self.renderer.submit.call_args.args
            job(reply, canvas, progress)
            self.assertEqual(actual_submissions, [])
            self.assertEqual(len(self.uploads), 1)
            self.press(self.uploads[0])
            self.prompt()
            job, reply, canvas, progress = self.renderer.submit.call_args.args
            job(reply, canvas, progress)
        [submitted] = actual_submissions
        self.assertEqual(submitted, canvas)
        self.assertIn("definitions", submitted)
        self.assertEqual(
            submitted["definitions"]["subgraphs"][0]["nodes"][0]["widgets_values"][0],
            CHECKPOINT.name,
        )
        self.assertEqual(preview.call_count, 2)
        for call in preview.call_args_list:
            self.assertTrue(
                all(
                    node["widgets_values"][0] == ""
                    for node in call.args[0]["nodes"]
                    if node["type"] == "CLIPTextEncode"
                )
            )
        self.assertIn("synthetic fixture", json.dumps(submitted))

    def test_custom_output_is_checked_when_the_engine_identifies_it(self):
        source = graph()
        source["4"]["inputs"]["ckpt_name"] = CHECKPOINT.name
        source["12"]["class_type"] = "CustomSave"
        source["20"] = node("LoadImage", image="existing.png")
        source["21"] = node("PreviewImage", images=["20", 0])
        image = self.image_buttons(source)
        with (
            patch.multiple(
                comfy_jobs,
                start_comfy=Mock(),
                check_comfy_workspace=Mock(),
                watch_history=Mock(),
                post_comfy=Mock(),
                comfy=Mock(side_effect=comfy_jobs.Cancelled),
            ),
            patch.object(models, "request_json") as catalog,
            patch.object(state, "desktop_mode", return_value=False),
        ):
            for output in (False, True):
                with self.subTest(output=output):
                    catalog.return_value = {"CustomSave": {"output_node": output}}
                    self.press(image)
                    self.assertEqual(self.uploads, [])
                    job, reply, workflow, progress = self.renderer.submit.call_args.args
                    job(reply, workflow, progress)
                    comfy_jobs.comfy.assert_called_once()
        self.assertEqual(len(self.uploads), 1)
