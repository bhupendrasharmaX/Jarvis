"""Desktop application services. Qt widgets never receive provider credentials."""

import json
import logging
from array import array
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from queue import Queue
from threading import Event, Thread
from time import monotonic

import httpx
from pydantic import ValidationError
from sqlalchemy import text

from agents.commands import local_suggester
from ai.conversation import Conversation
from ai.providers import AIError, Ollama, OpenAIProvider
from ai.router import ModelRouter
from config.settings import Settings
from core.orchestrator import Orchestrator
from database.conversations import Conversations
from database.store import Database
from memory.recall import Recall
from memory.store import project_key, summarize
from security.private_text import retained, retained_turn
from tools.registry import ToolError
from voice.audio import Microphone, VoiceError
from voice.recognition import Recognizer
from voice.synthesis import Speaker
from voice.wake import wake_detector

EDITABLE = (
    "github_enabled",
    "browser_enabled",
    "calendar_enabled",
    "email_enabled",
    "mcp_enabled",
    "memory_recall",
    "semantic_memory",
    "embedding_model",
    "desktop_provider",
    "local_model",
    "vision_local_model",
    "vision_cloud_model",
    "openai_model",
    "local_only",
    "cloud_enabled",
    "microphone_enabled",
    "voice_language",
    "whisper_dir",
    "piper_en",
    "piper_hi",
    "wake_model",
    "wake_threshold",
    "input_device",
    "output_device",
)


@dataclass
class Decision:
    model: str
    messages: tuple
    cents: int
    answered: Event = field(default_factory=Event)
    allowed: bool = False


@dataclass
class ToolDecision:
    name: str
    preview: str
    answered: Event = field(default_factory=Event)
    allowed: bool = False


class DesktopJobs:
    """One foreground operation owns the conversation and devices at a time."""

    def __init__(self, logger: logging.Logger | None = None) -> None:
        self.logger = logger
        self.events = Queue()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop")
        self.future = None
        self.cancel = Event()
        self.finish = Event()

    def emit(self, kind: str, value: object) -> None:
        self.events.put((kind, value))

    def start(self, name: str, operation: Callable[[], None]) -> None:
        if self.future and not self.future.done():
            raise AIError("Wait for the current operation.")
        self.cancel.clear()
        self.finish.clear()

        def work() -> None:
            started = monotonic()
            outcome = "Completed"
            error_type = None
            try:
                operation()
            except (AIError, VoiceError, ToolError) as error:
                self.emit("error", str(error))
                error_type = type(error).__name__
                outcome = "Failed"
            except (ImportError, OSError) as error:
                self.emit("error", f"{type(error).__name__}: check installed packages and devices.")
                error_type = type(error).__name__
                outcome = "Failed"
            except Exception as error:
                self.emit("error", f"Operation failed ({type(error).__name__}).")
                error_type = type(error).__name__
                outcome = "Failed"
            stopped = self.cancel.is_set() and (
                name not in {"Windows tool", "Agent task"} or outcome == "Failed"
            )
            if self.logger:
                event = (
                    "desktop.operation.stopped"
                    if stopped
                    else f"desktop.operation.{outcome.lower()}"
                )
                details = {"elapsed_ms": round((monotonic() - started) * 1000)}
                if error_type:
                    details["error_type"] = error_type
                level = logging.WARNING if outcome == "Failed" and not stopped else logging.DEBUG
                self.logger.log(level, event, extra=details)
            self.emit("done", (name, "Stopped" if stopped else outcome))

        self.future = self.executor.submit(work)

    def approval(self, model, messages, cents) -> bool:
        decision = Decision(model, messages, cents)
        self.emit("approval", decision)
        while not self.cancel.is_set():
            if decision.answered.wait(0.05):
                return decision.allowed and not self.cancel.is_set()
        return False

    def approve_tool(self, tool, preview, run) -> bool:
        decision = ToolDecision(tool.name, json.dumps(preview, indent=2, ensure_ascii=True))
        self.emit("tool_approval", decision)
        try:
            while not decision.answered.wait(0.05):
                run.check()
            return decision.allowed
        finally:
            decision.answered.set()


def _validate_preferences(base: Settings, changes: dict) -> Settings:
    if not isinstance(changes, dict) or set(changes) - set(EDITABLE):
        raise AIError("Unsupported desktop setting.")
    try:
        return Settings.model_validate(base.model_dump() | changes)
    except ValidationError:
        raise AIError("Invalid settings. Check model names, paths and device numbers.") from None


def desktop_settings(base: Settings, db: Database) -> Settings:
    with db.session() as session:
        present = session.scalar(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_preferences'")
        )
        payload = (
            session.scalar(text("SELECT payload FROM desktop_preferences WHERE id=1"))
            if present
            else None
        )
    return _validate_preferences(base, json.loads(payload) if payload is not None else {})


class DesktopService:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        *,
        offline: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        self.base = settings
        self.offline = offline
        self.saved_settings = desktop_settings(settings, db)
        self.settings = self._effective(self.saved_settings)
        self.store = Conversations(db)
        self.jobs = DesktopJobs(logger)
        self.orchestrator = Orchestrator(db, self.jobs.approve_tool, lambda: self.settings)
        self.schedule_stop = Event()
        self.schedule_worker = None
        self.client = httpx.Client(
            base_url=f"http://127.0.0.1:{settings.ollama_port}", trust_env=False, timeout=45
        )
        self.local = Ollama(self.client)
        self.chat = Conversation(self.router(), self.store)
        self.recognizer = None
        self.speaker = None

    def _effective(self, settings: Settings) -> Settings:
        return settings.model_copy(update={"local_only": True}) if self.offline else settings

    def configure(self, changes: dict) -> None:
        new = _validate_preferences(self.base, changes)
        payload = new.model_dump_json(include=set(EDITABLE))
        with self.store.db.session() as session:
            session.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS desktop_preferences "
                    "(id INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
                )
            )
            session.execute(
                text("INSERT OR REPLACE INTO desktop_preferences VALUES (1,:p)"), {"p": payload}
            )
        self.saved_settings = new
        self.settings = self._effective(new)
        self.chat.router = self.router()
        self.chat.recall = Recall(self.chat.recall.store, self.settings)
        self.recognizer = self.speaker = None

    def router(self) -> ModelRouter:
        key = self.settings.openai_api_key
        provider = OpenAIProvider(key.get_secret_value()) if key else None
        return ModelRouter(self.settings, self.local, provider)

    def command(self, prompt: str) -> str | None:
        """Run a recognised command and return JARVIS's reply, or None for conversation."""
        s = self.settings
        if not s.commands_enabled:
            return None
        suggest = (
            local_suggester(self.local, s.local_model)
            if s.ai_commands and s.local_enabled
            else None
        )
        return self.orchestrator.commands.handle(prompt, self.jobs.cancel, suggest)

    def reply(self, prompt: str, cloud: bool, *, voice_turn: bool = False) -> str:
        answer = self.command(prompt)
        if answer is not None:
            self.jobs.emit("delta", answer)
            self.jobs.emit("command_notice", answer)
            if self.settings.speak_command_results and not voice_turn:
                try:
                    self.speak(answer, "en")
                except Exception:
                    self.jobs.emit(
                        "command_notice", "Command reply available in chat. Playback failed."
                    )
            return answer
        chunks = []

        def display(chunk):
            chunks.append(chunk)
            self.jobs.emit("delta", chunk)

        original_scope = self.chat.project
        completed = self.orchestrator.converse(
            self.chat,
            prompt,
            cloud,
            self.jobs.approval,
            self.jobs.cancel,
            display,
        )
        if cloud and completed:
            self.jobs.emit("cloud_used", True)
        if original_scope != self.chat.project:
            self.saved()
        return "".join(chunks) if completed else ""

    def capture(self, wake: bool) -> None:
        result = self.listen(wake)
        if result:
            self.jobs.emit("transcript", result)

    def listen(self, wake=False, *, end_on_silence=False):
        s = self.settings
        if not s.microphone_enabled:
            raise VoiceError("Enable microphone permission in Settings.")
        import sounddevice as audio

        trigger = wake_detector(s.wake_model, s.wake_threshold) if wake else None
        mic = Microphone(audio, s.input_device, s.microphone_enabled)

        def observe(frame: bytes) -> None:
            samples = array("h", frame)
            self.jobs.emit("level", max(map(abs, samples)) / 32768)

        pcm = mic.capture(
            self.jobs.finish,
            self.jobs.cancel,
            s.utterance_seconds,
            lambda state: self.jobs.emit("mic", state),
            trigger,
            observe,
            end_on_silence=end_on_silence,
        )
        if pcm and not self.jobs.cancel.is_set():
            self.jobs.emit("mic", "Off · transcribing")
            if self.recognizer is None:
                self.recognizer = Recognizer(s.whisper_dir, s.voice_language)
            result = self.recognizer.transcribe(pcm)
            if not self.jobs.cancel.is_set():
                return result

    def local_voice_chat(self, screen_answer):
        """One foreground worker owns listening, local answers and playback until Stop."""
        s = self.settings
        if not s.microphone_enabled:
            raise VoiceError("Enable microphone permission in Settings.")
        detect = wake_detector(s.wake_model, s.wake_threshold) if s.wake_model else None
        while not self.jobs.cancel.is_set():
            self.jobs.finish.clear()
            result = self.listen(end_on_silence=True)
            if not result or self.jobs.cancel.is_set():
                return
            prompt, language = result
            if prompt.casefold().strip(" .!?") in {"stop listening", "end voice chat"}:
                return
            self.jobs.emit("mic", "Microphone off · preparing reply")
            self.jobs.emit("voice_prompt", result)
            answer = screen_answer(prompt)
            if answer is None:
                answer = self.reply(prompt, False, voice_turn=True)
            else:
                self.jobs.emit("delta", answer)
            if answer and not self.jobs.cancel.is_set():
                self.play_voice_reply(answer, language, detect)

    def play_voice_reply(self, answer, language, detect):
        if detect is None:
            self.jobs.emit("mic", "Microphone off · speaking")
            self.speak(answer, language)
            return
        import sounddevice as audio

        finished = Event()
        interrupt = Event()
        mic = Microphone(audio, self.settings.input_device, self.settings.microphone_enabled)

        def watch():
            def check(frame):
                if detect(frame):
                    interrupt.set()
                    finished.set()
                return False

            try:
                mic.capture(
                    finished,
                    self.jobs.cancel,
                    1,
                    lambda state: self.jobs.emit("mic", state),
                    trigger=check,
                )
            finally:
                interrupt.set()

        with ThreadPoolExecutor(max_workers=1) as executor:
            listener = executor.submit(watch)
            try:
                self.speak(answer, language, interrupt)
            finally:
                finished.set()
                listener.result()

    def speak(self, reply: str, language: str, cancel=None) -> None:
        import sounddevice as audio

        s = self.settings
        if self.speaker is None:
            self.speaker = Speaker(audio, s.output_device, {"en": s.piper_en, "hi": s.piper_hi})
        self.speaker.speak(reply, language, cancel or self.jobs.cancel)

    def discover(self) -> None:
        if not self.settings.local_enabled:
            raise AIError("Local AI disabled.")
        self.jobs.emit("models", self.local.models())

    def saved(self) -> None:
        self.jobs.emit("saved", self.store.saved(self.chat.project))
        self.refresh_memories()

    def refresh_memories(self, query: str = "") -> None:
        recall = self.chat.recall
        if query.strip():
            hits = recall.search(query, self.chat.project, 100, include_preferences=False)
        else:
            hits = [(r, None) for r in recall.store.records(self.chat.project)]
        self.jobs.emit(
            "memories",
            (
                self.chat.project,
                hits,
                recall.status if query else "",
                sorted(set(recall.store.projects()) | set(self.store.projects())),
            ),
        )

    def switch_project(self, project: str) -> None:
        scope = project_key(project)
        if scope != self.chat.project:
            self.chat = Conversation(self.router(), self.store, project=scope)
            self.jobs.emit("reset_chat", None)
        self.saved()

    def summary_draft(self) -> None:
        messages = (
            self.store.history(self.chat.session_id)[1]
            if self.chat.session_id
            else self.chat.messages
        )
        self.jobs.emit("summary_draft", summarize(messages))

    def save_chat(self) -> None:
        if self.chat.session_id is None:
            from uuid import uuid4

            identifier = str(uuid4())
            messages = self.chat.messages
            if len(messages) < 3:
                raise AIError("Complete a conversation turn before saving.")
            with self.store.db.session() as session:
                session.execute(
                    text("INSERT INTO conversations VALUES (:id,:system)"),
                    {"id": identifier, "system": retained(messages[0].content)},
                )
                if self.chat.project:
                    session.execute(
                        text("INSERT INTO conversation_scopes VALUES (:id,:p)"),
                        {"id": identifier, "p": self.chat.project},
                    )
                for i in range(1, len(messages), 2):
                    prompt, reply = retained_turn(messages[i].content, messages[i + 1].content)
                    session.execute(
                        text("INSERT INTO turns VALUES (:id,:seq,:prompt,:reply,1)"),
                        {
                            "id": identifier,
                            "seq": (i + 1) // 2,
                            "prompt": prompt,
                            "reply": reply,
                        },
                    )
            self.chat.session_id = identifier
        self.saved()

    def forget(self, identifier: str) -> None:
        self.store.forget(identifier)
        if self.chat.session_id == identifier:
            self.chat = Conversation(self.router(), self.store, project=self.chat.project)
            self.jobs.emit("reset_chat", None)
        self.saved()

    def start_schedules(self):
        if self.schedule_worker is not None:
            return

        def poll():
            unavailable = False
            while not self.schedule_stop.is_set():
                try:
                    notice = self.orchestrator.schedules.tick(
                        self.orchestrator.registry, self.schedule_stop
                    )
                    unavailable = False
                    if notice is not None:
                        self.jobs.emit("schedule_notice", notice)
                        continue
                except Exception:
                    if not unavailable:
                        self.jobs.emit(
                            "schedule_notice", "Local scheduler unavailable. Check profile storage."
                        )
                    unavailable = True
                self.schedule_stop.wait(5)

        self.schedule_worker = Thread(target=poll, name="local-schedules", daemon=True)
        self.schedule_worker.start()

    def request_stop(self) -> None:
        self.jobs.cancel.set()
        self.schedule_stop.set()

    def close(self) -> None:
        self.request_stop()
        if self.schedule_worker is not None:
            self.schedule_worker.join()
        self.jobs.executor.shutdown(wait=True)
        self.orchestrator.vision.clear()
        self.client.close()
