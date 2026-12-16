import os
from threading import Thread
from time import monotonic

import pytest

from ai.providers import AIError, Message
from app.desktop import DesktopJobs, DesktopService
from config.settings import Settings
from database.store import Database


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "desktop.sqlite3")
    db.open()
    desktop = DesktopService(Settings(profile_dir=tmp_path), db)
    try:
        yield desktop
    finally:
        desktop.close()
        db.close()


def test_settings_persist_without_credentials(service):
    service.configure({"local_model": "custom", "microphone_enabled": True})
    reopened = DesktopService(service.base, service.store.db)
    try:
        assert reopened.settings.microphone_enabled
        assert reopened.chat.router.settings.local_model == "custom"
        with pytest.raises(AIError):
            reopened.configure({"openai_api_key": "private"})
        with pytest.raises(AIError):
            reopened.configure({"wake_threshold": 9})
        assert reopened.settings.wake_threshold == 0.5
    finally:
        reopened.close()


def test_saved_memory_lifecycle(service):
    with pytest.raises(AIError):
        service.save_chat()
    service.chat.messages.extend([Message("user", "hello"), Message("assistant", "world")])
    service.save_chat()
    identifier = service.chat.session_id
    assert service.store.saved() == [identifier]
    assert service.store.history(identifier)[1] == service.chat.messages
    service.forget(identifier)
    assert not service.store.saved()
    assert service.chat.session_id is None


def test_cloud_preview_and_cancel():
    jobs = DesktopJobs()
    result = []
    thread = Thread(
        target=lambda: result.append(jobs.approval("model", (Message("user", "test"),), 2))
    )
    thread.start()
    kind, decision = jobs.events.get(timeout=2)
    assert kind == "approval" and decision.cents == 2
    assert not decision.allowed
    jobs.cancel.set()
    thread.join(2)
    assert result == [False]
    jobs.executor.shutdown()


def test_stream_stop_and_mutual_exclusion(service, monkeypatch):
    delivered = []

    def stream(*args, **kwargs):
        try:
            yield "first"
            service.jobs.cancel.set()
            yield "second"
        finally:
            delivered.append("closed")

    monkeypatch.setattr(service.chat, "stream", stream)
    service.jobs.start("chat", lambda: service.reply("test", False))
    service.jobs.future.result(timeout=2)
    assert delivered == ["closed"]
    assert service.jobs.events.get_nowait() == ("delta", "first")
    assert service.jobs.events.get_nowait() == ("done", ("chat", "Stopped"))
    service.jobs.start("hold", lambda: service.jobs.cancel.wait(2))
    with pytest.raises(AIError):
        service.jobs.start("duplicate", lambda: None)
    service.jobs.cancel.set()


def test_microphone_requires_permission(service):
    service.jobs.start("capture", lambda: service.capture(False))
    service.jobs.future.result(timeout=2)
    assert service.jobs.events.get_nowait()[0] == "error"
    assert service.jobs.events.get_nowait() == ("done", ("capture", "Failed"))


def test_desktop_window(service, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from ui.desktop import PAGES, Window

    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(service.local, "models", lambda: ["installed:test"])
    window = Window(service)
    try:
        service.jobs.future.result(timeout=3)
        window.poll()
        assert window.nav.count() == len(PAGES) == 11
        window.nav.setCurrentRow(6)
        window.automation.selector.setCurrentText("system.info")
        window.automation.execute()
        service.jobs.future.result(timeout=3)
        window.poll()
        output = window.automation.output.toPlainText()
        if os.name == "nt":
            assert '"system": "Windows"' in output
            expected_event = "completed"
        else:
            assert "requires a standard Windows user" in output
            expected_event = "denied"
        window.nav.setCurrentRow(7)
        service.jobs.future.result(timeout=3)
        window.poll()
        assert f"system.info   {expected_event}" in window.audit.toPlainText().splitlines()[0]
        assert window.model_list.item(0).text() == "installed:test"
        window.nav.setCurrentRow(1)
        assert window.stack.currentIndex() == 1
        monkeypatch.setattr(
            service.chat, "stream", lambda *a, **k: (v for v in ("hello", " world"))
        )
        window.prompt.setText("hey")
        window.send()
        service.jobs.future.result(timeout=3)
        window.poll()
        assert window.reply == "hello world"
        window.copy()
        assert qt.clipboard().text() == window.reply
        panel = window.memory_panel
        panel.kind.setCurrentText("preference")
        panel.title.setText("Replies")
        panel.body.setPlainText("Use bullet points")
        panel.save()
        service.jobs.future.result(timeout=3)
        window.poll()
        assert panel.listing.count() == 1
        panel.listing.setCurrentRow(0)
        panel.body.setPlainText("Use numbered lists")
        panel.save()
        service.jobs.future.result(timeout=3)
        window.poll()
        assert service.chat.recall.store.records("")[0].body == "Use numbered lists"
        panel.listing.setCurrentRow(0)
        assert "Revision 2" in panel.meta.text()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
        panel.delete()
        service.jobs.future.result(timeout=3)
        window.poll()
        assert panel.listing.count() == 0
        assert service.chat.recall.context("numbered lists", "") == ""
    finally:
        window.close()


def test_desktop_reflows_without_losing_navigation_draft_or_measurements(service, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from app.desktop import EDITABLE
    from ui import desktop

    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(service.local, "models", lambda: ["installed:test"])
    appearance = False, True
    monkeypatch.setattr(desktop, "windows_appearance", lambda: appearance)
    window = desktop.Window(service)
    try:
        window.show()
        qt.processEvents()
        service.jobs.future.result(timeout=3)
        window.poll()
        assert window.rail.isVisible() and not window.page_picker.isVisible()
        assert set(window.preferences.fields) == set(EDITABLE)
        assert all(field.accessibleName() for field in window.preferences.fields.values())

        window.show_system_sample(desktop.SystemSample(17.0, 42.0, 6.7, 16.0, 3.0, 108.0))
        assert [meter.value() for _, meter in window.load_meters] == [17, 42]
        assert "108 MiB resident" in window.metrics.text()
        window.show_system_sample(None)
        assert all(meter.isHidden() for _, meter in window.load_meters)
        assert window.load_status.text() == "Measurements unavailable"
        assert not window.wave.timer.isActive()

        window.go_to("AI Conversation")
        assert window._fading_page is window.stack.currentWidget()
        window.prompt.setText("Keep this draft")
        assert window.focusWidget() is window.prompt
        QTest.keyClick(window.prompt, Qt.Key.Key_Tab)
        assert window.focusWidget() is window.chat_buttons[0]
        deadline = monotonic() + 2
        while window._fading_page is not None and monotonic() < deadline:
            QTest.qWait(20)
        assert window._fading_page is None

        window.nav.setFocus()
        window.resize(740, 540)
        qt.processEvents()
        assert window.rail.isHidden() and window.page_picker.isVisible()
        assert window.focusWidget() is window.page_picker
        assert window.page_picker.currentIndex() == window.nav.currentRow() == 1
        assert window.stack.currentWidget().verticalScrollBar().maximum() == 0
        assert (
            window.chat_actions.getItemPosition(
                window.chat_actions.indexOf(window.chat_buttons[-1])
            )[0]
            == 1
        )

        appearance = True, False
        window.page_picker.setCurrentIndex(desktop.PAGES.index("Settings"))
        assert window.stack.currentIndex() == desktop.PAGES.index("Settings")
        assert window._fading_page is None
        assert window.styleSheet() == ""
        window.page_picker.setCurrentIndex(desktop.PAGES.index("AI Conversation"))
        assert window.prompt.text() == "Keep this draft"

        appearance = False, False
        window.page_picker.setCurrentIndex(0)
        window.resize(1160, 760)
        qt.processEvents()
        assert window.rail.isVisible() and window.page_picker.isHidden()
        assert window.nav.currentRow() == window.stack.currentIndex() == 0
        assert (
            window.chat_actions.getItemPosition(
                window.chat_actions.indexOf(window.chat_buttons[-1])
            )[0]
            == 0
        )

        changes = []
        window.chatlog.textChanged.connect(lambda: changes.append(window.chatlog.toPlainText()))
        window.active = "Generate reply"
        window.jobs.emit("delta", "First")
        window.jobs.emit("delta", " second")
        window.jobs.emit("error", "Generation failed")
        window.jobs.emit("done", ("Generate reply", "Failed"))
        window.poll()
        assert changes == ["First second", "First second\nGeneration failed"]
    finally:
        window.close()


@pytest.mark.parametrize("speak_enabled", [True, False])
def test_desktop_command_feedback(service, monkeypatch, speak_enabled):
    spoken = []
    monkeypatch.setattr(service, "command", lambda prompt: "Dialer opened.")
    monkeypatch.setattr(
        service,
        "settings",
        service.settings.model_copy(update={"speak_command_results": speak_enabled}),
    )
    monkeypatch.setattr(service, "speak", lambda text, language: spoken.append((text, language)))
    service.reply("call Mom", False)
    assert service.jobs.events.get_nowait() == ("delta", "Dialer opened.")
    assert service.jobs.events.get_nowait() == ("command_notice", "Dialer opened.")
    assert spoken == ([("Dialer opened.", "en")] if speak_enabled else [])


def test_local_voice_chat_routes_screen_and_followup(service, monkeypatch):
    service.settings = service.settings.model_copy(update={"microphone_enabled": True})
    turns = iter([("read my screen", "en"), ("open notepad", "en"), ("end voice chat", "en")])
    monkeypatch.setattr(service, "listen", lambda **kwargs: next(turns))
    calls = []
    monkeypatch.setattr(
        service, "command", lambda prompt: calls.append(prompt) or "Opened Notepad."
    )
    spoken = []
    monkeypatch.setattr(service, "speak", lambda answer, language: spoken.append(answer))
    service.local_voice_chat(lambda prompt: "Visible text" if prompt == "read my screen" else None)
    assert calls == ["open notepad"]
    assert spoken == ["Visible text", "Opened Notepad."]


def test_wake_word_interrupts_playback_without_cancelling_chat(service, monkeypatch):
    import sys
    from types import SimpleNamespace

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace())

    def capture(self, finish, cancel, seconds, status, trigger):
        trigger(b"wake")

    monkeypatch.setattr("app.desktop.Microphone.capture", capture)
    stops = []
    monkeypatch.setattr(service, "speak", lambda text, lang, stop: stops.append(stop.wait(1)))
    service.play_voice_reply("reply", "en", lambda frame: frame == b"wake")
    assert stops == [True]
    assert not service.jobs.cancel.is_set()
