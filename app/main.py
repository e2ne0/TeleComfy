import json
import logging
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.client import HTTPException
from queue import SimpleQueue
from urllib.error import HTTPError

from app.cli import TEST_VERSION, cli, version, version_text
from app.chat.bot import Bot
from app.chat.bot.rooms import group_rooms_file, has_enabled_groups
from app.chat.channel_runtime import ChannelRuntime
from app.chat.commands import queue_commands, run_command_updates
from app.chat.covers import CoverUpdates
from app.chat.general_access import GeneralAccess
from app.chat.group_access import FILE as GROUP_ACCESS_FILE
from app.chat.group_access import GroupAccess
from app.chat.delivery import Delivery
from app.chat.group_join import GroupJoin, join_link
from app.chat.jobs_topic import UNKNOWN_BINDING, JobsTopics
from app.chat.jobs_channel import JobsChannel
from app.chat.private_prompts import PrivatePromptSettings
from app.chat.saved_jobs import SavedJob, SavedJobs, restore_job
from app.chat.sdxl_consent import SdxlConsent
from app.chat.shared_prompts import SharedPrompts
from app.chat.updates import handle_update
from app.comfy import state
from app.comfy.api import ComfyError, tagger_loaded
from app.comfy.comfy_launch import DEFAULT_PORT, configured_port
from app.comfy.folders import apply_setup_config, comfy_configured, use_comfy_folders
from app.comfy.idle import IdleTimer
from app.comfy.process import (
    abort_comfy_cli,
    active_process_record,
    comfy_queue,
    own_comfy,
    restart_blocker,
    restart_comfy,
    stop_comfy,
    stop_owned_comfy,
)
from app.host import live
from app.host.host_screen import NEEDED
from app.host.live import Live, can_draw, say
from app.host.run_log import run_log
from app.host.status_file import FILE as STATUS_FILE, publish_status
from app.host.status_screen import StatusScreen
from app.messaging import telegram_api
from app.messaging.errors import PollInterrupted
from app.messaging.telegram_api import (
    submit_request,
    telegram_error,
    telegram_transport,
)
from app.messaging.telegram_api import request as telegram_request
from app.network_wait import interrupt as network_interrupt
from app.paths import INSTALLED, action_hint, command
from app.setup.assets import CHECKPOINT, TAGGER_ASSETS, UPSCALER
from app.setup.engine import abort_installers
from app.setup.install_progress import install_stopping
from app.setup.first_start import (
    first_start,
    replace_rejected_token,
    runtime_lock,
    saved_host_language,
    setup_language,
)
from app.setup.owner import OwnerRegistration
from app.setup.startup_checks import next_steps, setup_stage, startup_issues
from app.setup.telegram_setup import TelegramSetup
from app.setup.token_screen import (
    BotIdentity,
    check_token_permissions,
    interactive_terminal,
)
from app.status import status
from app.storage.data_files import DataFolderError, prepare_data
from app.translations import DEFAULT_LANGUAGE, translate


def telegram_rejected_token(error):
    """Check a bounded error response for Telegram's invalid-token format."""
    if error.code not in (401, 404):
        return False
    try:
        with error:
            body = error.read(4097)
        if len(body) > 4096:
            return False
        response = json.loads(body)
    except (AttributeError, OSError, HTTPException, ValueError, RecursionError):
        return False
    return (
        isinstance(response, dict)
        and response.get("ok") is False
        and type(response.get("error_code")) is int
        and response["error_code"] == error.code
    )


def bot_name(token):
    """Return the bot's username and display name, or None for an invalid token.

    Raise OSError if Telegram cannot tell. An error can hold the address with the token,
    so none may leave this function.
    """
    try:
        with telegram_transport():
            api = f"https://api.telegram.org/bot{token}"
            result = telegram_request(api, "getMe", {}, timeout=15)["result"]
            username = result["username"]
            if not isinstance(username, str) or not username:
                raise ValueError
            name = result.get("first_name")
            return BotIdentity(
                username, name if isinstance(name, str) and name else username
            )
    except HTTPError as error:
        if telegram_rejected_token(error):
            return None
    except (OSError, HTTPException, KeyError, TypeError, ValueError):
        pass
    raise OSError("Telegram gave no answer") from None


DOWNLOAD_NAMES = {
    CHECKPOINT.name: "SDXL 1.0",
    UPSCALER.name: "Real-ESRGAN x4plus",
    **{asset.name: "WD Tagger" for asset in TAGGER_ASSETS},
}


def comfy_running():
    return state.COMFY_RUNNING or (False if comfy_configured() else None)


def bot_busy():
    return translate(
        saved_host_language(state.DATA / "owner.local.json"),
        "host_bot_busy",
        command=command("watch"),
    )


def main():
    try:
        state.COMFY_PORT = configured_port(os.environ.get("COMFYUI_PORT"))
    except ValueError as error:
        raise SystemExit(str(error)) from None
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    try:
        with runtime_lock(state.DATA) as locked:
            if locked is False:
                raise SystemExit(bot_busy())
            if locked is None:
                say("File locking is unsupported in data/. Starting the Bot anyway.\n")
            prepare_data(state.DATA)
            screen = StatusScreen(
                data=state.DATA,
                counts=lambda _: (comfy_running(), 0),
                download_names=DOWNLOAD_NAMES,
            )
            with (
                run_log(state.DATA / "bot.log"),
                publish_status(state.DATA / STATUS_FILE, screen),
            ):
                if TEST_VERSION is not None or INSTALLED:
                    language = saved_host_language(state.DATA / "owner.local.json")
                    say(version_text(TEST_VERSION or version(), language) + "\n")
                run_bot(screen)
    except DataFolderError as error:
        raise SystemExit(str(error)) from None


def select_host_comfy(
    language,
    keys,
    original,
    *,
    actor=None,
    setup=False,
    revisit=False,
    has_token=False,
):
    from app.setup.comfy_screen import ChoiceError, choose_comfy

    port = state.COMFY_PORT
    if setup:
        try:
            port = configured_port(os.environ.get("COMFYUI_PORT"))
        except ValueError:
            port = DEFAULT_PORT

    def stop():
        if active_process_record() is None:
            return
        try:
            stop_comfy(require_idle=True)
        except ComfyError as error:
            raise ChoiceError(
                "stop_busy"
                if str(error) == "stop_busy"
                else "host_comfy_stop_uncertain"
            ) from None

    state.COMFY_PORT = port
    selection = choose_comfy(
        state.DIRECTORY,
        state.COMFY_DIR,
        port,
        language,
        keys,
        original,
        setup=setup,
        external=state.EXTERNAL_COMFY,
        revisit=revisit,
        stop=stop,
        owns_port=lambda: own_comfy(remember=False) is not None,
        actor=actor,
        launch_args=state.COMFY_ARGS,
        has_token=has_token,
        data=state.DATA,
    )
    if selection is not False and selection[1]:
        apply_setup_config(selection[1], None)
    return selection


def close_terminal_comfy(*, force=False):
    """Give terminal shutdown a fixed time to verify and stop its ComfyUI."""

    def close():
        launching = abort_comfy_cli() if force else False
        if (saved := own_comfy(remember=False)) is not None:
            # Somebody can use its web page.
            if not force and (busy := comfy_queue()) is not False:
                logging.warning(
                    "ComfyUI stays open, because it still has other jobs"
                    if busy
                    else "ComfyUI stays open, because it does not tell about its jobs"
                )
                return
            try:
                if stop_owned_comfy(saved, timeout=1.5, log_failure=logging.warning):
                    return
            except ComfyError:
                return  # The stop failure has already been logged.
        elif not launching and active_process_record() is None:
            return
        logging.warning("Could not verify the Bot's ComfyUI process for shutdown")

    worker = threading.Thread(target=close, daemon=True)
    worker.start()
    worker.join(3)
    if worker.is_alive():
        warning = threading.Thread(
            target=logging.warning,
            args=("Timed out checking or stopping the Bot's ComfyUI",),
            daemon=True,
        )
        warning.start()
        warning.join(0.1)


class StopPolling(KeyboardInterrupt):
    pass


class RejectedToken(Exception):
    """Telegram rejected the token before the Bot connected."""


class PollStop:
    started = waiting = requested = False

    def __init__(self):
        self.thread = threading.get_ident()

    def is_set(self):
        return self.requested

    def set(self):
        # Signal handlers cannot acquire an Event's condition lock.
        self.requested = True

    def signal(self, _number=None, frame=None):
        self.set()
        status.stopping()
        if self.waiting and frame is not None:
            raise StopPolling

    def interruptible(self, call, *args, **kwargs):
        if threading.get_ident() != self.thread:
            return call(*args, **kwargs)
        try:
            self.waiting = True
            if self.requested:
                raise StopPolling
            return call(*args, **kwargs)
        finally:
            self.waiting = False


def run_bot(screen=None):
    interrupted = False
    polling = True
    forcing = False
    stopping = PollStop()
    delivery = None
    forced_exits = SimpleQueue()

    def remember_delivery(active):
        nonlocal delivery
        delivery = active

    def finish_polling():
        nonlocal polling
        polling = False

    def force_exit():
        number = forced_exits.get()
        if number is None:
            return
        if delivery is not None:
            delivery.stop_requested = lambda: True
        progress = delivery.render_progress if delivery is not None else None
        saved = progress.saved if progress is not None else None

        # Executor and transport joins can block on network requests or queued
        # work. Give the terminal and our processes time to close, then exit.
        deadline = time.monotonic() + 3.2
        rollback = None
        if saved is not None:
            rollback = threading.Thread(target=saved.undo_interruption, daemon=True)
            rollback.start()
        threading.Thread(target=log_retained_jobs, daemon=True).start()
        screen = None
        if isinstance(terminal := sys.stdout, Live):
            if not live.WINDOWS:
                terminal.stop_keys()
            screen = threading.Thread(target=terminal.close, daemon=True)
            screen.start()
        try:
            abort_installers()
            close_terminal_comfy(force=True)
            if rollback is not None:
                # Give the atomic write a chance within the existing exit deadline.
                rollback.join(max(0, min(0.03, deadline - time.monotonic())))
            if screen is not None:
                reserve = 0.15 if live.WINDOWS else 0
                screen.join(max(0, deadline - time.monotonic() - reserve))
        finally:
            try:
                if live.WINDOWS and screen is not None:
                    # os._exit skips atexit. Make a bounded attempt even if the
                    # terminal or ComfyUI cleanup used up its time.
                    restore = threading.Thread(
                        target=terminal.restore_console, daemon=True
                    )
                    restore.start()
                    restore.join(0.15)
            finally:
                os._exit(128 + number)

    def terminal_signal(number, frame):
        nonlocal forcing, interrupted
        if forcing:
            return
        if number != signal.SIGINT or interrupted or stopping.is_set():
            forcing = SavedJob.leaving = True
            stopping.set()
            stopping.waiting = False
            # SimpleQueue.put is reentrant; cleanup runs outside the handler.
            forced_exits.put(number)
            return
        interrupted = True
        stopping.signal(number, frame)
        if polling and not stopping.started:
            raise KeyboardInterrupt

    force_worker = threading.Thread(target=force_exit, name="forced-exit", daemon=True)
    force_worker.start()
    with ExitStack() as handlers:
        handlers.callback(forced_exits.put, None)
        signals = [signal.SIGINT]
        if (
            not live.WINDOWS
            and hasattr(signal, "SIGHUP")
            and signal.getsignal(signal.SIGHUP) != signal.SIG_IGN
        ):
            signals.append(signal.SIGHUP)
        for number in signals:
            previous = signal.signal(number, terminal_signal)
            handlers.callback(signal.signal, number, previous)
        try:
            run_bot_session(
                finish_polling, screen, stopping=stopping, on_delivery=remember_delivery
            )
        finally:
            if interrupted and not forcing:
                close_terminal_comfy()
            if forcing:
                force_worker.join()  # The worker exits the process with the signal's code.
        if interrupted:
            raise KeyboardInterrupt


def run_bot_session(finish_polling, screen=None, *, stopping=None, on_delivery=None):
    interactive = interactive_terminal()
    configured_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    external_token = state.EXTERNAL_TOKEN and bool(configured_token.strip())
    access = None

    def token_saved(token):
        nonlocal access
        os.environ["TELEGRAM_BOT_TOKEN"] = token
        access = group_access(f"https://api.telegram.org/bot{token}")
        if access.choice is None and not has_enabled_groups(state.ROOMS_FILE):
            try:
                with telegram_transport():
                    access.first_setup(True)
            except (OSError, HTTPException):
                pass  # Polling checks first setup again after connecting.

    token, actor, language, languages = first_start(
        state.DIRECTORY,
        state.DATA / "owner.local.json",
        configured_token if configured_token.strip() else "",
        bot_name,
        interactive=interactive,
        select_comfy=select_host_comfy,
        token_saved=token_saved,
    )
    host_language = language or DEFAULT_LANGUAGE
    if token != configured_token:
        os.environ["TELEGRAM_BOT_TOKEN"] = token
    if screen is not None:
        screen.identity = lambda: (None, host_language)
    check_token_permissions(state.DIRECTORY, host_language, interactive)
    if interactive:
        say(
            translate(host_language, "host_setup_hint", command=command("setup")) + "\n"
        )
    if comfy_configured():
        use_comfy_folders()
    stage = setup_stage()
    if steps := next_steps(host_language):
        say("\n".join(steps) + "\n")
    try:
        issues = startup_issues(stage)
    except Exception as error:
        issues = [
            f"Startup checks could not finish ({type(error).__name__}). "
            "Review the workflow and host configuration."
        ]
    if issues:
        logging.warning(
            "ComfyUI startup checks (Telegram onboarding remains available):\n%s",
            "\n".join(issues),
        )
    try:
        idle = IdleTimer(float(os.environ.get("COMFY_IDLE_MINUTES", "15")))
    except ValueError:
        raise SystemExit("Set a numeric COMFY_IDLE_MINUTES in .env.") from None
    while True:
        api = f"https://api.telegram.org/bot{token}"
        try:
            with telegram_transport():
                with ExitStack() as workers:
                    replacing_token = False
                    try:
                        poll_bot(
                            api,
                            idle,
                            workers,
                            actor=actor,
                            language=language,
                            languages=languages,
                            access=access,
                            screen=screen,
                            stopping=stopping,
                            on_delivery=on_delivery,
                        )
                    except RejectedToken:
                        replacing_token = (
                            interactive
                            and not external_token
                            and (stopping is None or not stopping.is_set())
                        )
                        raise
                    except KeyboardInterrupt:
                        status.stopping()
                        raise
                    finally:
                        if not replacing_token:
                            finish_polling()
                logging.info("Bot stopped")
        except RejectedToken:
            if on_delivery is not None:
                on_delivery(None)
            if stopping is not None:
                if stopping.is_set():
                    break
                stopping.started = False
            if external_token or not interactive:
                key = (
                    "host_token_replace_external"
                    if external_token
                    else "host_token_replace_terminal"
                )
                logging.error("%s", translate(host_language, key))
                raise SystemExit(1) from None
            access = None
            token = replace_rejected_token(
                state.DIRECTORY,
                state.DATA / "owner.local.json",
                token,
                bot_name,
                actor,
                host_language,
                token_saved,
            )
        else:
            break


def group_access(api):
    return GroupAccess(
        api,
        telegram_request,
        state.DATA / GROUP_ACCESS_FILE,
        submit=submit_request if telegram_request is telegram_api.request else None,
    )


def log_retained_jobs():
    logging.info(
        "%s jobs were left for the next start", SavedJobs(state.DATA / "jobs").count()
    )


def poll_bot(api, idle, workers, *, stopping=None, **options):
    stopping = stopping if stopping is not None else PollStop()
    stopping.started = True
    previous_term = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, stopping.signal)
    workers.callback(signal.signal, signal.SIGTERM, previous_term)
    return _poll_bot(api, idle, workers, stopping=stopping, **options)


def _poll_bot(
    api,
    idle,
    workers,
    *,
    actor=None,
    language=None,
    languages=None,
    access=None,
    screen=None,
    stopping=None,
    on_delivery=None,
):
    registration = None
    access = access if access is not None else group_access(api)
    token_rejected = False
    workers.callback(lambda: None if token_rejected else access.finish(last=True))

    def close_screen():
        if registration is not None:
            registration.screen.close()

    workers.callback(close_screen)
    offset = 0

    def acknowledge_updates():
        if offset and graceful and not delivery.abandoned:
            try:
                telegram_request(
                    api, "getUpdates", {"offset": offset, "timeout": 0, "limit": 1}
                )
            except (HTTPException, OSError, ValueError) as error:
                logging.warning(
                    "Could not acknowledge Telegram updates (%s)", type(error).__name__
                )
            else:
                saved_jobs.acknowledge(offset)
                group_join.membership.acknowledge(offset)

    graceful = False
    workers.callback(acknowledge_updates)
    saved_jobs = SavedJobs(state.DATA / "jobs")
    channels = None

    def current_channel():
        if channels is not None and (binding := channels.access.binding) is not None:
            return binding.destination

    channel_display = JobsChannel(
        api,
        state.DATA,
        telegram_request,
        verify_destination=lambda destination: channels is not None
        and channels.verify_display(destination),
        verify_retirement=lambda destination: channels is not None
        and channels.access.verify_retirement(destination),
        current_binding=current_channel,
    )
    jobs_topics = JobsTopics(
        api,
        state.DATA,
        telegram_request,
        channel=channel_display,
        current_binding=lambda: (
            channels.access.binding_state if channels is not None else UNKNOWN_BINDING
        ),
        binding_lock=lambda: channels.access.binding_change,
    )
    workers.callback(jobs_topics.close)

    workers.callback(log_retained_jobs)
    # Leaves after the jobs that can still send photos.
    covers = workers.enter_context(CoverUpdates(telegram_request))
    delivery = workers.enter_context(Delivery(polling=True))
    if on_delivery is not None:
        on_delivery(delivery)
    transfers = workers.enter_context(
        ThreadPoolExecutor(4, thread_name_prefix="telegram-file")
    )
    renderer = workers.enter_context(ThreadPoolExecutor(1))
    recovery = workers.enter_context(
        ThreadPoolExecutor(4, thread_name_prefix="job-recovery")
    )
    channel_executor = workers.enter_context(
        ThreadPoolExecutor(2, thread_name_prefix="channel-access")
    )
    command_updates = SimpleQueue()
    shared_prompts = SharedPrompts(state.DATA / "forced-prompts.local.json")
    sdxl_consent = SdxlConsent(state.DATA / "sdxl-consent.local.json")

    def is_owner(user_id):
        return registration is not None and registration.is_owner(user_id)

    def create_group(chat_id):
        group = Bot(
            api,
            chat_id,
            idle,
            renderer,
            command_updates,
            transfers=transfers,
            delivery=delivery,
            shared_prompts=shared_prompts,
            sdxl_consent=sdxl_consent,
            covers=covers,
            is_owner=is_owner,
        )
        group.update_member_tag = access.tag
        group.saved_jobs = saved_jobs
        group.recovery = recovery
        group.jobs_topics = jobs_topics
        return group

    enabled_before = has_enabled_groups(state.ROOMS_FILE)
    # The language menu can be retried after the group is recorded as enabled.
    first_activation = None
    second_activation = None
    if state.ROOMS_FILE.exists():
        chat_id = json.loads(state.ROOMS_FILE.read_text(encoding="utf-8")).get(
            "chat_id"
        )
        if (
            isinstance(chat_id, int)
            and chat_id < 0
            and not group_rooms_file(chat_id).exists()
        ):
            state.ROOMS_FILE.rename(group_rooms_file(chat_id))
    groups = {}
    for path in state.ROOMS_FILE.parent.glob("rooms.-*.json"):
        chat_id = int(path.stem.removeprefix("rooms."))
        group = groups[chat_id] = create_group(chat_id)
        if group.initialized and comfy_configured():
            group.initialize_generation_settings()
    jobs_topics.start(groups.values())

    def activate(group, message, *, retry=False, progress_id=None):
        nonlocal enabled_before, first_activation, second_activation
        group = groups.get(group.chat_id, group)
        initialized = group.initialized
        first = (
            not initialized
            and not enabled_before
            and not any(other.initialized for other in groups.values())
            and not has_enabled_groups(state.ROOMS_FILE)
        )
        try:
            if retry:
                group.send_start_panel(message)
            else:
                group.handle_message(message, "/start", start_progress_id=progress_id)
        finally:
            if group.initialized and not initialized:
                enabled_before = True
                if first:
                    first_activation = group.chat_id
                group.refresh_commands()
                access.activated(group)
            if group.rooms or group.settings_control.get("creating"):
                groups[group.chat_id] = group
            if group.initialized and not initialized and channels is not None:
                if sum(other.initialized for other in groups.values()) == 2:
                    second_activation = group.chat_id
                channels.refresh()
        return group.initialized

    def activation_finished(group, succeeded):
        nonlocal first_activation, second_activation
        if first_activation == group.chat_id:
            first_activation = None
            if succeeded:
                general_access.ask(group)
        if succeeded and second_activation == group.chat_id and channels is not None:
            second_activation = None
            channels.offer()

    def restart(work):
        """Restart ComfyUI after the jobs that wait now, but not during shutdown."""

        def engine(allowed, commit):
            if stopping.is_set():
                return "unknown"
            return restart_comfy(allowed, lambda: not stopping.is_set() and commit())

        future = renderer.submit(work, engine)
        idle.jobs.append(future)
        return future

    def screen_counts(state_name):
        jobs = tuple(idle.jobs)
        if (setup_job := host_setup.job) is not None:
            jobs += (setup_job[2],)
        if state_name == "stop" and delivery.draining_current:
            current = int(delivery.keep is not None and not delivery.keep.done())
            return comfy_running(), current + sum(
                job.running() for job in jobs if job not in idle.rendering
            )
        # Before the setup is complete, nothing looks whether ComfyUI runs.
        return comfy_running(), sum(
            not job.done()
            and (
                state_name == "stop"
                or not job.running()
                or idle.rendered(job)
                and job is not delivery.sending
            )
            for job in jobs
        )

    screen = screen or StatusScreen(data=state.DATA, download_names=DOWNLOAD_NAMES)

    def running_screen(username, host_language):
        return (
            screen,
            translate(host_language, "host_status_running", name=f"@{username}") + "\n",
        )

    registration = OwnerRegistration(
        api,
        telegram_request,
        state.DATA / "owner.local.json",
        next_steps=next_steps,
        actor=actor,
        language=language,
        languages=languages,
    )
    general_access = GeneralAccess(api, telegram_request, access, registration, groups)
    if can_draw(sys.stdout, NEEDED) and (
        registration.available or interactive_terminal()
    ):
        registration.running_screen = running_screen
    host_setup = TelegramSetup(
        api,
        telegram_request,
        activate,
        apply_setup_config,
        state.DIRECTORY,
        idle,
        registration.is_owner,
        has_owner=lambda: registration.owner is not None,
        tagger_waits=lambda: tagger_loaded() is False,
        restart=restart,
        restart_blocker=restart_blocker,
        files=state.DATA,
        initial_language=registration.languages.for_group,
        activation_finished=activation_finished,
        submit=submit_request if telegram_request is telegram_api.request else None,
    )
    screen.counts = screen_counts

    def retained():
        progress = delivery.keep_progress
        active = int(
            progress is not None
            and progress.saved is not None
            and not delivery.keep.done()
            and progress.saved.path.is_file()
        )
        return max(0, saved_jobs.count() - active)

    screen.retained = retained
    screen.stop_reason = lambda: (
        "host_status_stop_telegram"
        if delivery.ending and delivery.retry_at is not None
        else None
    )
    screen.identity = lambda: (
        registration.username,
        registration.languages.preferred
        or registration.host_language
        or (registration.registration_reply or (DEFAULT_LANGUAGE,))[0],
    )
    workers.callback(install_stopping.clear)
    workers.enter_context(host_setup.executor)
    private_prompts = PrivatePromptSettings(
        api, groups, shared_prompts, registration.is_owner, registration=registration
    )

    def on_registered(user_id, language, chosen):
        access.registered()
        private_prompts.registered(user_id, language, chosen)

    online = retrying = False
    telegram_offline = False
    recovering = ()
    jobs_topics_restored = False
    recovered_updates = set()
    membership = {}
    command_worker = None
    delivery.stop_requested = stopping.is_set
    interruptible = stopping.interruptible

    def interrupt_waits(call, *args, **kwargs):
        """Let a stop end the network waits of this call.

        Handling an update is not such a call. Half of what somebody asked for
        could be missing after the next start.
        """
        context = network_interrupt.set(interruptible)
        try:
            return call(*args, **kwargs)
        finally:
            network_interrupt.reset(context)

    def poll_request(*args, **kwargs):
        if telegram_request is telegram_api.request:
            return interrupt_waits(telegram_request, *args, **kwargs)
        return interruptible(telegram_request, *args, **kwargs)

    def stop_commands():
        nonlocal graceful
        # A stop can also interrupt an update. Those before it are done.
        graceful = graceful or stopping.is_set()
        if not token_rejected:
            stopping.set()
        if registration.screen.live is not None:
            registration.screen.live.stop_keys()
        if host_setup.job is not None and host_setup.job[1]:
            abort_installers()
        delivery.end_polling(keep_current=True, offline=telegram_offline)
        channel_executor.shutdown(wait=False, cancel_futures=True)
        recovery.shutdown(wait=False)
        renderer.shutdown(wait=False, cancel_futures=True)
        logging.info("Shutting down with %s jobs remaining", screen_counts("stop")[1])
        command_updates.put(None)
        if not token_rejected:
            access.finish()  # The remaining images can take long.
        while idle.pending_render():  # Windows cannot interrupt joining a thread.
            time.sleep(0.2)
        if command_worker is not None:
            command_worker.join()

    workers.callback(stop_commands)
    while True:
        if stopping.is_set():
            break
        saved_jobs.expire_completed()
        try:
            if online:
                access.tick()
                channels.tick()
                private_prompts.access_animation.tick()
                general_access.tick()
                for group in groups.values():
                    group.forget_jobs()
                    group.retry_discards()
                    group.topic_sessions.tick()
                    group.tuning.prune()
            if online:
                host_setup.tick()
            configured = comfy_configured()
            if configured:
                idle.check()
            if online and (configured or current_channel() is not None):
                for group in groups.values():
                    if configured:
                        group.tuning.pump()
                    try:
                        if configured:
                            group.tick_filter_probe()
                        group.refresh_status(configured=configured)
                    except (OSError, HTTPException, ValueError) as error:
                        logging.warning(
                            "Could not refresh group status (%s)",
                            type(error).__name__,
                            extra={"notice": False},
                        )
        except (OSError, HTTPException, RuntimeError, ValueError) as error:
            logging.error(
                "Could not check ComfyUI or update status (%s)", type(error).__name__
            )
        try:
            if not online:
                try:
                    profile = poll_request(api, "getMe", {})["result"]
                except HTTPError as error:
                    if error.code in (401, 404):
                        if telegram_rejected_token(error):
                            token_rejected = True
                            raise RejectedToken from None
                        raise OSError("Telegram gave no answer") from None
                    raise
                telegram_offline = False
                status.offline(False)
                if poll_request(api, "getWebhookInfo", {})["result"]["url"]:
                    raise SystemExit("Remove the Telegram webhook to use long polling.")
                access.connected(
                    profile,
                    eligible=registration.available
                    and access.choice is None
                    and not any(group.initialized for group in groups.values())
                    and not (
                        state.ROOMS_FILE.exists()
                        and has_enabled_groups(state.ROOMS_FILE)
                    ),
                )
                group_join = GroupJoin(
                    api,
                    telegram_request,
                    profile["username"],
                    profile["id"],
                    groups,
                    create_group,
                    host_setup,
                    menu=private_prompts.menu,
                    languages=registration.languages,
                    access=access,
                    membership_file=state.DATA
                    / f"group-join.{profile['id']}.local.json",
                )
                private_prompts.group_join = group_join
                channels = ChannelRuntime(
                    api,
                    state.DATA,
                    telegram_request,
                    profile,
                    groups,
                    registration,
                    private_prompts.menu,
                    jobs_topics,
                    channel_display,
                    channel_executor,
                )
                private_prompts.channel_selector = channels.selector
                queue_commands(command_updates)
                command_updates.put(("deleteMyCommands", {}))
                restored = host_setup.restore_interrupted(
                    lambda chat_id: groups.get(chat_id) or create_group(chat_id)
                )
                for group in groups.values():
                    group.refresh_commands()
                    if group.chat_id not in restored:
                        host_setup.restore_completed_progress(group)
                command_worker = threading.Thread(
                    target=run_command_updates,
                    args=(api, command_updates, stopping),
                    daemon=True,
                )
                command_worker.start()
                logging.info("Connected to Telegram as @%s", profile["username"])
                online = True
                recovering = list(saved_jobs.read())
                recovered_updates = {
                    saved.data["update_id"]
                    for saved in recovering
                    if saved.data["update_id"] is not None
                }
                if recovering:
                    with delivery.changed:
                        delivery.restoring = True
                if not groups and access.can_show_link():
                    say(f'Add Bot to a group\n{join_link(profile["username"])}\n')
                registration.open(profile["username"])
            while recovering:
                saved = recovering[0]
                if saved.data["update_id"] is not None and saved.confirmed_delivery():
                    saved.complete()
                    recovering.pop(0)
                    continue
                group = groups.get(saved.data["reply"]["chat_id"])
                if group is not None:
                    group.bot_id = profile["id"]
                restore_job(
                    saved,
                    group,
                    lambda method, fields: poll_request(api, method, fields, timeout=5)[
                        "result"
                    ],
                    profile["id"],
                    membership,
                    lambda key: translate(
                        registration.host_language or DEFAULT_LANGUAGE, key
                    ),
                )
                recovering.pop(0)
            if not jobs_topics_restored:
                # Load the known system thread IDs before routing forum updates.
                jobs_topics.ready.wait()
                jobs_topics.finish_restore()
                jobs_topics_restored = True
            poll_timeout = min(
                (
                    min(
                        group.tuning.poll_timeout(),
                        group.topic_sessions.poll_timeout(),
                        2 if group.filter_probe is not None else 25,
                    )
                    for group in groups.values()
                ),
                default=25,
            )
            outage, poll_started = delivery.poll_start()
            updates = poll_request(
                api,
                "getUpdates",
                {
                    "offset": offset,
                    # After an outage, an answer at once shows that it is over.
                    "timeout": min(
                        0 if retrying or delivery.restoring else 25,
                        host_setup.poll_timeout(),
                        poll_timeout,
                        access.poll_timeout(),
                        general_access.poll_timeout(),
                        private_prompts.access_animation.poll_timeout(),
                        channels.poll_timeout(),
                        2 if outage is not None or delivery.final_edits else 25,
                    ),
                    "allowed_updates": [
                        "message",
                        "callback_query",
                        "my_chat_member",
                        "chat_join_request",
                    ],
                },
                # The old connection may be dead. A new one can take longer.
                timeout=5 if outage is not None and not retrying else 35,
            )["result"]
            saved_jobs.acknowledge(offset)
            group_join.membership.acknowledge(offset)
            if offset:
                recovered_updates = {
                    item for item in recovered_updates if item >= offset
                }
            retrying = False
            if telegram_offline:
                jobs_topics.refresh()
                channels.refresh()
            telegram_offline = False
            status.offline(False)
        except PollInterrupted:
            continue
        except HTTPError as error:
            if error.code in (401, 404, 409):
                raise SystemExit(
                    f"Telegram HTTP {error.code}. Check the bot token and stop other instances."
                ) from None
            retrying = True
            telegram_offline = error.code != 429
            status.offline(telegram_offline)
            with error:
                delay = telegram_error(error)[1] if error.code == 429 else 5
            logging.warning(
                "Telegram returned HTTP %s. Retrying in %s seconds.",
                error.code,
                delay,
                extra={"notice": False},  # The status tells it until it is over.
            )
        except (OSError, HTTPException, ValueError) as error:
            retrying = True
            telegram_offline = True
            status.offline(True)
            logging.warning(
                "Could not reach Telegram (%s). Retrying shortly.",
                type(error).__name__,
                extra={"notice": False},
            )
            delay = 2 if delivery.poll_start()[0] is not None else 5
        except StopPolling:
            return offset  # A cancelled network wait must not trigger another poll.
        if retrying:
            if online and telegram_offline:
                delivery.poll_failed()
            try:
                interruptible(time.sleep, delay)
            except StopPolling:
                break
            continue
        confirm_replay = False
        for update in updates:
            if stopping.is_set():
                break
            update_id = update["update_id"]
            if update_id in recovered_updates:
                # Confirm the original before a later cancellation can remove it.
                offset = update_id + 1
                confirm_replay = True
                break
            saved_jobs.update_id = update_id
            try:
                with private_prompts.access_animation.observe(update):
                    if (
                        not channels.handle_update(update)
                        and not group_join.handle_update(update)
                        and not private_prompts.handle_channel_start(
                            update.get("message")
                        )
                        and not registration.handle_update(
                            update, on_registered=on_registered
                        )
                        and not private_prompts.handle_update(update)
                        and not general_access.handle_update(update)
                        and handle_update(
                            update,
                            groups,
                            create_group,
                            api,
                            profile["username"],
                            profile["id"],
                            host_setup,
                            group_join,
                        )
                    ):
                        idle.extend()
            except HTTPError as error:
                logging.error("Could not reply on Telegram (HTTP %s)", error.code)
            except (
                KeyError,
                IndexError,
                OSError,
                HTTPException,
                RuntimeError,
                StopIteration,
                TypeError,
                ValueError,
            ) as error:
                logging.error(
                    "Could not handle Telegram update (%s)", type(error).__name__
                )
            finally:
                saved_jobs.update_id = None
            offset = update_id + 1
        if confirm_replay:
            # Keep delivery held while Telegram confirms the processed prefix.
            continue
        # Telegram defaults to a maximum of 100 updates per call.
        if len(updates) < 100 and not stopping.is_set():
            # Final progress edits use the polling thread so replies can keep sending.
            edit = delivery.poll_done(outage, poll_started)
            # A recovery Future may finish after the first scan for this outage.
            if delivery.drained_outage and not delivery.waiting_for_poll:
                for group in groups.values():
                    group.retry_recoveries()
            if edit:
                try:
                    interrupt_waits(edit)
                except StopPolling:
                    break

    graceful = True
    return offset


def setup_host():
    if not interactive_terminal():
        raise SystemExit(f"Run {action_hint('setup')} in a foreground terminal.")
    try:
        with runtime_lock(state.DATA) as locked:
            if locked is False:
                say(bot_busy() + "\n")
                raise SystemExit(1)
            if locked is None:
                say("File locking is unsupported in data/. Continuing setup anyway.\n")
            setup_language(
                state.DATA / "owner.local.json", state.DIRECTORY, select_host_comfy
            )
    except DataFolderError as error:
        raise SystemExit(str(error)) from None
