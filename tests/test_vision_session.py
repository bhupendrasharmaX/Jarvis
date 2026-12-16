import os
import sys
from io import BytesIO
from unittest.mock import MagicMock

import pytest

from ai.providers import AIError
from config.settings import Settings
from vision import imaging, providers
from vision.session import VisionSession


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(imaging, "normalize", lambda data: data)
    return VisionSession(MagicMock())


def cloud_settings():
    return Settings(
        local_only=False,
        cloud_enabled=True,
        vision_cloud_model="example-model",
        openai_api_key="example-only",
        cloud_daily_cents=100,
        cloud_rate_cents=100,
    )


def test_capture_requires_fresh_permission_and_clearing_invalidates_frame(session, monkeypatch):
    camera = MagicMock(return_value=b"pixels")
    screen = MagicMock(return_value=b"screen")
    monkeypatch.setattr(imaging, "capture_camera", camera)
    for decision in (None, False, "yes"):
        with pytest.raises(AIError):
            session.capture_camera(1, lambda d=decision: d)
        with pytest.raises(AIError):
            session.capture_screen(lambda d=decision: d, screen)
    camera.assert_not_called()
    screen.assert_not_called()
    frame = session.capture_camera(1, lambda: True)
    camera.assert_called_once_with(1)
    assert session.current is frame and frame.png == b"pixels"
    with pytest.raises(AIError):
        session.capture_camera(1, lambda: False)
    assert camera.call_count == 1
    session.clear()
    with pytest.raises(AIError, match="Preview changed"):
        session.analyze(frame, "ocr", "", Settings())


def test_clear_during_capture_discards_inflight_image(session):
    def capture():
        session.clear()
        return b"stale"

    with pytest.raises(AIError, match="cancelled"):
        session.capture_screen(lambda: True, capture)
    assert session.current is None


def test_desktop_decoder_removes_metadata_and_hidden_pixels(monkeypatch):
    pytest.importorskip("PySide6.QtGui")
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage

    image = QImage(2, 2, QImage.Format.Format_ARGB32)
    image.fill(QColor(12, 34, 56, 0))
    image.setText("Comment", "private annotation")
    encoded = QBuffer()
    encoded.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(encoded, "PNG")
    monkeypatch.setitem(sys.modules, "PIL", None)
    result = QImage.fromData(imaging.normalize(bytes(encoded.data())), "PNG")
    assert result.pixelColor(0, 0) == QColor("white")
    assert "Comment" not in result.textKeys()


def test_cloud_transfer_requires_current_frame_consent_and_budget(session, monkeypatch):
    send = MagicMock(return_value="answer")
    monkeypatch.setattr(providers, "answer_cloud", send)
    frame = session.open_image(b"first")
    approve = MagicMock(return_value=True)
    with pytest.raises(AIError, match="disabled"):
        session.analyze(frame, "cloud", "Question?", Settings(), approve)
    approve.assert_not_called()
    settings = cloud_settings()
    with pytest.raises(AIError, match="approval"):
        session.analyze(frame, "cloud", "Question?", settings, lambda *_: False)

    def replace(*_):
        session.open_image(b"new")
        return True

    with pytest.raises(AIError, match="changed"):
        session.analyze(frame, "cloud", "Question?", settings, replace)
    session._reserve.assert_not_called()
    send.assert_not_called()
    current = session.current
    assert session.analyze(current, "cloud", "Question?", settings, approve) == "answer"
    approve.assert_called_once_with("example-model", 2)
    session._reserve.assert_called_once_with(2, 100)
    send.assert_called_once_with(settings, b"new", "Question?")
    with pytest.raises(AIError, match="approval"):
        session.analyze(current, "cloud", "Different question?", settings)
    session._reserve.side_effect = AIError("Daily cloud budget exhausted.")
    with pytest.raises(AIError, match="budget"):
        session.analyze(current, "cloud", "Question?", settings, approve)
    assert send.call_count == 1


def test_local_analysis_never_falls_back_to_cloud(session, monkeypatch):
    local = MagicMock(side_effect=AIError("Model unavailable"))
    cloud = MagicMock()
    monkeypatch.setattr(providers, "answer_local", local)
    monkeypatch.setattr(providers, "answer_cloud", cloud)
    frame = session.open_image(b"image")
    with pytest.raises(AIError, match="unavailable"):
        session.analyze(frame, "local", "What is visible?", cloud_settings())
    cloud.assert_not_called()
    session._reserve.assert_not_called()


@pytest.mark.skipif(
    os.name != "nt" or os.getenv("JARVIS_TEST_WINDOWS_OCR") != "1",
    reason="Requires an installed Windows OCR language pack",
)
def test_native_screen_error_on_sample_image(monkeypatch):
    from PIL import Image, ImageDraw, ImageFont

    def unavailable():
        raise AIError("Tesseract unavailable")

    monkeypatch.setattr(imaging, "_tesseract", unavailable)
    sample = Image.new("RGB", (900, 140), "white")
    ImageDraw.Draw(sample).text(
        (20, 30), "Error: Access denied", font=ImageFont.truetype("arial.ttf", 48), fill="black"
    )
    data = BytesIO()
    sample.save(data, format="PNG")
    vision = VisionSession(MagicMock())
    frame = vision.capture_screen(lambda: True, data.getvalue)
    assert "access denied" in vision.analyze(frame, "ocr", "", Settings()).casefold()
    answer = vision.analyze(frame, "error", "", Settings())
    assert "permission" in answer and "account" in answer
