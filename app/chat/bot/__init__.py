"""Assemble the Telegram bot and initialize its group state."""

import json
import threading

from app.chat.bot.filtering import Filtering
from app.chat.bot.generation import Generation
from app.chat.bot.jobs import Jobs
from app.chat.bot.messages import Messages
from app.chat.bot.panel_messages import PanelMessages, load_panel_messages
from app.chat.bot.panels import Panels
from app.chat.bot.rooms import Rooms, group_rooms_file, rooms_initialized
from app.chat.bot.settings_control import SettingsControl, load_settings_control
from app.chat.bot.topic_input import TopicInputs
from app.chat.bot.topic_panel import TopicPanel
from app.chat.covers import CoverUpdates
from app.chat.sdxl_consent import SdxlConsent
from app.chat.tuning import TunePanels
from app.comfy import state
from app.messaging.telegram_api import request as telegram_request
from app.messaging.topic_sessions import TopicSessions, positive_id
from app.translations import DEFAULT_LANGUAGE, LANGUAGES, translate


class Bot(
    Messages,
    Jobs,
    Panels,
    SettingsControl,
    TopicInputs,
    TopicPanel,
    Filtering,
    Generation,
    Rooms,
    PanelMessages,
):
    def __init__(
        self,
        api,
        chat_id,
        idle,
        renderer,
        command_updates,
        *,
        transfers=None,
        delivery=None,
        shared_prompts=None,
        sdxl_consent=None,
        covers=None,
        is_owner=lambda _user_id: False,
    ):
        self.api = api
        self.chat_id = chat_id
        self.idle = idle
        self.settings_inputs = {}
        self.settings_lock = threading.RLock()
        self.booting = False
        self.running = {}  # 進度訊息 ID：（Future, Progress）
        self.renderer = renderer
        self.recovery = None
        self.jobs_topics = None
        self.transfers = transfers
        self.delivery = delivery
        self.shared_prompts = shared_prompts
        self.sdxl_consent = sdxl_consent or SdxlConsent(
            state.DATA / "sdxl-consent.local.json"
        )
        self.is_owner = is_owner
        self.covers = covers or CoverUpdates(telegram_request)
        self.command_updates = command_updates
        self.status_lock = threading.RLock()
        self.discard_after = 0
        self.pending_discards = {}
        self.status_snapshot = None
        self.status_missing = None
        self.status_recover_after = 0
        self.status_recovery_attempts = 0
        self.status_revalidate_after = 0
        self.status_probe_view = None
        self.image_buttons_notice = False
        self.rooms_file = group_rooms_file(chat_id)
        saved = (
            json.loads(self.rooms_file.read_text(encoding="utf-8"))
            if self.rooms_file.exists()
            else {}
        )
        self.rooms = saved.get("rooms", {})
        local_settings = saved.get("chat_id", chat_id) == chat_id
        self.settings_record_is_local = local_settings
        if not local_settings:
            for room in self.rooms.values():  # These numbers belong to another group.
                room.pop("panel", None)
                room.pop("messages", None)
                room.pop("refused", None)
        for room in self.rooms.values():
            refused = room.get("refused", [])
            if not isinstance(refused, list) or not all(map(positive_id, refused)):
                del room["refused"]
        self.panel_messages = load_panel_messages(saved, chat_id)
        self.settings_control = load_settings_control(saved) if local_settings else {}
        self.chat_only_topics = set(saved.get("chat_only_topics", []))
        self.forced_prompts = saved.get("forced_prompts", {})
        self.default_negative = saved.get("default_negative")
        self.generation_settings = saved.get("generation_settings", {})
        self.topic_settings = saved.get("topic_settings") or {}
        topic_names = (
            saved.get("topic_names") if saved.get("chat_id") == chat_id else None
        )
        self.topic_names = {int(key): name for key, name in (topic_names or {}).items()}
        self.topic_inputs = {}
        self.filter_inputs = {}
        self.filter_probe = None
        self.filter_verified = False
        self.topic_panels = {}
        self.bot_id = None
        self.update_member_tag = None
        self.topic_sessions = TopicSessions(
            api,
            chat_id,
            state.ROOMS_FILE.with_name(f"topic-sessions.{chat_id}.local.json"),
            telegram_request,
            self.tr,
        )
        self.tuning = TunePanels(self)
        self.initialized = rooms_initialized(saved)
        self.start_panel_pending = saved.get("start_panel_pending", False)
        progress_id = saved.get("start_progress_id")
        self.start_progress_id = progress_id if positive_id(progress_id) else None
        self.language = saved.get("language", DEFAULT_LANGUAGE)
        self.has_saved_language = saved.get("language") in LANGUAGES
        if self.language not in LANGUAGES:
            self.language = DEFAULT_LANGUAGE

    def tr(self, key, **values):
        return translate(self.language, key, **values)

    def is_jobs_topic(self, thread_id):
        return self.jobs_topics is not None and self.jobs_topics.owns_topic(
            self.chat_id, thread_id
        )
