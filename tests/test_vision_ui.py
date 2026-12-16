import os
from threading import current_thread, main_thread
from time import monotonic

import pytest

from app.desktop import DesktopService
from config.settings import Settings
from database.store import Database


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QApplication

    from ui.desktop import Window

    qt = QApplication.instance() or QApplication([])
    image = QImage(64, 32, QImage.Format.Format_RGB32)
    image.fill(QColor("teal"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    png = bytes(buffer.data())
    db = Database(tmp_path / "vision.sqlite3")
    db.open()
    settings = Settings(
        profile_dir=tmp_path,
        local_only=False,
        cloud_enabled=True,
        vision_cloud_model="review-model",
        openai_api_key="sample",
        cloud_rate_cents=100,
        cloud_daily_cents=100,
    )
    service = DesktopService(settings, db)
    monkeypatch.setattr(service.local, "models", lambda: [])
    monkeypatch.setattr("vision.imaging.normalize", lambda value: value)
    window = Window(service)
    try:
        service.jobs.future.result(timeout=3)
        window.poll()
        yield window, png
    finally:
        service.jobs.cancel.set()
        service.close()
        window.poll()
        window.close()
        qt.processEvents()
        db.close()


def finish(window):
    deadline = monotonic() + 5
    while not window.jobs.future.done() and monotonic() < deadline:
        window.poll()
        window.jobs.cancel.wait(0.01)
    window.jobs.future.result(timeout=1)
    window.poll()


def test_screen_error_chat_route_and_capture_denial(desktop, monkeypatch):
    window, png = desktop
    panel = window.vision
    monkeypatch.setattr(panel, "screen_delay", 0)
    calls = []

    def grab(_):
        assert current_thread() is main_thread()
        assert "armed" in panel.indicator.text()
        calls.append("capture")
        return png

    monkeypatch.setattr(panel, "grab", grab)
    monkeypatch.setattr(panel, "confirm", lambda *_: False)
    window.prompt.setText("Jarvis, explain the error on my screen.")
    window.send()
    finish(window)
    assert window.nav.currentItem().text() == "Visual Intelligence"
    assert not calls and panel.service.current is None
    monkeypatch.setattr(panel, "confirm", lambda *_: True)
    monkeypatch.setattr("vision.imaging.extract_text", lambda _: "FileNotFoundError")
    panel.screen(explain=True)
    finish(window)
    assert calls == ["capture"] and panel.service.current.png == png
    assert not panel.preview.pixmap().isNull()
    assert "file" in panel.result.toPlainText().lower()
    assert not window.chatlog.toPlainText()


def test_single_camera_capture_and_cloud_review(desktop, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox

    window, png = desktop
    panel = window.vision
    captures = []
    reviews = []
    sends = []

    def camera(index):
        assert current_thread() is not main_thread()
        captures.append(index)
        return png

    def review(box):
        assert current_thread() is main_thread()
        assert box.defaultButton() == box.button(QMessageBox.StandardButton.No)
        assert box.textFormat() == Qt.TextFormat.PlainText
        reviews.append((box.text(), not box.iconPixmap().isNull()))
        if len(reviews) in (1, 3):
            return QMessageBox.StandardButton.No
        return QMessageBox.StandardButton.Yes

    def cloud(settings, frame, question):
        sends.append((frame, question))
        return "A teal test image."

    monkeypatch.setattr(QMessageBox, "exec", review)
    monkeypatch.setattr("vision.imaging.capture_camera", camera)
    monkeypatch.setattr("vision.providers.answer_cloud", cloud)
    panel.device.setValue(2)
    panel.camera()
    finish(window)
    assert not captures
    panel.camera()
    finish(window)
    assert captures == [2]
    panel.mode.setCurrentIndex(panel.mode.findData("cloud"))
    panel.question.setText("What color?")
    panel.analyze()
    finish(window)
    assert not sends and reviews[-1][1]
    assert "review-model" in reviews[-1][0] and "What color?" in reviews[-1][0]
    panel.analyze()
    finish(window)
    assert sends == [(png, "What color?")]
    assert panel.result.toPlainText() == "A teal test image."
    panel.clear()
    assert panel.service.current is None and not panel.result.toPlainText()


def test_cancel_armed_screenshot_before_grab(desktop, monkeypatch):
    window, _ = desktop
    panel = window.vision
    monkeypatch.setattr(panel, "screen_delay", 30)
    monkeypatch.setattr(panel, "confirm", lambda *_: True)
    monkeypatch.setattr(panel, "grab", lambda *_: pytest.fail("Cancelled capture ran"))
    panel.screen()
    deadline = monotonic() + 3
    while "armed" not in panel.indicator.text() and monotonic() < deadline:
        window.poll()
        window.jobs.cancel.wait(0.01)
    assert "armed" in panel.indicator.text()
    window.stop()
    finish(window)
    assert panel.service.current is None and panel.indicator.text() == "Capture idle"


def test_opened_image_preview_and_stale_result(desktop, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QFileDialog

    window, png = desktop
    panel = window.vision
    sample = tmp_path / "sample.png"
    sample.write_bytes(png)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(sample), "PNG"))
    panel.open_file()
    finish(window)
    old = panel.service.current
    assert old.png == png and not panel.preview.pixmap().isNull()
    panel.clear()
    panel.receive("vision_result", (old, "Old result"))
    assert not panel.result.toPlainText()


def test_chat_screen_question_uses_local_vision_with_consent(desktop, monkeypatch):
    window, png = desktop
    panel = window.vision
    panel.screen_delay = 0
    monkeypatch.setattr(panel, "confirm", lambda *_: True)
    monkeypatch.setattr(panel, "grab", lambda _: png)
    monkeypatch.setattr("vision.providers.answer_local", lambda settings, image, prompt: "Blue.")
    window.prompt.setText("What color is on my screen?")
    window.send()
    finish(window)
    assert window.reply == "Blue."
    assert "Blue." in window.chatlog.toPlainText()
