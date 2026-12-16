import json
from threading import Event
from types import SimpleNamespace

import pytest

from agents.commands import (
    Commands,
    Intent,
    describe,
    is_yes,
    looks_like_command,
    parse,
    question,
    read_suggestion,
)
from automation.android import Android
from database.store import Database
from tools.registry import Action as ToolAction
from tools.registry import Arguments, Permission, Registry, Tool


@pytest.mark.parametrize(
    ("text", "tool", "arguments"),
    [
        ("Jarvis, open WhatsApp on my phone", "phone.open_app", {"app": "whatsapp"}),
        ("please open the youtube app on mobile", "phone.open_app", {"app": "youtube"}),
        ("phone pe whatsapp kholo", "phone.open_app", {"app": "whatsapp"}),
        ("instagram khol do phone pe", "phone.open_app", {"app": "instagram"}),
        ("phone volume up", "phone.key", {"key": "volume_up"}),
        ("turn up the volume on my phone", "phone.key", {"key": "volume_up"}),
        ("phone ki awaaz kam karo", "phone.key", {"key": "volume_down"}),
        ("pause music on my phone", "phone.key", {"key": "play_pause"}),
        ("next song on phone", "phone.key", {"key": "next"}),
        ("lock my phone", "phone.key", {"key": "sleep"}),
        ("phone ki battery kitni hai", "phone.info", {}),
        ("What's my phone battery?", "phone.info", {}),
        ("take a screenshot of my phone", "phone.screenshot", {}),
        ("read my notifications", "phone.notifications", {}),
        ("show my phone apps", "phone.apps", {}),
        ("is my phone connected", "phone.devices", {}),
        ("call +91 98765 43210", "phone.dial", {"number": "+919876543210"}),
        ("type Hello World on my phone", "phone.type", {"text": "Hello World"}),
        (
            "open https://YouTube.com/Watch on my phone",
            "phone.open_url",
            {"url": "https://YouTube.com/Watch"},
        ),
        (
            "connect to my phone at 192.168.1.20:41234",
            "phone.connect",
            {"host": "192.168.1.20", "port": 41234},
        ),
        ("scroll down on my phone", "phone.swipe", {"x1": 540, "y1": 1800, "x2": 540, "y2": 600}),
        ("tap 100, 200 on my phone", "phone.tap", {"x": 100, "y": 200}),
        ("open notepad", "apps.launch", {"app": "notepad"}),
        ("system info", "system.info", {}),
        ("what's running", "process.list", {}),
        ("what's on my clipboard", "clipboard.read", {}),
        ("who am i", "terminal.run", {"command": "identity"}),
    ],
)
def test_phrases(text, tool, arguments):
    assert parse(text) == Intent(tool, arguments)


@pytest.mark.parametrize(
    "text",
    [
        "how are you",
        "tell me about whatsapp",
        "what is the type of this error",
        "open the pod bay doors",
        "explain how phones work",
        "",
        "x" * 700,
    ],
)
def test_conversation_is_not_a_command(text):
    assert parse(text) is None


def test_command_detection_for_model_fallback():
    assert looks_like_command("open chrome")
    assert not looks_like_command("what is the capital of France")


def test_suggestions_are_limited_to_the_allowlist():
    catalog = {
        "phone.open_app": {"permission": "APPROVAL REQUIRED"},
        "files.delete": {"permission": "APPROVAL REQUIRED"},
    }
    good = json.dumps({"tool": "phone.open_app", "arguments": {"app": "chrome"}})
    assert read_suggestion(good, catalog) == Intent("phone.open_app", {"app": "chrome"}, "model")
    assert read_suggestion(json.dumps({"tool": "files.delete"}), catalog) is None
    assert read_suggestion(json.dumps({"tool": "none"}), catalog) is None
    assert read_suggestion("not json", catalog) is None
    assert read_suggestion(json.dumps(["phone.open_app"]), catalog) is None


@pytest.fixture
def jarvis(tmp_path):
    adb = tmp_path / "adb"
    adb.write_text("")
    settings = SimpleNamespace(
        phone_enabled=True, adb_path=adb, phone_serial=None, profile_dir=tmp_path
    )
    calls = []

    def fake_adb(argv, run, limit):
        calls.append(argv[-1])
        if argv[-1].startswith("pm path"):
            return b"package:/base.apk"
        return b""

    db = Database(tmp_path / "db.sqlite3")
    db.open()
    approvals = []
    state = {"allow": True}

    def approve(tool, preview, run):
        approvals.append(question(tool.name, preview))
        return state["allow"]

    def system(p, r, s):
        return ToolAction({}, lambda: {"system": "Windows", "release": "11", "machine": "AMD64"})

    catalog = Android(lambda: settings, fake_adb).catalog() + (
        Tool("system.info", "Windows release.", Arguments, Permission.SAFE, system),
    )
    registry = Registry(db, catalog, approve, lambda: None)
    yield SimpleNamespace(
        commands=Commands(registry), calls=calls, approvals=approvals, state=state
    )
    db.close()


def test_command_runs_after_approval(jarvis):
    reply = jarvis.commands.handle("open WhatsApp on my phone", Event())
    assert reply == "Opened Whatsapp on your phone."
    assert jarvis.approvals == ["Shall I open Whatsapp on your phone?"]
    assert jarvis.calls[-1].startswith("monkey -p 'com.whatsapp'")


def test_denied_command_does_nothing(jarvis):
    jarvis.state["allow"] = False
    assert jarvis.commands.handle("phone volume up", Event()) == "Okay, I won't do that."
    assert jarvis.calls == []


def test_safe_command_needs_no_approval(jarvis):
    assert jarvis.commands.handle("system info", Event()) == (
        "This computer runs Windows 11 (AMD64)."
    )
    assert jarvis.approvals == []


def test_chat_falls_through(jarvis):
    def suggest(system, prompt):
        raise AssertionError("Questions must not reach the model suggester.")

    assert jarvis.commands.handle("what is the capital of France", Event(), suggest) is None


def test_model_suggestion_is_used_and_approved(jarvis):
    prompts = []

    def suggest(system, prompt):
        prompts.append((system, prompt))
        return json.dumps({"tool": "phone.open_app", "arguments": {"app": "com.android.chrome"}})

    reply = jarvis.commands.handle("fire up the browser on my android", Event(), suggest)
    assert reply == "Opened com.android.chrome on your phone."
    assert "phone.open_app" in prompts[0][0] and "files." not in prompts[0][0]
    assert jarvis.approvals == ["Shall I open Chrome on your phone?"]


def test_invalid_model_suggestion_becomes_chat(jarvis):
    def suggest(system, prompt):
        return json.dumps({"tool": "phone.key", "arguments": {"key": "self_destruct"}})

    assert jarvis.commands.handle("press the red button", Event(), suggest) is None
    assert jarvis.calls == []


def test_model_failure_becomes_chat(jarvis):
    def suggest(system, prompt):
        raise RuntimeError("Ollama offline")

    assert jarvis.commands.handle("open chrome", Event(), suggest) is None


def test_errors_are_reported(jarvis):
    reply = jarvis.commands.handle("open com.example.none on my phone", Event())
    assert reply == "Opened com.example.none on your phone."  # fake adb reports it installed
    reply = jarvis.commands.handle("open bad;name on my phone", Event())
    assert reply.startswith("Unknown app.")


def test_descriptions():
    info = {
        "manufacturer": "samsung",
        "model": "SM-A525F",
        "android": "14",
        "battery_percent": 64,
        "charging": True,
    }
    assert describe(Intent("phone.info"), info) == (
        "Your Samsung SM-A525F is on Android 14, battery 64% and charging."
    )
    notifications = [{"app": "com.whatsapp", "title": "Mom", "text": "Call me"}]
    assert describe(Intent("phone.notifications"), notifications) == (
        "You have 1 notifications. Whatsapp: Mom — Call me."
    )
    assert describe(Intent("phone.notifications"), []) == "You have no notifications on your phone."
    assert describe(Intent("phone.devices"), []) == "No phone is connected."


@pytest.mark.parametrize(
    ("answer", "allowed"),
    [
        ("Yes.", True),
        ("yeah go ahead", True),
        ("Haan kar do", True),
        ("हाँ", True),
        ("No.", False),
        ("nahi", False),
        ("yes, no, wait", False),
        ("", False),
        ("what?", False),
    ],
)
def test_spoken_approval(answer, allowed):
    assert is_yes(answer) is allowed


def test_voice_session_runs_commands_and_speaks():
    from voice.session import VoiceSession

    spoken = []
    shown = []
    mic = SimpleNamespace(enabled=True, capture=lambda *a, **k: b"pcm")
    asr = SimpleNamespace(transcribe=lambda pcm: ("phone volume up", "en"))
    speaker = SimpleNamespace(speak=lambda text, language, cancel: spoken.append(text))

    def conversation_stream(*args, **kwargs):
        raise AssertionError("Commands must not reach the conversation.")

    session = VoiceSession(
        mic,
        asr,
        speaker,
        SimpleNamespace(stream=conversation_stream),
        5,
        shown.append,
        lambda text: "Volume up on your phone." if "volume" in text else None,
    )
    session.start()
    session.worker.join(5)
    assert spoken == ["Volume up on your phone."]
    assert "JARVIS: Volume up on your phone." in shown


def test_voice_confirmation_listens_for_yes():
    from voice.session import VoiceSession

    spoken = []
    mic = SimpleNamespace(enabled=True, capture=lambda *a, **k: b"pcm")
    asr = SimpleNamespace(transcribe=lambda pcm: ("haan", "hi"))
    speaker = SimpleNamespace(speak=lambda text, language, cancel: spoken.append(text))
    session = VoiceSession(mic, asr, speaker, None, 5, lambda _: None)
    assert session.confirm("Shall I open Whatsapp on your phone?") is True
    assert spoken == ["Shall I open Whatsapp on your phone?"]


def test_ollama_choose_requests_local_json():
    import httpx

    from agents.commands import local_suggester
    from ai.providers import Ollama

    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append((request.url.path, body))
        if request.url.path == "/api/show":
            return httpx.Response(
                200, json={"details": {"format": "gguf"}, "capabilities": ["completion"]}
            )
        return httpx.Response(200, json={"message": {"content": '{"tool": "none"}'}})

    with httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handler)) as client:
        suggest = local_suggester(Ollama(client), "llama3.2:3b")
        assert suggest("system text", "open chrome") == '{"tool": "none"}'
    chat = seen[-1][1]
    assert seen[-1][0] == "/api/chat"
    assert chat["format"] == "json" and chat["stream"] is False
    assert chat["options"]["temperature"] == 0
    assert chat["messages"][1] == {"role": "user", "content": "open chrome"}
