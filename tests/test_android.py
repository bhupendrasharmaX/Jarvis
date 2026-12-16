from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest

from automation import android
from automation.android import Android, input_text, parse_notifications, private_host, quote
from database.store import Database
from tools.registry import Denied, Registry, Run, ToolError


class FakeAdb:
    def __init__(self, replies=None):
        self.calls = []
        self.replies = replies or {}

    def __call__(self, argv, run, limit):
        run.check()
        self.calls.append(argv)
        key = " ".join(argv[1:])
        for prefix, reply in self.replies.items():
            if key.startswith(prefix):
                return reply
        return b""


@pytest.fixture
def phone(tmp_path, monkeypatch):
    adb = tmp_path / "adb"
    adb.write_text("")
    settings = SimpleNamespace(
        phone_enabled=True, adb_path=adb, phone_serial=None, profile_dir=tmp_path
    )
    fake = FakeAdb()
    db = Database(tmp_path / "db.sqlite3")
    db.open()
    approvals = []

    def approve(tool, preview, run):
        approvals.append((tool.name, preview))
        return True

    device = Android(lambda: settings, fake)
    registry = Registry(db, device.catalog(), approve, lambda: None)
    yield SimpleNamespace(
        registry=registry, adb=fake, settings=settings, approvals=approvals, db=db
    )
    db.close()


def call(phone, tool, **arguments):
    return phone.registry.dispatch(tool, arguments, Event())


def test_disabled_by_default(phone):
    phone.settings.phone_enabled = False
    with pytest.raises(Denied):
        call(phone, "phone.info")


def test_missing_adb_is_reported(phone, monkeypatch):
    phone.settings.adb_path = None
    monkeypatch.setattr(android, "find_adb", lambda configured=None: None)
    with pytest.raises(ToolError, match="adb was not found"):
        call(phone, "phone.info")


def test_devices_listing(phone):
    phone.adb.replies["devices"] = (
        b"List of devices attached\nR58N123 device usb:1-1 product:x model:Pixel_7 device:y\n\n"
    )
    assert call(phone, "phone.devices") == [
        {"serial": "R58N123", "state": "device", "model": "Pixel_7"}
    ]


def test_info_reads_battery(phone):
    phone.adb.replies["shell getprop ro.product.model"] = b"Pixel 7\n"
    phone.adb.replies["shell dumpsys battery"] = b"  status: 2\n  level: 81\n"
    result = call(phone, "phone.info")
    assert result["model"] == "Pixel 7"
    assert result["battery_percent"] == 81 and result["charging"]


def test_open_app_by_friendly_name_needs_approval(phone):
    phone.adb.replies["shell pm path"] = b"package:/data/app/base.apk"
    assert call(phone, "phone.open_app", app="WhatsApp") == {"opened": "com.whatsapp"}
    assert phone.approvals == [("phone.open_app", {"package": "com.whatsapp"})]
    assert phone.adb.calls[-1][-1].startswith("monkey -p 'com.whatsapp'")


def test_open_app_finds_known_name_in_phrase(phone):
    phone.adb.replies["shell pm path"] = b"package:/data/app/base.apk"
    assert call(phone, "phone.open_app", app="chrome browser") == {"opened": "com.android.chrome"}


def test_open_app_rejects_injection(phone):
    with pytest.raises(ToolError, match="Unknown app"):
        call(phone, "phone.open_app", app="com.x; reboot")
    assert phone.adb.calls == []


def test_open_missing_app(phone):
    with pytest.raises(ToolError, match="not installed"):
        call(phone, "phone.open_app", app="com.example.none")


def test_denied_approval_sends_nothing(phone):
    phone.registry._approve = lambda tool, preview, run: False
    with pytest.raises(Denied):
        call(phone, "phone.key", key="home")
    assert phone.adb.calls == []


def test_key_tap_and_swipe(phone):
    call(phone, "phone.key", key="volume_up")
    call(phone, "phone.tap", x=10, y=20)
    call(phone, "phone.swipe", x1=1, y1=2, x2=3, y2=4)
    commands = [argv[-1] for argv in phone.adb.calls]
    assert commands == ["input keyevent 24", "input tap 10 20", "input swipe 1 2 3 4 300"]


def test_unknown_key_rejected(phone):
    with pytest.raises(ToolError, match="Invalid arguments"):
        call(phone, "phone.key", key="factory_reset")


def test_type_text_is_quoted(phone):
    call(phone, "phone.type", text="it's $HOME now")
    assert phone.adb.calls[-1][-1] == "input text 'it'\\''s%s$HOME%snow'"


def test_type_rejects_non_ascii():
    with pytest.raises(ToolError):
        input_text("नमस्ते")


def test_url_and_dial_validation(phone):
    call(phone, "phone.open_url", url="https://example.com/a?b=1")
    assert phone.adb.calls[-1][-1].endswith("-d 'https://example.com/a?b=1'")
    with pytest.raises(ToolError):
        call(phone, "phone.open_url", url="javascript:alert(1)")
    result = call(phone, "phone.dial", number="+911234567890")
    assert "Press Call" in result["note"]
    with pytest.raises(ToolError):
        call(phone, "phone.dial", number="123; rm -rf /")


def test_screenshot_saved_to_profile(phone):
    phone.adb.replies["exec-out screencap"] = b"\x89PNG\r\n\x1a\nimage"
    result = call(phone, "phone.screenshot")
    saved = Path(result["saved"])
    assert saved.parent == phone.settings.profile_dir / "phone"
    assert saved.read_bytes().startswith(b"\x89PNG")


def test_screenshot_rejects_non_image(phone):
    phone.adb.replies["exec-out screencap"] = b"error"
    with pytest.raises(ToolError, match="did not return a screenshot"):
        call(phone, "phone.screenshot")


def test_serial_is_used(phone):
    phone.settings.phone_serial = "R58N123"
    call(phone, "phone.key", key="home")
    assert phone.adb.calls[-1][1:3] == ["-s", "R58N123"]


def test_wireless_connect_limited_to_local_network(phone):
    phone.adb.replies["connect"] = b"connected to 192.168.1.20:5555"
    assert call(phone, "phone.connect", host="192.168.1.20") == {"connected": "192.168.1.20:5555"}
    with pytest.raises(ToolError, match="local network"):
        call(phone, "phone.connect", host="8.8.8.8")
    phone.adb.replies["connect"] = b"failed to connect to 192.168.1.21:5555"
    with pytest.raises(ToolError, match="Could not connect"):
        call(phone, "phone.connect", host="192.168.1.21")


def test_pairing(phone):
    phone.adb.replies["pair"] = b"Successfully paired to 192.168.1.20:37000"
    assert call(phone, "phone.pair", host="192.168.1.20", port=37000, code="123456")["paired"]
    with pytest.raises(ToolError):
        private_host("phone.local")


def test_notifications_parser():
    dump = """
  NotificationRecord(0x1: pkg=com.whatsapp user=UserHandle{0} id=1)
        android.title=String (Mom)
        android.text=String (Call me when free)
  NotificationRecord(0x2: pkg=com.android.systemui user=UserHandle{0} id=2)
  NotificationRecord(0x3: pkg=com.google.android.gm user=UserHandle{0} id=3)
        android.title=String (Invoice)
"""
    assert parse_notifications(dump) == [
        {"app": "com.whatsapp", "title": "Mom", "text": "Call me when free"},
        {"app": "com.google.android.gm", "title": "Invoice", "text": ""},
    ]


def test_quote():
    assert quote("a'b") == "'a'\\''b'"


@pytest.mark.skipif(not hasattr(__import__("os"), "fork"), reason="POSIX stand-in script")
def test_real_process_errors_are_explained(tmp_path):
    adb = tmp_path / "adb"
    adb.write_text("#!/bin/sh\necho 'error: device unauthorized.' >&2\nexit 1\n")
    adb.chmod(0o755)
    settings = SimpleNamespace(
        phone_enabled=True, adb_path=adb, phone_serial=None, profile_dir=tmp_path
    )
    device = Android(lambda: settings)
    run = Run(Event(), monotonic() + 10)
    with pytest.raises(ToolError, match="Allow USB debugging"):
        device._shell("getprop", run)


def test_call_contact_flow(phone):
    from agents.commands import Commands

    commands = Commands(phone.registry)
    phone.adb.replies["shell content query"] = (
        b"Row: 0 display_name=Mom, data1=+1 (555) 010-2030\n"
        b"Row: 1 display_name=Mom, data1=+15550102030\n"
    )
    reply = commands.handle("Mom ko call karo", Event())
    assert "Press Call" in reply
    assert [name for name, _ in phone.approvals] == ["phone.contacts", "phone.dial"]
    assert phone.adb.calls[-1][-1].endswith("DIAL -d tel:+15550102030")

    phone.adb.replies["shell content query"] += b"Row: 2 display_name=Mom work, data1=5551111"
    reply = commands.handle("call Mom", Event())
    assert "Which number" in reply and "5551111" in reply
    assert phone.approvals[-1][0] == "phone.contacts"
    assert "Press Call" in commands.handle("call 5551111", Event())
    assert "No matching" in commands.handle("call Dad", Event())


def test_denied_contacts_and_drafts(phone):
    from agents.commands import Commands

    phone.registry._approve = lambda *args: False
    commands = Commands(phone.registry)
    for phrase in ("call Mom", "SMS 123: Hi!"):
        assert commands.handle(phrase, Event()) == "Okay, I won't do that."
    assert not phone.adb.calls


@pytest.mark.parametrize("channel", ["sms", "whatsapp"])
def test_message_draft(phone, channel):
    from urllib.parse import quote as encode

    from agents.commands import Commands

    body = "It's नमस्ते &  later!"
    reply = Commands(phone.registry).handle(f"{channel} +15550102030: {body}", Event())
    assert "press Send" in reply
    assert phone.approvals == [
        ("phone.draft", {"channel": channel, "number": "+15550102030", "text": body})
    ]
    cmd = phone.adb.calls[0][-1]
    expected = (
        "SENDTO -d sms:+15550102030 --es sms_body " + quote(body)
        if channel == "sms"
        else "https://wa.me/15550102030?text=" + encode(body, safe="")
    )
    assert expected in cmd
    assert len(phone.adb.calls) == 1


def test_gesture_scales_to_rotated_override_size(phone):
    phone.adb.replies["shell wm size"] = b"Physical size: 1080x1920\nOverride size: 400x800"
    phone.adb.replies["shell dumpsys input"] = b"SurfaceOrientation: 1"
    assert call(phone, "phone.gesture", direction="up") == {"swiped": [400, 300, 400, 100]}
    assert phone.adb.calls[-1][-1] == "input swipe 400 300 400 100 300"
    phone.adb.replies["shell wm size"] = b"unknown"
    with pytest.raises(ToolError, match="screen size"):
        call(phone, "phone.gesture", direction="up")


def test_contact_lookup_cannot_authorize_dial(phone):
    from agents.commands import Commands

    phone.adb.replies["shell content query"] = b"Row: 0 display_name=Mom, data1=5551234"
    phone.registry._approve = lambda tool, *_: tool.name == "phone.contacts"
    assert Commands(phone.registry).handle("call Mom", Event()) == "Okay, I won't do that."
    assert len(phone.adb.calls) == 1
    assert phone.registry.history()[0]["event"] == "denied"


def test_contact_results_bounded(phone):
    phone.adb.replies["shell content query"] = "\n".join(
        f"Row: {i} display_name=Smith {i}, data1=555{i:04}" for i in range(11)
    ).encode()
    with pytest.raises(ToolError, match="more specific"):
        call(phone, "phone.contacts", name="Smith")
