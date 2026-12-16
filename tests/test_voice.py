import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from ai.conversation import Conversation
from ai.providers import Ollama
from ai.router import ModelRouter
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database
from voice.audio import FRAMES, Microphone, VoiceError
from voice.recognition import Recognizer
from voice.session import VoiceSession
from voice.synthesis import Speaker
from voice.wake import wake_detector


def test_wake_threshold_and_local_model(tmp_path, monkeypatch):
    path = tmp_path / "hey_jarvis.onnx"
    path.touch()
    factory = MagicMock()
    factory.return_value.predict.side_effect = [{"hey_jarvis": 0.2}, {"hey_jarvis": 0.8}]
    monkeypatch.setitem(sys.modules, "openwakeword.model", SimpleNamespace(Model=factory))
    detect = wake_detector(path, 0.7)
    assert not detect(bytes(FRAMES * 2))
    assert detect(bytes(FRAMES * 2))
    factory.assert_called_once_with(wakeword_models=[str(path)], inference_framework="onnx")


def test_complete_wake_conversation(tmp_path):
    db = Database(tmp_path / "conversation.sqlite3")
    db.open()
    audio = MagicMock()
    first = b"\x01\x00" * FRAMES
    spoken = b"\x01\x20" * FRAMES
    incoming = audio.RawInputStream.return_value.__enter__.return_value
    outgoing = audio.RawOutputStream.return_value.__enter__.return_value
    incoming.read.side_effect = [(first, False), (spoken, False)] + [
        (bytes(FRAMES * 2), False)
    ] * 13
    outgoing.write.return_value = False
    detector = MagicMock(return_value=True)
    asr = Recognizer(None, "hi")
    asr.model = MagicMock()
    asr.model.transcribe.return_value = (
        [SimpleNamespace(text="नमस्ते")],
        SimpleNamespace(language="hi"),
    )
    speaker = Speaker(audio, None, {})
    piper = MagicMock()
    piper.synthesize.return_value = [
        SimpleNamespace(sample_rate=22050, sample_channels=1, audio_int16_bytes=bytes(160))
    ]
    speaker.voices["hi"] = piper

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "test", "details": {"format": "gguf"}}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(
                200, json={"capabilities": ["completion"], "details": {"format": "gguf"}}
            )
        assert request.url.path == "/api/chat"
        return httpx.Response(200, text='{"message":{"content":"नमस्कार"},"done":true}\n')

    events = []
    try:
        with httpx.Client(
            base_url="http://localhost", transport=httpx.MockTransport(respond)
        ) as client:
            conversation = Conversation(
                ModelRouter(Settings(local_model="test"), Ollama(client), None), Conversations(db)
            )
            session = VoiceSession(
                Microphone(audio, None, True), asr, speaker, conversation, 5, events.append
            )
            session.start(lambda: detector)
            session.worker.join(5)
            assert not session.worker.is_alive()
            assert [m.content for m in conversation.messages[1:]] == ["नमस्ते", "नमस्कार"]
            assert events.index("Microphone OFF") < events.index("Speaking (microphone OFF)")
            assert session.state == "Idle (microphone OFF)"
            detector.assert_called_once_with(first)
            piper.synthesize.assert_called_once_with("नमस्कार")
            outgoing.write.assert_called_once_with(bytes(160))
    finally:
        db.close()


def test_unavailable_mic_returns_to_idle():
    audio = MagicMock()
    audio.RawInputStream.side_effect = OSError("unavailable")
    events = []
    session = VoiceSession(
        Microphone(audio, None, True), MagicMock(), MagicMock(), MagicMock(), 1, events.append
    )
    session.start()
    session.worker.join(2)
    assert any("OSError" in message for message in events)
    assert session.state == "Idle (microphone OFF)"
    session.asr.transcribe.assert_not_called()


def test_interrupt_playback():
    audio = MagicMock()
    cancel = Event()
    output = audio.RawOutputStream.return_value.__enter__.return_value
    output.write.side_effect = lambda _: cancel.set()
    speaker = Speaker(audio, 3, {})
    voice = MagicMock()
    voice.synthesize.return_value = [
        MagicMock(sample_rate=16000, sample_channels=1, audio_int16_bytes=bytes(32000))
    ]
    speaker.voices["en"] = voice
    speaker.speak("hello", "en", cancel)
    output.write.assert_called_once()
    output.abort.assert_called_once()


@pytest.mark.parametrize("language,text", [("en", "Hello"), ("hi", "नमस्कार")])
def test_recognition(language, text):
    recognizer = Recognizer(None, language)
    recognizer.model = MagicMock()
    segment = MagicMock(text=text)
    recognizer.model.transcribe.return_value = ([segment], MagicMock(language=language))
    pcm = b"\x00\x80\xff\x7f\x00\x00"
    assert recognizer.transcribe(pcm) == (text, language)
    assert recognizer.model.transcribe.call_args.kwargs["language"] == language
    samples = recognizer.model.transcribe.call_args.args[0]
    assert samples.dtype.name == "float32"
    assert samples.tolist() == [-1.0, 32767 / 32768, 0.0]


def test_push_to_talk_and_device_selection():
    audio = MagicMock()
    audio.RawInputStream.return_value.__enter__.return_value.read.return_value = (
        bytes(FRAMES * 2),
        False,
    )
    result = Microphone(audio, 2, True).capture(Event(), Event(), 1, lambda _: None)
    assert 32000 <= len(result) < 32000 + FRAMES * 2
    assert audio.RawInputStream.call_args.kwargs["device"] == 2
    audio.RawInputStream.return_value.__exit__.assert_called_once()


def test_disabled_microphone():
    audio = MagicMock()
    with pytest.raises(VoiceError, match="disabled"):
        Microphone(audio, None, False).capture(Event(), Event(), 1, print)
    audio.RawInputStream.assert_not_called()


def test_microphone_reports_off_after_read_error():
    audio = MagicMock()
    stream = audio.RawInputStream.return_value
    stream.__enter__.return_value.read.side_effect = OSError("Device disconnected")
    states = []

    with pytest.raises(OSError, match="Device disconnected"):
        Microphone(audio, None, True).capture(Event(), Event(), 1, states.append)

    assert states == ["Microphone ON: listening", "Closing microphone", "Microphone OFF"]
    stream.__exit__.assert_called_once()
