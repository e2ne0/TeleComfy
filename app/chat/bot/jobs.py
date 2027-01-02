"""Prepare, queue, and deliver image jobs."""

import hashlib
import html
import logging
import time
from concurrent.futures import Future
from contextlib import ExitStack, nullcontext
from copy import deepcopy
from functools import partial
from http.client import HTTPException
from pathlib import Path
from tempfile import TemporaryFile
from threading import Event
from types import SimpleNamespace
from urllib.error import HTTPError

from PIL import Image

from app.chat.covers import KEEP_SECONDS, cover_owner
from app.chat.delivery import LeaveReply, PreparedImage, PreparedReply
from app.chat.jobs_topic import display_text
from app.chat.photos import send_original, send_photo
from app.chat.progress import Progress, SubmissionCheckpointUnavailable
from app.chat.saved_jobs import MAX_AGE, check_image, preserve_receipts, reusable
from app.chat.sdxl_consent import CheckpointConsentRequired, telegram_feedback
from app.comfy import state
from app.comfy.api import ComfyError
from app.comfy.images import add_hires, output_file, place_images
from app.comfy.jobs import (
    Cancelled,
    fetch_render_image,
    history_result,
    matching_render_path,
    observe_history,
    render,
    render_image_name,
)
from app.comfy.models import (
    has_possible_builtin_checkpoint,
    host_upscaler,
    load_workflow,
    native_checkpoint_subgraphs,
    reachable_checkpoint_subgraphs,
    restore_hires_upscalers,
    use_current_upscalers,
    uses_builtin_checkpoint_in_custom_output,
    uses_builtin_checkpoint_in_native_subgraph,
)
from app.comfy.process import SavedJobExpired, start_comfy
from app.comfy.tagger import describe, tag_image, tag_result
from app.messaging.errors import RequestNotSent
from app.messaging.telegram_api import (
    delivery_uncertain,
    download,
    reply_target,
)
from app.messaging.telegram_api import request as telegram_request
from app.messaging.topic_sessions import positive_id
from app.status import status
from app.storage.output_folders import (
    IMAGE_CODE,
    LOCATION_RECORD,
    group_number,
    safe_path,
    topic_number,
    write_location,
)
from app.workflow.canvas import HIRES_SWITCH, graph_nodes, load_graph_with_base
from app.workflow.checkpoint_use import uses_builtin_checkpoint
from app.workflow.content_filter import ContentFilter, normalize_term
from app.workflow.prompts import (
    apply_group_prompts,
    positive_prompts,
    reroll,
    settle_bot_prompts,
    tidy_prompt,
)
from app.workflow.upscale import dynamic_upscaler

RECOVERY_ERRORS = (
    HTTPException,
    OSError,
    ComfyError,
    AttributeError,
    KeyError,
    IndexError,
    TypeError,
    ValueError,
    SyntaxError,
    Image.DecompressionBombError,
)


class ObserveJob(Exception):
    pass


class Jobs:
    # 其他房間：生圖

    def prepare_render(self, workflow, *, forced=None):
        prompt_enabled = self.generation_settings.get("content_filter_enabled", False)
        output_enabled = self.filter_output_enabled()
        if prompt_enabled is False and output_enabled is False:
            return self.render_and_reply
        terms = self.generation_settings.get("content_filter_terms")
        if (
            type(prompt_enabled) is not bool
            or type(output_enabled) is not bool
            or not isinstance(terms, list)
            or not terms
            or not all(
                isinstance(term, str) and term and term == normalize_term(term)
                for term in terms
            )
        ):
            raise ComfyError("filter_unavailable")
        threshold, outputs, prompts = None, frozenset(), []
        try:
            if prompt_enabled:
                if forced is None:
                    forced = [text for text in self.forced_layers()["positive"] if text]
                prompts = settle_bot_prompts(workflow, forced)
            if output_enabled:
                _, outputs = positive_prompts(workflow)
                if not state.TAG_WORKFLOW.is_file():
                    raise ComfyError("filter_unavailable")
                threshold = self.tagging_threshold()
                if type(threshold) not in (int, float) or not 0.05 <= threshold <= 1:
                    raise ComfyError("filter_unavailable")
        except (
            ImportError,
            OSError,
            AttributeError,
            KeyError,
            IndexError,
            RuntimeError,
            StopIteration,
            TypeError,
            ValueError,
        ):
            raise ComfyError("filter_unavailable") from None
        policy = ContentFilter.from_terms(terms, threshold, outputs)
        if any(policy.matches(prompt) for prompt in prompts):
            raise ComfyError("filter_prompt_blocked")
        return (
            partial(self.render_and_reply, content_filter=policy)
            if output_enabled
            else self.render_and_reply
        )

    def queue_render(
        self,
        reply,
        workflow,
        *,
        fresh_prompt=False,
        negative=None,
        verified_positive=(),
        spoiler=False,
        owner=None,
        detail=False,
        display_prompt=None,
        batch_denied=None,
    ):
        """Queue a job. The image is also hidden if the current default says so."""
        template = workflow if "nodes" in workflow else None
        if negative is None:
            negative = tidy_prompt(
                self.get_default_negative(
                    template, thread_id=reply.get("message_thread_id")
                )
            )
        proven = ("positive", "negative") if fresh_prompt else ("negative",)
        apply_group_prompts(
            workflow,
            negative,
            self.forced_layers(),
            record_base=proven,
            verified_positive=verified_positive,
        )
        try:
            job = self.prepare_render(workflow)
        except ComfyError as error:
            self.tuning.send(reply, str(error))
            return False
        spoiler = spoiler or self.spoiler_default(reply.get("message_thread_id"))
        return self.queue_image_reply(
            reply,
            workflow,
            job,
            spoiler=spoiler,
            owner=owner,
            detail=detail,
            display_prompt=display_prompt,
            batch_denied=batch_denied,
        )

    def queue_image_reply(
        self,
        reply,
        workflow,
        job,
        *,
        spoiler=False,
        detail=False,
        owner=None,
        before_queue=None,
        on_queued=None,
        batch_denied=None,
        **submission,
    ):
        if not self.checkpoint_allowed(reply, workflow, owner):
            return False
        preferred, _ = self.upscale_selection(reply.get("message_thread_id"))
        if preferred or dynamic_upscaler(workflow) or host_upscaler():
            job = partial(job, can_upscale=True)
        if detail:
            job = partial(job, detail=True)
        if batch_denied is not None:
            job = partial(job, batch_denied=batch_denied)
        if before_queue is not None and not before_queue():
            return False
        queued = self.queue_job(
            reply, job, workflow, spoiler=spoiler, owner=owner, **submission
        )
        if on_queued is not None:
            on_queued(queued)
        return True

    def needs_checkpoint_preflight(self, workflow):
        return not uses_builtin_checkpoint(
            workflow
        ) and has_possible_builtin_checkpoint(workflow)

    def checkpoint_result(self, workflow, *, resolved):
        if uses_builtin_checkpoint(workflow):
            return True
        if not resolved:
            return False
        custom = uses_builtin_checkpoint_in_custom_output(workflow)
        if custom is True:
            return True
        native = uses_builtin_checkpoint_in_native_subgraph(workflow)
        if native is True:
            return True
        return None if custom is None or native is None else False

    def checkpoint_preflight_stopping(self):
        return self.delivery is not None and (
            self.delivery.ending or self.delivery.stop_requested()
        )

    def has_native_checkpoint_preview(self, workflow):
        if uses_builtin_checkpoint(workflow):
            return False
        definitions = native_checkpoint_subgraphs(workflow)
        return bool(
            definitions and reachable_checkpoint_subgraphs(workflow, definitions)
        )

    def preflight_checkpoint(self, workflow):
        def check():
            if self.checkpoint_preflight_stopping():
                raise Cancelled

        start_comfy(SimpleNamespace(check=check, show=lambda _text: None, tr=self.tr))
        return self.checkpoint_result(workflow, resolved=True)

    def allow_checkpoint_result(self, reply, owner, result):
        if result is None:
            telegram_feedback(
                self,
                "sendMessage",
                {**reply, "text": self.tr("sdxl_notice_retry")},
            )
            return False
        return result is False or self.sdxl_consent.require(self, reply, owner)

    def checkpoint_allowed(self, reply, workflow, owner, *, resolved=False):
        return self.allow_checkpoint_result(
            reply, owner, self.checkpoint_result(workflow, resolved=resolved)
        )

    def queue_job(self, reply, job, argument, *, display_prompt=None, **submission):
        waiting = self.idle.pending_render()
        text = self.tr("waiting", count=waiting) if waiting else self.tr("received")
        progress = Progress(self.api, reply, text, self.tr, **submission)
        if getattr(self, "saved_jobs", None) is not None:
            kind = "image" if isinstance(argument, dict) else "tags"
            options = job.keywords if isinstance(job, partial) else {}
            saved = self.saved_jobs.create(
                reply,
                kind,
                deepcopy(argument),
                {
                    key: options[key]
                    for key in ("detail", "can_upscale")
                    if key in options
                },
                progress,
                (
                    [text for text in self.forced_layers()["positive"] if text]
                    if kind == "image"
                    else []
                ),
                display_prompt=display_prompt,
            )
            progress.keep(saved)
        future = self.submit_job(
            reply, job, argument, progress, display_prompt=display_prompt
        )
        return future, progress

    def submit_job(
        self, reply, job, argument, progress, *, restored=False, display_prompt=None
    ):
        if restored and progress.saved is not None:
            progress.expires_at = progress.saved.data["queued_at"] + MAX_AGE
        retrying = progress.needs_recovery
        if retrying:
            with progress.message_lock:
                progress.needs_recovery = False
                progress.closed = None
        if self.delivery is None:
            future = self.renderer.submit(job, reply, argument, progress)
            self.idle.jobs.append(future)
        else:
            progress.defer_final = self.delivery.defer_final
            progress.edit_timeout = self.delivery.edit_timeout
            future = Future()
            saved = progress.saved
            if saved is not None and self.recovery is not None:
                # Start from the current generation for both new jobs and retries.
                progress.observed_outage = self.delivery.drained_outage
                progress.retry_recovery = partial(
                    self.submit_job, reply, job, argument, progress, restored=True
                )

            prepared = Future()

            def stop_preparing():
                if not future.cancel() and not future.done():
                    future.set_result(None)
                prepared.set_result(None)

            def prepare(*, recovering=False, history=None):
                if not self.delivery.start_render(future, progress):
                    if not future.done():
                        future.set_result(None)
                    return
                observing = False
                try:
                    if progress.jobs_topic is not None:
                        progress.jobs_topic.started(progress)
                    result = self.prepare_job(
                        reply,
                        job,
                        argument,
                        progress,
                        restored=restored,
                        recovering=recovering,
                        history=history,
                    )
                    if result is None:
                        if saved is not None and not progress.needs_recovery:
                            saved.remove()
                        future.set_result(None)
                    else:
                        self.delivery.add(self, reply, progress, result, future)
                except ObserveJob:
                    observing = True
                    if progress.jobs_topic is not None:
                        progress.jobs_topic.observe_original(progress, None)
                    return True
                finally:
                    with self.delivery.changed:
                        self.delivery.finish_render(future)
                        if progress.jobs_topic is not None:
                            progress.jobs_topic.leave(
                                self, progress, observing=observing
                            )

            def schedule_prepare(**options):
                try:
                    task = self.renderer.submit(prepare, **options)
                except RuntimeError:  # The renderer closed during shutdown.
                    stop_preparing()
                    return
                task.add_done_callback(complete)

            def complete(task):
                if task.cancelled():
                    stop_preparing()
                    return
                if error := task.exception():
                    logging.error(
                        "Could not prepare a reply (%s)", type(error).__name__
                    )
                    future.set_exception(error)
                elif task.result():
                    start_observation()
                    return
                prepared.set_result(None)

            def start_observation():
                prompt_id = progress.original_prompt_id
                progress.observing = True
                expires = saved.data["queued_at"] + MAX_AGE
                deadline = time.monotonic() + min(state.TIMEOUT, expires - time.time())
                observed_outage = self.delivery.drained_outage

                def stopping():
                    return self.delivery.ending or self.delivery.stop_requested()

                def cancelled():
                    return progress.cancelled or progress.cancel_wanted

                def wait_for_poll():
                    with self.delivery.changed:
                        self.delivery.changed.wait_for(
                            lambda: stopping()
                            or cancelled()
                            or not (
                                self.delivery.restoring
                                or self.delivery.waiting_for_poll
                            )
                        )

                def observe(*, waiting=False, retry_delay=0):
                    nonlocal deadline, observed_outage
                    wait_for_poll()
                    if stopping() or future.cancelled():
                        progress.observing = False
                        stop_preparing()
                        return
                    history = None
                    try:
                        if not waiting:
                            progress.show(self.tr("job_checking"))
                            wait_for_poll()
                        progress.check()
                        if not stopping() and (waiting or not reusable(saved.result())):
                            now = time.monotonic()
                            age_left = expires - time.time()
                            drained_outage = self.delivery.drained_outage
                            if drained_outage != observed_outage:
                                # Give the original ID one observation window per drain.
                                deadline = now + min(state.TIMEOUT, age_left)
                            deadline = min(deadline, now + age_left)
                            active = None
                            try:
                                if now < deadline:
                                    observed_outage = drained_outage
                                    progress.observed_outage = drained_outage
                                    history, active = observe_history(
                                        prompt_id, deadline
                                    )
                            except (HTTPException, OSError) as error:
                                if isinstance(error, HTTPError):
                                    error.close()
                                    if error.code < 500:
                                        raise
                                retry_delay = min(2, retry_delay * 2 or 1)
                            else:
                                retry_delay = 0
                            if progress.jobs_topic is not None:
                                progress.jobs_topic.observe_original(
                                    progress,
                                    (
                                        active
                                        if progress.original_prompt_id == prompt_id
                                        else None
                                    ),
                                )
                            if active:
                                progress.show(self.tr("job_waiting_engine"))
                            if active or retry_delay:
                                with self.delivery.changed:
                                    self.delivery.changed.wait_for(
                                        lambda: stopping() or cancelled(),
                                        timeout=min(
                                            retry_delay or 1,
                                            max(0, deadline - time.monotonic()),
                                        ),
                                    )
                                progress.check()
                                # Rejoin the pool between checks of the original job.
                                if not stopping() and (
                                    time.monotonic() < deadline
                                    or self.delivery.waiting_for_poll
                                    or self.delivery.drained_outage != observed_outage
                                ):
                                    self.recovery.submit(
                                        observe, waiting=True, retry_delay=retry_delay
                                    )
                                    return
                    except (Cancelled, *RECOVERY_ERRORS):
                        pass  # Without exact evidence, prepare_job retains the record.
                    except RuntimeError:  # Recovery is shutting down.
                        pass
                    progress.observing = False
                    if stopping():
                        stop_preparing()
                    else:
                        if progress.jobs_topic is not None:
                            progress.jobs_topic.finish_observation(progress)
                        schedule_prepare(recovering=True, history=history)

                try:
                    self.recovery.submit(observe)
                except RuntimeError:  # Recovery closed during shutdown.
                    progress.observing = False
                    if progress.jobs_topic is not None and not stopping():
                        progress.jobs_topic.finish_observation(progress)
                    stop_preparing()

            self.idle.track(future, prepared)
            if self.jobs_topics is not None and not (
                restored and saved is not None and saved.confirmed_delivery()
            ):
                data = saved.data if restored and saved is not None else None
                if data is not None:
                    display_prompt = None
                    source = data["reply"]
                    if (
                        data["kind"] == "image"
                        and positive_id(data["owner"])
                        and source["chat_id"] == self.chat_id
                        and source["reply_parameters"].get("chat_id", self.chat_id)
                        == self.chat_id
                    ):
                        display_prompt = display_text(data.get("display_prompt"))
                self.jobs_topics.admit(
                    self,
                    progress,
                    future,
                    waiting=data is None
                    or (
                        data["stage"] == "queued"
                        and not (data["prompt_id"] or data["result"])
                    ),
                    restored=restored,
                    prompt=display_prompt,
                    stopping=lambda: self.delivery.ending
                    or self.delivery.stop_requested(),
                )
            if restored and progress.original_prompt_id and self.recovery is not None:
                start_observation()
            else:
                schedule_prepare()
        if retrying:
            # A restored job can also be indexed by its previous message ID.
            for key, (_, current) in self.running.items():
                if current is progress:
                    self.running[key] = future, progress
        else:
            self.forget_jobs()
            # The job can still run if sending its progress message failed.
            self.running[progress.message_id or progress] = future, progress
        return future

    def retry_recoveries(self):
        for future, progress in dict(self.running.values()).items():
            if (
                progress.retry_recovery is not None
                and future.done()
                and progress.needs_recovery
                and progress.observed_outage != self.delivery.drained_outage
                and not progress.saved.done
                and not (progress.cancelled or progress.cancel_wanted)
                and progress.original_prompt_id
                and time.time() - progress.saved.data["queued_at"] < MAX_AGE
            ):
                progress.retry_recovery()

    def prepare_job(
        self,
        reply,
        job,
        argument,
        progress,
        *,
        restored,
        recovering=False,
        history=None,
    ):
        saved = progress.saved
        if saved is None:
            return job(reply, argument, progress)

        def work():
            progress.check()
            progress.check_age()
            data = saved.data
            if (
                recovering
                or restored
                and (data["stage"] != "queued" or data["prompt_id"] or data["result"])
            ):
                return self.recover_reply(job, progress, history)
            progress.fixed_models = data["fixed_models"]
            try:
                result = job(reply, argument, progress, managed=True)
            except SubmissionCheckpointUnavailable:
                return self.needs_job_recovery(progress)
            except RECOVERY_ERRORS:
                if progress.submission_started:
                    if progress.original_prompt_id and self.recovery is not None:
                        raise ObserveJob from None
                    return self.needs_job_recovery(progress)
                raise
            if isinstance(result, PreparedReply):
                saved.rendered(result)
            return result

        return self.finish(work, reply, progress)

    def needs_job_recovery(self, progress):
        progress.check()
        progress.needs_recovery = True
        progress.show(self.tr("job_needs_recovery"), final=True, retain_controls=True)

    def recover_reply(self, job, progress, history):
        saved = progress.saved
        data = saved.data
        if not progress.original_prompt_id:
            progress.show(self.tr("job_checking"))
        previous = saved.result()
        result = None
        outputs = []
        try:
            if reusable(previous):
                result = previous
                outputs = [
                    (
                        f"{Path(image.path).relative_to(state.OUTPUT).as_posix()} [output]",
                        image.output_ref,
                    )
                    for image in result.images
                    if image.message_id is None and image.uncertain_attempts < 2
                ]
            elif history is not None and data["kind"] == "tags":
                result = self.tag_reply(tag_result(history))
            elif history is not None:
                result, outputs = self.recover_images(data, progress, history, previous)
            if result is not None:
                policy = (
                    job.keywords.get("content_filter")
                    if isinstance(job, partial)
                    else None
                )
                if policy is not None and outputs:
                    saved.begin_attempt(data["stage"])
                    if notice := self.check_output(outputs, policy, progress):
                        result.release()
                        return notice
                progress.check()
                result.next_image = 0
                progress.show(self.tr("job_recovered"))
                saved.rendered(result)
                return result
        except RECOVERY_ERRORS:
            if result is not None:
                result.release()
        except (Cancelled, SavedJobExpired):
            if result is not None:
                result.release()
            raise
        self.needs_job_recovery(progress)

    def recover_images(self, data, progress, history, previous):
        images = history_result(progress.original_prompt_id, history)["images"]
        result = PreparedReply(
            total=len(images), can_upscale=data["options"].get("can_upscale", False)
        )
        if not images:
            return None, []
        result.images = [PreparedImage(None, ref) for _, ref in images]
        refs = {ref for _, ref in images}
        if previous is not None and any(
            old.output_ref is not None
            and old.message_id is None
            and old.uncertain_attempts < 2
            and old.output_ref not in refs
            for old in previous.images
        ):
            return None, []
        preserve_receipts(result, previous)
        outputs = []
        try:
            for index, (image, ref) in enumerate(images):
                receipt = result.images[index]
                if receipt.message_id is not None or receipt.uncertain_attempts == 2:
                    continue
                name = render_image_name(image)
                if (
                    not image["filename"]
                    or any(c in image["filename"] for c in "/\\")
                    or any(
                        part in (".", "..") or ":" in part
                        for part in name.replace("\\", "/").split("/")
                    )
                    or name.startswith(("/", "\\"))
                    or image["type"] == "output"
                    and safe_path(state.OUTPUT, name) is None
                ):
                    raise ValueError("Invalid history image reference")
                code = IMAGE_CODE.search(name)
                prepared = self.prepare_image(image, ref, code, progress)
                result.images[index] = prepared
                prepared.uncertain_attempts = receipt.uncertain_attempts
                if previous is not None and any(
                    old.output_ref == ref
                    and old.digest
                    and old.digest != prepared.digest
                    for old in previous.images
                ):
                    raise ComfyError("image_retrieve_failed")
                check_image(prepared)
                outputs.append((image, ref))
        except BaseException:
            result.release()
            raise
        return result, outputs

    def forget_jobs(self):
        """Forget ended jobs, but keep them long enough for a press on its way."""
        recent = time.monotonic() - KEEP_SECONDS
        for key, (future, progress) in list(self.running.items()):
            if progress.needs_recovery and not progress.cancelled:
                if time.time() - progress.saved.data["queued_at"] < MAX_AGE:
                    continue
                progress.needs_recovery = False
                progress.saved.remove()
                if progress.jobs_topic is not None:
                    progress.jobs_topic.leave(self, progress, terminal=True)
                progress.show(self.tr("saved_job_expired"), final=True)
            if future.done() and (progress.closed or 0) <= recent:
                del self.running[key]
                if progress.cover is not None:
                    self.covers.end_job(progress.cover)

    def controls_job(self, owner, user_id):
        """The submitter and current group administrators control a job."""
        return (owner is not None and owner == user_id) or self.is_admin(user_id)

    def handle_cover(self, query, value):
        """Hide or show a job's images, or one photo that was already sent."""
        message = query["message"]
        user_id = query["from"].get("id")
        covered = value.partition(":")[0] == "on"
        self.forget_jobs()
        _, progress = self.running.get(message["message_id"], (None, None))
        notice = None
        if message.get("photo"):
            if not self.tuning.own_message(message) or not self.controls_job(
                cover_owner(message), user_id
            ):
                notice = "cover_denied"
            else:
                self.covers.set_photo(self, message, covered)
                notice = "cover_photo_on" if covered else "cover_photo_off"
        elif progress is None or progress.cover is None:
            notice = "finished"
        elif not self.controls_job(progress.owner, user_id):
            notice = "cover_denied"
        else:
            self.covers.set_job(self, progress, covered)
            notice = "cover_on" if covered else "cover_off"
        answer = {"callback_query_id": query["id"]}
        if notice:
            answer["text"] = self.tr(notice)
        try:
            telegram_request(self.api, "answerCallbackQuery", answer, timeout=5)
        except OSError:
            pass  # The change is recorded, whether or not the press is answered.

    def handle_cancel(self, query, job_id):
        message = query["message"]
        entry = self.running.get(message["message_id"])
        date = message.get("date")
        if (
            entry is None
            and job_id
            and type(date) is int
            and date > 0
            and self.delivery is not None
            and (self.delivery.restoring or self.delivery.waiting_for_poll)
        ):
            # After another restart, a replacement can leave a queued button
            # pointing to a message ID that is no longer in running.
            now = time.time()
            entry = next(
                (
                    (future, progress)
                    for future, progress in self.running.values()
                    if progress.restored
                    and progress.job_id == job_id
                    and progress.expires_at is not None
                    and now < progress.expires_at
                ),
                None,
            )
        answer = {"callback_query_id": query["id"]}
        if (
            entry is None
            or date == 0
            or message.get("photo")
            or message["chat"]["id"] != self.chat_id
            or topic_number(message.get("message_thread_id")) != entry[1].thread_id
            or (job_id and job_id != entry[1].job_id)
            or not self.cancellable(*entry)
        ):
            answer["text"] = self.tr("finished")
        elif not self.controls_job(entry[1].owner, query["from"].get("id")):
            answer["text"] = self.tr("cancel_denied")
        else:
            self.cancel(*entry)
        try:
            telegram_request(self.api, "answerCallbackQuery", answer, timeout=5)
        except OSError:
            pass

    @staticmethod
    def cancellable(future, progress):
        return not (progress.cancelled or progress.cancel_wanted) and (
            not future.done() or progress.needs_recovery
        )

    def cancel(self, future, progress):
        # Recheck the captured job after the authorization request.
        if not self.cancellable(future, progress):
            return
        with self.delivery.changed if self.delivery is not None else nullcontext():
            if progress.jobs_topic is not None:
                progress.jobs_topic.leave(self, progress, terminal=True)
            pending = future.cancel()
        progress.cancel(self.transfer_file if self.transfers is not None else None)
        if pending or progress.needs_recovery:
            progress.show(self.tr("cancelled"), final=True)
        if self.delivery is not None:
            self.delivery.wake()

    def image_file(self, message, name, *, strict=False):
        """Find the image that a button on this message names."""
        if not name.startswith("@"):
            return output_file(name, strict=strict)
        # A forwarded photo would point to another image with the same number.
        if not self.tuning.own_message(message):
            return None
        return output_file(
            name.removeprefix("@"),
            topic=(
                group_number(self.chat_id),
                topic_number(message.get("message_thread_id")),
            ),
            strict=strict,
        )

    def handle_image(self, action, message, path, user_id=None):
        reply = reply_target(message)
        if path is None:
            telegram_request(
                self.api, "sendMessage", {**reply, "text": self.tr("image_missing")}
            )
        elif action == "original":
            # 傳檔會重試等待，放到背景才不會卡住其他按鈕
            self.transfer_file(self.reply_original, reply, path)
        else:
            graph, verified, tuned = load_graph_with_base(path)
            spoiler = message.get("has_media_spoiler") is True
            model, _ = self.upscale_selection(reply.get("message_thread_id"))
            if action == "hires":
                negatives = (
                    {
                        verified.get(graph[key]["inputs"]["negative"][0])
                        for key in graph_nodes(graph, "KSampler")
                    }
                    if tuned
                    else set()
                )
                try:
                    if not model:
                        template = load_workflow()
                        if str(HIRES_SWITCH) in graph:
                            restore_hires_upscalers(graph, template)
                        else:
                            model = dynamic_upscaler(template)
                            if not model:
                                raise ComfyError("upscale_model_choose")
                    workflow = add_hires(graph, path, model)
                except (
                    ComfyError,
                    LookupError,
                    StopIteration,
                    TypeError,
                    ValueError,
                ) as error:
                    known = isinstance(error, ComfyError)
                    text = self.tr(str(error) if known else "workflow_failed")
                    telegram_request(self.api, "sendMessage", {**reply, "text": text})
                    return
                self.queue_render(
                    reply,
                    workflow,
                    negative=negatives.pop() if len(negatives) == 1 else None,
                    verified_positive=verified,
                    spoiler=spoiler,
                    owner=user_id,
                    detail=True,
                )
            else:
                try:
                    use_current_upscalers(graph, model)
                except ComfyError as error:
                    text = self.tr(str(error))
                    telegram_request(self.api, "sendMessage", {**reply, "text": text})
                    return

                first = reroll(deepcopy(graph))

                def repeat_images():
                    batch_denied = Event() if action == "again4" else None
                    for index in range(4 if batch_denied is not None else 1):
                        if batch_denied is not None and batch_denied.is_set():
                            break
                        if (
                            self.queue_render(
                                reply,
                                first if index == 0 else reroll(deepcopy(graph)),
                                verified_positive=verified,
                                spoiler=spoiler,
                                owner=user_id,
                                batch_denied=batch_denied,
                            )
                            is False
                        ):
                            break

                if action == "again4" and self.needs_checkpoint_preflight(first):

                    def finish_preflight(result):
                        thread = reply.get("message_thread_id")
                        if (
                            not self.is_control_topic(thread)
                            and not self.is_unresolved_topic(thread)
                            and thread not in self.chat_only_topics
                            and thread not in self.topic_sessions.sessions
                            and self.allow_checkpoint_result(reply, user_id, result)
                        ):
                            repeat_images()

                    self.tuning.defer_checkpoint(first, finish_preflight)
                else:
                    repeat_images()

    def reply_original(self, reply, path):
        try:
            send_original(self.api, reply, path)
        except OSError as error:
            logging.error(
                "Could not send the original image (%s)",
                getattr(error, "code", type(error).__name__),
            )

    def render_and_reply(
        self,
        reply,
        workflow,
        progress,
        *,
        can_upscale=False,
        content_filter=None,
        detail=False,
        managed=False,
        batch_denied=None,
    ):
        def admit(workflow, *, resolved=False):
            if batch_denied is not None and batch_denied.is_set():
                raise CheckpointConsentRequired
            if not self.checkpoint_allowed(
                reply, workflow, getattr(progress, "owner", None), resolved=resolved
            ):
                if batch_denied is not None:
                    batch_denied.set()
                raise CheckpointConsentRequired

        def work():
            admit(workflow)
            start_comfy(progress)
            painting.enter_context(status.doing("detail" if detail else "paint"))
            folder = self.output_folder(reply)
            code = place_images(workflow, folder)
            progress.admit_image_workflow = admit
            try:
                images = render(workflow, progress)
            finally:
                progress.admit_image_workflow = None
            if content_filter is not None:
                if notice := self.check_output(images, content_filter, progress):
                    return notice
            result = PreparedReply(can_upscale=can_upscale, total=len(images))
            try:
                for image, output_ref in images:
                    try:
                        result.images.append(
                            self.prepare_image(image, output_ref, code, progress)
                        )
                    except (ComfyError, OSError):
                        result.unavailable += 1
                        logging.warning("Could not retrieve a ComfyUI image")
                progress.check()
            except BaseException:
                result.release()
                raise
            return result

        with ExitStack() as painting:
            return work() if managed else self.finish(work, reply, progress)

    def check_output(self, images, policy, progress):
        for name, output_ref in images:
            if output_ref is None or output_ref[0] not in policy.outputs:
                return self.tr("filter_unavailable")
            if isinstance(name, dict):
                name = f"{render_image_name(name)} [{name['type']}]"
            progress.check()
            progress.show(self.tr("filter_checking"))
            progress.reviewing_output = True
            try:
                tags = tag_image(name, policy.threshold, progress)
            except (Cancelled, SavedJobExpired):
                raise
            except Exception as error:
                logging.warning(
                    "Output content check failed (%s)", type(error).__name__
                )
                return self.tr("filter_unavailable")
            finally:
                progress.reviewing_output = False
            if policy.matches(tags):
                return self.tr("filter_image_blocked")

    def prepare_image(self, image, output_ref, code, progress):
        content = fetch_render_image(image, progress)
        path = matching_render_path(image, content)
        buttons = code is not None
        if path is not None and buttons:
            output = state.OUTPUT
            tagged = IMAGE_CODE.search(path.name)
            try:
                buttons = (
                    path.is_relative_to(output)
                    and write_location(
                        output,
                        state.DATA / LOCATION_RECORD,
                        tagged[1] if tagged else "",
                    )
                    and state.OUTPUT == output
                )
            except (OSError, ValueError) as error:
                buttons = False
                logging.warning(
                    "Could not confirm the image location (%s)", type(error).__name__
                )
        if image["type"] == "temp":
            return PreparedImage(
                None,
                output_ref,
                digest=hashlib.sha256(content).hexdigest(),
                content=content,
            )
        notice = None
        if path is None or not buttons:
            notice = (
                "image_buttons_unavailable" if buttons else "image_location_unknown"
            )
        if path is not None:
            return PreparedImage(
                str(path),
                output_ref,
                digest=hashlib.sha256(content).hexdigest(),
                buttons=buttons,
                notice=notice,
            )
        file = TemporaryFile()  # The system removes it, however the Bot ends.
        try:
            file.write(content)
        except OSError:
            file.close()
            raise
        return PreparedImage(
            None,
            output_ref,
            digest=hashlib.sha256(content).hexdigest(),
            file=file,
            notice=notice,
        )

    def deliver(
        self,
        reply,
        progress,
        result,
        *,
        connect_limit=None,
        resend=lambda: True,
        proceed=lambda: True,
    ):
        def checkpoint(*, receipt=False):
            if progress.saved is not None:
                progress.saved.rendered(result, receipt=receipt)

        def next_send():
            progress.check()
            if not proceed():
                raise LeaveReply
            progress.check_age()

        if result.text is not None:
            next_send()
            if result.message_id is not None:
                return
            if result.uncertain_attempts == 2:
                return self.tr("tag_delivery_uncertain")
            progress.begin_send()
            try:
                result.message_id = telegram_request(
                    self.api,
                    "sendMessage",
                    {**reply, "parse_mode": "HTML", "text": result.text},
                    **(
                        {}
                        if connect_limit is None
                        else {"connect_limit": connect_limit}
                    ),
                )["result"]["message_id"]
                checkpoint(receipt=True)
                if self.delivery is not None:
                    self.delivery.connected()
            except (HTTPException, OSError) as error:
                if connect_limit is None or not delivery_uncertain(error):
                    raise
                result.uncertain_attempts = (
                    result.uncertain_attempts + 1 if progress.saved or resend() else 2
                )
                checkpoint()
                if result.uncertain_attempts == 2:
                    status.failed("job_failed")
                raise RequestNotSent("Telegram reply interrupted") from error
            return
        while result.next_image < len(result.images):
            next_send()
            image = result.images[result.next_image]
            if image.message_id is not None or image.uncertain_attempts == 2:
                result.next_image += 1
                continue
            try:
                content = image.read()
                message, covered = send_photo(
                    self.api,
                    reply,
                    Path(image.path) if image.buttons else None,
                    self.tr,
                    image.output_ref,
                    image_bytes=content,
                    progress=progress,
                    can_upscale=result.can_upscale,
                    cover=progress.cover,
                    owner=progress.owner,
                    connect_limit=connect_limit,
                )
            except ComfyError:
                logging.warning("ComfyUI returned an invalid image")
                if progress.saved is not None and not progress.saved.done:
                    progress.pause_send()
                    self.needs_job_recovery(progress)
                    return
                result.unavailable += 1
            except (HTTPException, OSError, ValueError) as error:
                if connect_limit is not None and (
                    isinstance(error, RequestNotSent)
                    or isinstance(error, HTTPError)
                    and error.code == 429
                ):
                    raise
                if connect_limit is not None and delivery_uncertain(error):
                    image.uncertain_attempts = (
                        image.uncertain_attempts + 1
                        if progress.saved or resend()
                        else 2
                    )
                    if image.uncertain_attempts == 2:
                        image.content = None
                        result.next_image += 1
                        if result.next_image == len(result.images):
                            status.failed("telegram_failed")
                    checkpoint()
                    raise RequestNotSent("Telegram photo interrupted") from error
                logging.error(
                    "Telegram photo delivery failed (%s)",
                    getattr(error, "code", type(error).__name__),
                )
            else:
                image.message_id = message["message_id"]
                if (
                    progress.saved is not None
                    and message.get("photo")
                    and message.get("reply_markup")
                ):
                    image.telegram_photo = {
                        "photo": [{"file_id": message["photo"][-1]["file_id"]}],
                        "reply_markup": message["reply_markup"],
                        "has_media_spoiler": covered,
                    }
                checkpoint(receipt=True)
                if self.delivery is not None:
                    self.delivery.connected()
                status.delivered()
                self.covers.add_photo(self, message, progress.cover, covered)
                if image.notice and not self.image_buttons_notice and proceed():
                    self.send_image_notice(reply, image.notice)
            finally:
                content = None
            image.content = None
            result.next_image += 1
        sent = result.sent_count
        if (
            result.unavailable
            and progress.saved is not None
            and not progress.saved.done
        ):
            progress.pause_send()
            self.needs_job_recovery(progress)
            return
        if any(image.uncertain_attempts == 2 for image in result.images):
            if result.images[-1].uncertain_attempts != 2:
                status.failed("telegram_failed")
            if result.total == 1:
                return self.tr("image_delivery_uncertain")
            return self.tr("telegram_partial_uncertain", sent=sent, total=result.total)
        if not sent:
            key = "image_retrieve_failed" if result.unavailable else "telegram_failed"
            status.failed(key)
            return self.tr(key)
        if sent < result.total:
            status.failed("telegram_failed")
            return self.tr("telegram_partial", sent=sent, total=result.total)

    def send_image_notice(self, reply, notice):
        try:
            telegram_request(
                self.api, "sendMessage", {**reply, "text": self.tr(notice)}, timeout=10
            )
        except (HTTPException, OSError):
            logging.warning("Could not send the missing image buttons notice")
        else:
            self.image_buttons_notice = True

    def describe_and_reply(self, reply, request, progress, *, managed=False):
        def work():
            file_id, threshold = request
            text = describe(download(self.api, file_id), threshold, progress)
            progress.check()
            return self.tag_reply(text)

        return work() if managed else self.finish(work, reply, progress)

    def tag_reply(self, text):
        return PreparedReply(
            text=f"{self.tr('image_prompt')} ({self.tr('copy')})\n<code>{html.escape(text) or self.tr('no_tags')}</code>"
        )

    def finish(self, work, reply, progress, *, delivery=False):
        try:
            notice = work()
            if isinstance(notice, PreparedReply):
                if self.delivery is not None:
                    return notice
                result = notice
                try:
                    notice = self.deliver(reply, progress, result)
                finally:
                    result.release()
            if notice:
                progress.show(notice, final=True)
                return
            if getattr(progress, "needs_recovery", False) is True:
                return
            progress.close()
            logging.info(
                "Replied to Telegram message %s",
                reply["reply_parameters"]["message_id"],
            )
            status.finished()
        except ObserveJob:
            raise
        except CheckpointConsentRequired:
            progress.close()
        except Cancelled:
            progress.show(self.tr("cancelled"), final=True)
        except SavedJobExpired:
            progress.show(self.tr("saved_job_expired"), final=True)
        except ComfyError as error:
            status.failed("job_failed" if error.values else str(error))
            text = self.tr(str(error), **error.values)
            progress.show(f"❌ {text}", final=True)
        except HTTPError as error:
            if delivery and error.code == 429:
                raise
            status.failed("telegram_failed")
            logging.error("Telegram upload failed (HTTP %s)", error.code)
            progress.show(self.tr("telegram_failed"), final=True)
        except Exception as error:  # 執行緒內的例外不記錄就會消失
            if delivery and isinstance(error, (RequestNotSent, LeaveReply)):
                raise
            status.failed("job_failed")
            logging.error("Job failed (%s)", type(error).__name__)
            progress.show(self.tr("job_failed"), final=True)

    @staticmethod
    def image_id(message):
        if message.get("photo"):
            return message["photo"][-1]["file_id"]  # 最後一個是最大的
        document = message.get("document", {})
        return (
            document["file_id"]
            if document.get("mime_type", "").startswith("image/")
            else None
        )
