import html
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from queue import Empty
from threading import Event, Thread

import psutil
from PySide6.QtCore import QEvent, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtGui import QIcon, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.desktop import EDITABLE, DesktopService
from app.version import __version__
from ui.automation import AutomationPanel
from ui.components import STYLE, Waveform, button, card, label, windows_appearance
from ui.memory import MemoryPanel
from ui.preferences import Preferences
from ui.vision import VisionPanel, is_screen_error_request, screen_mode

PAGES = (
    "Home Dashboard",
    "AI Conversation",
    "Voice Control",
    "AI Model Management",
    "Memory Management",
    "System Monitoring",
    "Active Tasks",
    "Task History",
    "Integrations",
    "Settings",
    "Visual Intelligence",
)
CANCELLABLE = {
    "Local voice chat",
    "Generate reply",
    "Dictation",
    "Wake listening",
    "Read response",
    "Windows tool",
    "Agent task",
    "Capture screen",
    "Capture camera",
    "Open vision image",
    "Analyze vision image",
}
APP_ICON = Path(__file__).resolve().parents[1] / "app" / "jarvis.ico"
COMPACT_WIDTH = 900


@dataclass(frozen=True)
class SystemSample:
    cpu: float
    memory: float
    used_gib: float
    total_gib: float
    process_cpu: float
    resident_mib: float


def monitor(stop, emit):
    process = psutil.Process()
    psutil.cpu_percent()
    process.cpu_percent()
    while not stop.wait(1):
        try:
            ram = psutil.virtual_memory()
            emit(
                "metrics",
                SystemSample(
                    psutil.cpu_percent(),
                    ram.percent,
                    (ram.total - ram.available) / 2**30,
                    ram.total / 2**30,
                    process.cpu_percent(),
                    process.memory_info().rss / 2**20,
                ),
            )
        except (OSError, psutil.Error):
            emit("metrics", None)


class Window(QMainWindow):
    def __init__(self, service):
        super().__init__()
        self.service = service
        self.jobs = service.jobs
        self.active = ""
        self.reply = ""
        self.language = "en"
        self.closing = False
        self.setWindowTitle("JARVIS")
        self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(1160, 760)
        self.setMinimumSize(740, 540)
        root = QWidget()
        self.setCentralWidget(root)
        shell = QVBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        top = QFrame()
        top.setObjectName("topbar")
        header = QHBoxLayout(top)
        header.setContentsMargins(18, 8, 18, 8)
        header.setSpacing(10)
        icon = label()
        icon.setPixmap(self.windowIcon().pixmap(28, 28))
        header.addWidget(icon)
        header.addWidget(label("JARVIS", "brand"))
        self.page_picker = QComboBox()
        self.page_picker.setAccessibleName("Go to a JARVIS page")
        self.page_picker.addItems(PAGES)
        header.addWidget(self.page_picker)
        header.addStretch(1)
        self.network_mode = button("Network settings", lambda: self.go_to("Settings"))
        self.network_mode.setObjectName("quiet")
        header.addWidget(self.network_mode)
        shell.addWidget(top)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        shell.addLayout(row, 1)
        self.rail = QFrame()
        self.rail.setObjectName("rail")
        self.rail.setFixedWidth(224)
        left = QVBoxLayout(self.rail)
        left.setContentsMargins(12, 16, 12, 16)
        left.setSpacing(8)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName("JARVIS navigation")
        self.nav.setWordWrap(True)
        self.nav.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.addItems(PAGES)
        left.addWidget(self.nav)
        row.addWidget(self.rail)
        self.stack = QStackedWidget()
        self.stack.setObjectName("pages")
        row.addWidget(self.stack, 1)
        self.pages = []
        for title in PAGES:
            page = QWidget()
            page.setObjectName("desktopPage")
            layout = QVBoxLayout(page)
            layout.setContentsMargins(28, 24, 28, 24)
            layout.setSpacing(14)
            layout.addWidget(label("Home" if title == "Home Dashboard" else title, "title"))
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(page)
            scroll.setAccessibleName(title)
            self.stack.addWidget(scroll)
            self.pages.append(layout)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.currentRowChanged.connect(self.page_picker.setCurrentIndex)
        self.page_picker.currentIndexChanged.connect(self.nav.setCurrentRow)
        self.nav.setCurrentRow(0)
        self.build()
        self._compact = None
        self._update_layout()
        previous = self.prompt
        for control in self.chat_buttons:
            self.setTabOrder(previous, control)
            previous = control
        self._fading_page = None
        self._fade = QPropertyAnimation(parent=self)
        self._fade.setPropertyName(b"opacity")
        self._fade.setDuration(130)
        self._fade.setStartValue(0.88)
        self._fade.setEndValue(1.0)
        self._fade.finished.connect(self._clear_fade)
        self.stack.currentChanged.connect(self._animate_page)
        self._refresh_appearance()
        self.service.start_schedules()
        self.stop_monitor = Event()
        self.monitor = Thread(target=monitor, args=(self.stop_monitor, self.jobs.emit))
        self.monitor.start()
        self.poller = QTimer(self)
        self.poller.timeout.connect(self.poll)
        self.poller.start(30)
        self.discover()

    def go_to(self, page):
        self.nav.setCurrentRow(PAGES.index(page))
        if page == "AI Conversation":
            self.prompt.setFocus()
        else:
            (self.page_picker if self._compact else self.nav).setFocus()

    def _card_action(self, title, destination):
        action = button(title, lambda: self.go_to(destination))
        action.setObjectName("cardAction")
        return action

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "_compact"):
            self._update_layout()

    def _update_layout(self):
        compact = self.width() < COMPACT_WIDTH
        if compact == self._compact:
            return
        self._compact = compact
        navigation_had_focus = self.nav.hasFocus() or self.page_picker.hasFocus()
        self.rail.setVisible(not compact)
        self.page_picker.setVisible(compact)
        if navigation_had_focus:
            (self.page_picker if compact else self.nav).setFocus()

        margin = 16 if compact else 28
        for layout in self.pages:
            layout.setContentsMargins(margin, 22, margin, 22)
        system, active, recent = self.overview_cards
        for tile in self.overview_cards:
            self.overview.removeWidget(tile)
        if compact:
            self.overview.addWidget(system, 0, 0, 1, 2)
            self.overview.addWidget(active, 1, 0)
            self.overview.addWidget(recent, 1, 1)
        else:
            self.overview.addWidget(system, 0, 0, 2, 1)
            self.overview.addWidget(active, 0, 1)
            self.overview.addWidget(recent, 1, 1)
        self.overview.setColumnStretch(0, 1 if compact else 3)
        self.overview.setColumnStretch(1, 1 if compact else 2)

        columns = 3 if compact else len(self.chat_buttons)
        for index, control in enumerate(self.chat_buttons):
            self.chat_actions.removeWidget(control)
            self.chat_actions.addWidget(control, index // columns, index % columns)

    def _refresh_appearance(self):
        high_contrast, self._animate = windows_appearance()
        style = "" if high_contrast else STYLE
        if style != self.styleSheet():
            self.setStyleSheet(style)
        self.wave.set_recording(self._animate and self.mic.text().startswith("Microphone ON"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ApplicationPaletteChange and hasattr(self, "_fade"):
            self._refresh_appearance()
            if not self._animate:
                self._fade.stop()
                self._clear_fade()

    def _animate_page(self, index):
        self._fade.stop()
        self._clear_fade()
        self._refresh_appearance()
        if not self._animate or not self.isVisible() or index < 0:
            return
        self._fading_page = self.stack.widget(index)
        effect = QGraphicsOpacityEffect(self._fading_page)
        effect.setOpacity(0.88)
        self._fading_page.setGraphicsEffect(effect)
        self._fade.setTargetObject(effect)
        self._fade.start()

    def _clear_fade(self):
        if self._fading_page is not None:
            self._fade.setTargetObject(None)
            self._fading_page.setGraphicsEffect(None)
            self._fading_page = None

    def build(self):
        (
            home,
            chat,
            voice,
            models,
            memory,
            system,
            active,
            history,
            integrations,
            settings,
            vision,
        ) = self.pages
        home.addWidget(label("AI services", "section"))
        providers = QHBoxLayout()
        providers.setSpacing(14)
        home.addLayout(providers)
        self.home_values = {}
        for title, caption, destination, action in (
            ("Local AI", "Local AI · Ollama", "AI Model Management", "View installed models"),
            ("Cloud AI", "Cloud AI · OpenAI", "Settings", "Review network settings"),
        ):
            tile, value = card(caption)
            providers.addWidget(tile, 1)
            tile.layout().addWidget(
                self._card_action(action, destination), alignment=Qt.AlignmentFlag.AlignLeft
            )
            self.home_values[title] = value

        self.overview = QGridLayout()
        self.overview.setSpacing(14)
        home.addLayout(self.overview)
        load, self.load_status = card("System load")
        self.load_status.setText("Sampling…")
        self.load_meters = []
        for title in ("CPU utilization", "Physical memory"):
            line = QHBoxLayout()
            line.addWidget(label(title))
            line.addStretch()
            reading = label()
            line.addWidget(reading)
            load.layout().addLayout(line)
            meter = QProgressBar()
            meter.setRange(0, 100)
            meter.setTextVisible(False)
            meter.setAccessibleName(title)
            meter.hide()
            load.layout().addWidget(meter)
            self.load_meters.append((reading, meter))
        self.memory_usage = label(name="caption")
        load.layout().addWidget(self.memory_usage)
        load.layout().addStretch()
        load.layout().addWidget(
            self._card_action("Open System Monitoring", "System Monitoring"),
            alignment=Qt.AlignmentFlag.AlignLeft,
        )

        task_cards = []
        for title, destination, action in (
            ("Active task", "Active Tasks", "Open Active Tasks"),
            ("Recent conversation", "AI Conversation", "Open conversation"),
        ):
            tile, value = card(title)
            tile.layout().addWidget(
                self._card_action(action, destination), alignment=Qt.AlignmentFlag.AlignLeft
            )
            task_cards.append(tile)
            self.home_values[title] = value
        self.overview_cards = (load, *task_cards)
        self.home_values["Recent conversation"].setText("No messages this session")
        self.home_values["Active task"].setText("Idle")
        voice_tile, self.mic = card("Voice activity")
        self.mic.setText("Microphone off")
        voice_tile.layout().removeWidget(self.mic)
        voice_row = QHBoxLayout()
        voice_row.addWidget(self.mic, 1)
        voice_row.addWidget(self._card_action("Open Voice Control", "Voice Control"))
        voice_tile.layout().addLayout(voice_row)
        self.wave = Waveform()
        voice_tile.layout().addWidget(self.wave)
        home.addWidget(voice_tile)
        home.addStretch()

        self.chatlog = QPlainTextEdit()
        self.chatlog.setReadOnly(True)
        self.chatlog.setTabChangesFocus(True)
        self.chatlog.setAccessibleName("Conversation transcript")
        self.chatlog.setPlaceholderText("Your conversation appears here.")
        self.chatlog.setMinimumHeight(120)
        self.chatlog.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        chat.addWidget(self.chatlog, 1)
        composer, message_label = card("Message JARVIS")
        message_label.hide()
        chat.addWidget(composer)
        self.prompt = QLineEdit()
        self.prompt.setPlaceholderText("Message JARVIS")
        self.prompt.setAccessibleName("Message JARVIS")
        self.prompt.returnPressed.connect(self.send)
        composer.layout().addWidget(self.prompt)
        self.chat_actions = QGridLayout()
        self.chat_actions.setSpacing(8)
        composer.layout().addLayout(self.chat_actions)
        self.stop_buttons = [button("Stop", self.stop)]
        self.copy_button = button("Copy response", self.copy)
        self.chat_buttons = (
            button("Send", self.send, True),
            button("Local voice chat", self.local_voice_chat),
            button("Voice input", lambda: self.capture(False)),
            self.stop_buttons[0],
            button("Analyze image", lambda: self.go_to("Visual Intelligence")),
            self.copy_button,
        )
        self.voice_status = label("Microphone off")
        voice.addWidget(self.voice_status)
        voice.addWidget(button("Start push-to-talk", lambda: self.capture(False), True))
        self.finish_button = button("Finish dictation", self.jobs.finish.set)
        voice.addWidget(self.finish_button)
        voice.addWidget(button("Listen once for Hey Jarvis", lambda: self.capture(True)))
        self.speak_button = button("Read last response aloud", self.speak)
        voice.addWidget(self.speak_button)
        self.stop_buttons.append(button("Stop audio or generation", self.stop))
        voice.addWidget(self.stop_buttons[-1])
        voice.addStretch()
        self.model_list = QListWidget()
        self.model_list.setAccessibleName("Installed local models")
        models.addWidget(self.model_list)
        models.addWidget(button("Refresh installed models", self.discover))
        models.addWidget(button("Use selected local model", self.select_model))
        tabs = QTabWidget()
        memory.addWidget(tabs)
        notes = QWidget()
        tabs.addTab(notes, "Memories")
        self.memory_panel = MemoryPanel(self, QVBoxLayout(notes))
        saved_page = QWidget()
        tabs.addTab(saved_page, "Saved conversations")
        memory = QVBoxLayout(saved_page)
        self.saved_list = QListWidget()
        self.saved_list.setAccessibleName("Saved conversations")
        self.saved_preview = QPlainTextEdit()
        self.saved_preview.setReadOnly(True)
        self.saved_preview.setTabChangesFocus(True)
        self.saved_preview.setAccessibleName("Saved conversation preview")
        memory.addWidget(label("Saved conversations", "caption"))
        memory.addWidget(self.saved_list)
        memory.addWidget(self.saved_preview)
        for title, action in (
            (
                "Refresh saved conversations",
                lambda: self.begin("Load saved chats", self.service.saved),
            ),
            ("View selected", self.view_saved),
            ("Save this conversation", self.save),
            ("Forget selected", self.forget),
        ):
            memory.addWidget(button(title, action))
        system_card, self.metrics = card("Host and JARVIS process measurements")
        self.metrics.setText("Sampling…")
        system.addWidget(system_card)
        system.addWidget(
            label("Host and JARVIS process measurements, updated every second", "caption")
        )
        system.addStretch()
        self.active_label = label("Idle")
        active.addWidget(self.active_label)
        self.stop_buttons.append(button("Cancel current operation", self.stop))
        active.addWidget(self.stop_buttons[-1])
        self.automation = AutomationPanel(self, active)
        active.addStretch()
        history.addWidget(label("Operations during this desktop session", "caption"))
        self.history = QListWidget()
        self.history.setAccessibleName("Desktop session task history")
        history.addWidget(self.history)
        history.addWidget(button("Refresh task history and audit", self.load_audit))
        history.addWidget(label("Agent execution history", "caption"))
        self.agent_history = QPlainTextEdit()
        self.agent_history.setReadOnly(True)
        self.agent_history.setTabChangesFocus(True)
        self.agent_history.setAccessibleName("Agent execution history")
        history.addWidget(self.agent_history)
        history.addWidget(label("Automation audit", "caption"))
        self.audit = QPlainTextEdit()
        self.audit.setReadOnly(True)
        self.audit.setTabChangesFocus(True)
        self.audit.setAccessibleName("Automation audit")
        self.audit.setPlaceholderText("Recent automation events appear here.")
        history.addWidget(self.audit)
        self.connections = label()
        integrations.addWidget(self.connections)
        self.integration_tool = QComboBox()
        self.integration_tool.setAccessibleName("Integration tool")
        families = {
            "accounts",
            "github",
            "calendar",
            "email",
            "browser",
            "documents",
            "mcp",
            "reminders",
            "schedules",
        }
        self.integration_tool.addItems(
            sorted(name for name in self.automation.catalog if name.split(".")[0] in families)
        )
        integrations.addWidget(self.integration_tool)
        integrations.addWidget(button("Open integration tool", self.open_integration))
        integrations.addWidget(
            label(
                "Enable remote services in Settings. Use accounts.connect to authorize an account. "
                "Document searches use the folder granted in Active Tasks.",
                "caption",
            )
        )
        self.last_notification = label("")
        integrations.addWidget(self.last_notification)
        integrations.addStretch()
        settings.addWidget(label(f"JARVIS {__version__}", "caption"))
        self.preferences = Preferences(settings, self.service.saved_settings, self.apply)
        if self.service.offline:
            settings.addWidget(label("Local-only mode is enforced for this launch.", "caption"))
            self.preferences.fields["local_only"].setEnabled(False)
        self.vision = VisionPanel(self, vision)
        self.provider_status()
        self.nav.currentRowChanged.connect(self.on_navigation)

    def open_integration(self):
        self.nav.setCurrentRow(PAGES.index("Active Tasks"))
        self.automation.tabs.setCurrentIndex(1)
        self.automation.selector.setCurrentText(self.integration_tool.currentText())

    def on_navigation(self, index):
        if index == 4 and not self.active:
            self.begin("Load saved chats", self.service.saved)
        elif index == 7 and not self.active:
            self.load_audit()

    def load_audit(self):
        def load():
            events = self.service.orchestrator.registry.history()
            self.jobs.emit("tool_audit", events)
            self.jobs.emit("agent_history", self.service.orchestrator.agent.history.recent())

        self.begin("Load automation audit", load)

    def provider_status(self):
        s = self.service.settings
        self.network_mode.setText("Local-only mode" if s.local_only else "Network settings")
        cloud = (
            "Disabled"
            if s.local_only or not s.cloud_enabled
            else (
                "Configured · untested"
                if s.openai_api_key and s.openai_model
                else "Configuration needed"
            )
        )
        self.home_values["Cloud AI"].setText(cloud)
        self.update_connections()

    def show_system_sample(self, sample: SystemSample | None):
        self.load_status.setVisible(sample is None)
        if sample is None:
            self.load_status.setText("Measurements unavailable")
            self.metrics.setText("Hardware measurements unavailable")
            self.memory_usage.clear()
        else:
            memory = f"{sample.used_gib:.1f} of {sample.total_gib:.1f} GiB in use"
            self.memory_usage.setText(memory)
            self.metrics.setText(
                f"Host CPU {sample.cpu:.0f}% · RAM {sample.memory:.0f}%\n"
                f"{memory}\n\n"
                f"JARVIS CPU {sample.process_cpu:.0f}% · {sample.resident_mib:.0f} MiB resident"
            )
        values = (sample.cpu, sample.memory) if sample is not None else (None, None)
        for (reading, meter), value in zip(self.load_meters, values, strict=True):
            reading.setText("Unavailable" if value is None else f"{value:.0f}%")
            meter.setVisible(value is not None)
            if value is not None:
                meter.setValue(round(value))

    def update_connections(self):
        settings = self.service.settings
        enabled = [
            name
            for name in ("github", "calendar", "email", "browser", "mcp")
            if getattr(settings, f"{name}_enabled")
        ]
        network = "Local-only mode" if settings.local_only else ", ".join(enabled) or "None enabled"
        self.connections.setText(
            f"Ollama     {self.home_values['Local AI'].text()}\n\n"
            f"OpenAI     {self.home_values['Cloud AI'].text()}\n\nRemote integrations     {network}"
        )

    def begin(self, name, operation):
        if self.active or self.closing:
            self.statusBar().showMessage("Wait for the active operation or stop it.")
            return False
        self.jobs.start(name, operation)
        self.active = name
        self.active_label.setText(name)
        self.home_values["Active task"].setText(name)
        self.statusBar().showMessage(name)
        return True

    def discover(self):
        if self.begin("Discover models", self.service.discover):
            self.home_values["Local AI"].setText("Checking…")

    def select_model(self):
        selected = self.model_list.currentItem()
        if selected:
            self.preferences.fields["local_model"].setText(selected.text())
            values = self.service.settings.model_dump(include=set(EDITABLE))
            self.apply(values | {"local_model": selected.text()})
        else:
            self.statusBar().showMessage("Select an installed model first.")

    def apply(self, values):
        def save():
            self.service.configure(values)
            self.jobs.emit("configured", None)

        self.begin("Save settings", save)

    def send(self):
        prompt = self.prompt.text().strip()
        if not prompt:
            return
        if is_screen_error_request(prompt):
            if self.vision.ready():
                self.nav.setCurrentRow(PAGES.index("Visual Intelligence"))
                self.vision.mode.setCurrentIndex(self.vision.mode.findData("error"))
                self.vision.screen(explain=True)
                self.prompt.clear()
            return
        if screen_mode(prompt):
            answer = self.vision.conversation_screen_answer()

            def operation():
                self.jobs.emit("delta", answer(prompt))
        else:
            cloud = self.service.settings.desktop_provider == "OpenAI"

            def operation():
                self.service.reply(prompt, cloud)

        if self.begin("Generate reply", operation):
            self.prompt.clear()
            self.show_prompt(prompt)

    def show_prompt(self, prompt):
        self.reply = ""
        self.chatlog.appendPlainText(f"You\n{prompt}\n\nJARVIS\n")
        self.home_values["Recent conversation"].setText(prompt[:200])

    def local_voice_chat(self):
        screen_answer = self.vision.conversation_screen_answer()
        self.begin("Local voice chat", lambda: self.service.local_voice_chat(screen_answer))

    def copy(self):
        if self.reply:
            QApplication.clipboard().setText(self.reply)
        else:
            self.statusBar().showMessage("No response to copy.")

    def capture(self, wake):
        if self.begin(
            "Wake listening" if wake else "Dictation", lambda: self.service.capture(wake)
        ):
            self.nav.setCurrentRow(2)

    def speak(self):
        reply, language = self.reply, self.language
        if reply:
            self.begin("Read response", lambda: self.service.speak(reply, language))
        else:
            self.statusBar().showMessage("Generate a response first.")

    def stop(self):
        if self.active in CANCELLABLE:
            self.jobs.cancel.set()
            self.statusBar().showMessage("Stopping…")
        elif self.active:
            self.statusBar().showMessage("Finishing the current operation…")

    def save(self):
        if (
            QMessageBox.question(
                self,
                "Save conversation",
                "Store this conversation and future turns in your local profile?",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.begin("Save conversation", self.service.save_chat)

    def view_saved(self):
        item = self.saved_list.currentItem()
        if item:
            identifier = item.text()

            def load():
                _, messages = self.service.store.history(identifier)
                self.jobs.emit(
                    "preview", "\n\n".join(f"{m.role}\n{m.content}" for m in messages[1:])
                )

            self.begin("Read saved chat", load)
        else:
            self.statusBar().showMessage("Select a saved conversation.")

    def forget(self):
        item = self.saved_list.currentItem()
        if item:
            identifier = item.text()
            if (
                QMessageBox.question(
                    self, "Forget conversation", f"Delete saved conversation {identifier}?"
                )
                == QMessageBox.StandardButton.Yes
            ):
                self.begin("Forget saved chat", lambda: self.service.forget(identifier))
        else:
            self.statusBar().showMessage("Select a saved conversation.")

    def approval(self, decision):
        box = QMessageBox(self)
        box.setWindowTitle("Approve OpenAI request")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"Send these messages to {decision.model}? Reserve {decision.cents} US cents.")
        box.setInformativeText("Review the outgoing conversation under Show Details.")
        box.setDetailedText(
            json.dumps(
                [{"role": m.role, "content": m.content} for m in decision.messages],
                ensure_ascii=False,
            )
        )
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        decision.allowed = not self.closing and box.exec() == QMessageBox.StandardButton.Yes
        decision.answered.set()

    def _append_reply(self, chunks):
        text = "".join(chunks)
        self.reply += text
        self.chatlog.moveCursor(QTextCursor.MoveOperation.End)
        self.chatlog.insertPlainText(text)
        self.chatlog.ensureCursorVisible()

    def poll(self):
        chunks = []
        for _ in range(256):
            try:
                kind, value = self.jobs.events.get_nowait()
            except Empty:
                break
            if kind == "delta":
                chunks.append(value)
                continue
            if chunks:
                self._append_reply(chunks)
                chunks.clear()
            if kind.startswith("vision_"):
                self.vision.receive(kind, value)
            elif kind == "approval":
                self.approval(value)
            elif kind == "tool_approval":
                self.automation.approve(value)
            elif kind == "tool_result":
                self.automation.output.setPlainText(value)
            elif kind == "command_notice":
                position = self.statusBar().mapToGlobal(QPoint(8, 0))
                QToolTip.showText(position, html.escape(value[:240]), self, msecShowTime=5000)
            elif kind == "schedule_notice":
                self.last_notification.setText(value)
                self.statusBar().showMessage(value, 30000)
            elif kind in {"agent_progress", "agent_result"}:
                self.automation.task_log.appendPlainText(value)
            elif kind == "agent_history":
                entries = []
                for task in value:
                    lines = [
                        f"{task['intent']} · {task['status']} · {task['id']}",
                        *(
                            f"  {event['step']}   {event['tool']}   {event['status']}"
                            for event in task["events"]
                        ),
                    ]
                    if task["summary"]:
                        lines.append(task["summary"])
                    entries.append("\n".join(lines))
                self.agent_history.setPlainText("\n\n".join(entries) or "No agent tasks yet.")
            elif kind == "tool_audit":
                self.audit.setPlainText(
                    "\n".join(
                        f"{row['utc']} UTC   {row['tool']}   {row['event']}   {row['request']}"
                        for row in value
                    )
                    or "No automation events yet."
                )
            elif kind == "tool_scope":
                self.automation.scope.setText(
                    str(self.service.orchestrator.files.root or "File access disabled")
                )
            elif kind == "models":
                self.model_list.clear()
                self.model_list.addItems(value)
                self.home_values["Local AI"].setText(f"Connected · {len(value)} installed")
                self.update_connections()
            elif kind == "configured":
                self.provider_status()
            elif kind == "cloud_used":
                self.home_values["Cloud AI"].setText("Last request succeeded")
                self.update_connections()
            elif kind == "memories":
                self.memory_panel.show_records(value)
                self.prompt.setPlaceholderText(
                    "Message JARVIS" + (f" · {value[0]}" if value[0] else "")
                )
            elif kind == "summary_draft":
                self.memory_panel.summary(value)
            elif kind == "saved":
                self.saved_list.clear()
                self.saved_list.addItems(value)
                self.saved_preview.clear()
            elif kind == "preview":
                self.saved_preview.setPlainText(value)
            elif kind == "reset_chat":
                self.prompt.clear()
                self.reply = ""
                self.chatlog.clear()
                self.home_values["Recent conversation"].setText("No messages this session")
            elif kind == "metrics":
                self.show_system_sample(value)
            elif kind == "level":
                if self.wave.timer.isActive():
                    self.wave.peak = max(self.wave.peak, value)
            elif kind == "mic":
                self.mic.setText(value)
                self.voice_status.setText(value)
                if self.active == "Local voice chat":
                    self.statusBar().showMessage(value)
                self.wave.set_recording(self._animate and value.startswith("Microphone ON"))
            elif kind == "voice_prompt":
                prompt, self.language = value
                self.show_prompt(prompt)
            elif kind == "transcript":
                transcript, self.language = value
                self.prompt.setText(transcript)
                self.nav.setCurrentRow(1)
            elif kind == "error":
                self.statusBar().showMessage(value)
                if self.active == "Discover models":
                    self.home_values["Local AI"].setText("Unavailable")
                    self.update_connections()
                if self.active in {"Generate reply", "Local voice chat"}:
                    self.chatlog.appendPlainText(value)
                elif self.active == "Windows tool":
                    self.automation.output.setPlainText(value)
                elif self.active == "Agent task":
                    self.automation.task_log.appendPlainText(value)
                elif self.active in {
                    "Capture screen",
                    "Capture camera",
                    "Open vision image",
                    "Analyze vision image",
                }:
                    self.vision.result.setPlainText(value)
            elif kind == "done":
                name, outcome = value
                self.active = ""
                self.vision.finished(name, outcome)
                self.history.insertItem(0, f"{datetime.now():%H:%M:%S}   {name}   ·   {outcome}")
                self.active_label.setText("Idle")
                self.home_values["Active task"].setText("Idle")
                self.mic.setText("Microphone off")
                self.voice_status.setText("Microphone off")
                self.wave.set_recording(False)
                if outcome != "Failed":
                    self.statusBar().showMessage(f"{name} · {outcome}")
        if chunks:
            self._append_reply(chunks)
        if self.closing and not self.active:
            self.close()
        else:
            for control in self.stop_buttons:
                control.setEnabled(self.active in CANCELLABLE and not self.jobs.cancel.is_set())
            self.finish_button.setEnabled(self.mic.text().startswith("Microphone ON"))
            self.copy_button.setEnabled(bool(self.reply))
            self.speak_button.setEnabled(bool(self.reply) and not self.active)
            self.preferences.apply.setEnabled(not self.active)

    def closeEvent(self, event):
        self.closing = True
        self.stop_monitor.set()
        self.service.request_stop()
        if self.active:
            self.stop()
            event.ignore()
            return
        self.poller.stop()
        self._fade.stop()
        self._clear_fade()
        self.wave.set_recording(False)
        self.monitor.join()
        event.accept()


def run_desktop(settings, db, *, offline=False, recovered=False, logger=None):
    app = QApplication.instance() or QApplication([])
    app.setApplicationName("JARVIS")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(APP_ICON)))
    service = DesktopService(settings, db, offline=offline, logger=logger)
    app.aboutToQuit.connect(service.request_stop)
    window = None
    try:
        window = Window(service)
        window.show()
        if recovered:
            QMessageBox.information(
                window,
                "JARVIS recovered",
                "The previous session ended unexpectedly. The database passed its integrity check. "
                "Review interrupted work in Task History before retrying.",
            )
        return app.exec()
    finally:
        app.aboutToQuit.disconnect(service.request_stop)
        service.request_stop()
        if window is not None:
            window.stop_monitor.set()
            window.monitor.join()
        service.close()
