"""Android phone control over ADB (USB or wireless debugging), through the tool registry.

Every command runs ``adb`` directly with an argument list (never a host shell). Arguments
that reach the phone's own shell are validated against strict patterns and quoted.
Actions that change the phone or reveal private content require approval.
"""

import ipaddress
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Literal
from urllib.parse import quote as url_quote
from uuid import uuid4

from pydantic import Field

from tools.registry import Action, Arguments, Denied, Permission, Run, Tool, ToolError

MAX_OUTPUT = 64 * 1024
MAX_SCREENSHOT = 32 * 1024 * 1024
PACKAGE = r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$"

# Friendly names for common apps. Any installed package name is also accepted.
APPS = {
    "camera": "com.android.camera2",
    "chrome": "com.android.chrome",
    "contacts": "com.google.android.contacts",
    "gmail": "com.google.android.gm",
    "instagram": "com.instagram.android",
    "maps": "com.google.android.apps.maps",
    "messages": "com.google.android.apps.messaging",
    "phone": "com.google.android.dialer",
    "photos": "com.google.android.apps.photos",
    "play store": "com.android.vending",
    "settings": "com.android.settings",
    "spotify": "com.spotify.music",
    "telegram": "org.telegram.messenger",
    "whatsapp": "com.whatsapp",
    "youtube": "com.google.android.youtube",
}

KEYS = {
    "home": 3,
    "back": 4,
    "volume_up": 24,
    "volume_down": 25,
    "power": 26,
    "enter": 66,
    "play_pause": 85,
    "next": 87,
    "previous": 88,
    "mute": 164,
    "recent_apps": 187,
    "sleep": 223,
    "wake": 224,
}


class AppTarget(Arguments):
    app: str = Field(min_length=1, max_length=128)


class Key(Arguments):
    key: Literal[tuple(KEYS)]  # type: ignore[valid-type]


class Point(Arguments):
    x: int = Field(ge=0, le=10000)
    y: int = Field(ge=0, le=10000)


class Swipe(Arguments):
    x1: int = Field(ge=0, le=10000)
    y1: int = Field(ge=0, le=10000)
    x2: int = Field(ge=0, le=10000)
    y2: int = Field(ge=0, le=10000)
    milliseconds: int = Field(default=300, ge=50, le=5000)


class Text(Arguments):
    text: str = Field(min_length=1, max_length=500)


class Url(Arguments):
    url: str = Field(min_length=1, max_length=2048, pattern=r"^https://[^\s'\"\\]+$")


class Number(Arguments):
    number: str = Field(pattern=r"^\+?[0-9]{3,15}$")


class ContactQuery(Arguments):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")


class Draft(Number):
    channel: Literal["sms", "whatsapp"]
    text: str = Field(min_length=1, max_length=500)


class Gesture(Arguments):
    direction: Literal["up", "down", "left", "right"]


class Address(Arguments):
    host: str = Field(min_length=7, max_length=15)
    port: int = Field(default=5555, ge=1, le=65535)


class Pairing(Address):
    code: str = Field(pattern=r"^[0-9]{6}$")


def find_adb(configured: Path | None = None) -> Path | None:
    """Locate adb: configured path, then PATH, then the Android SDK platform-tools folder."""
    candidates = [configured] if configured else []
    found = shutil.which("adb")
    if found:
        candidates.append(Path(found))
    for variable in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "platform-tools" / "adb")
    if os.environ.get("LOCALAPPDATA"):
        candidates.append(
            Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / "adb"
        )
    for path in candidates:
        for option in (path, path.with_suffix(".exe")):
            if option.is_file():
                return option
    return None


def quote(value: str) -> str:
    """Quote one argument for the phone's POSIX shell."""
    return "'" + value.replace("'", "'\\''") + "'"


def private_host(host: str) -> str:
    try:
        address = ipaddress.IPv4Address(host)
    except ValueError:
        raise ToolError("Enter the phone's IPv4 address, such as 192.168.1.20.") from None
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise ToolError("Wireless debugging is limited to phones on your local network.")
    return str(address)


def input_text(text: str) -> str:
    if not text.isascii() or not text.isprintable():
        raise ToolError("Typing supports printable English (ASCII) characters only.")
    # `input text` reads %s as a space.
    return quote(text.replace(" ", "%s"))


def parse_notifications(dump: str, limit: int = 30) -> list[dict]:
    """Extract app, title and text from `dumpsys notification --noredact` output."""
    items: list[dict] = []
    current: dict | None = None
    for line in dump.splitlines():
        record = re.search(r"NotificationRecord\(.*?pkg=(\S+)", line)
        if record:
            current = {"app": record.group(1), "title": "", "text": ""}
            items.append(current)
            continue
        field = re.search(r"android\.(title|text)=\w+ \((.*)\)\s*$", line)
        if field and current is not None and not current[field.group(1)]:
            current[field.group(1)] = field.group(2)[:300]
    return [item for item in items if item["title"] or item["text"]][:limit]


class Android:
    def __init__(
        self,
        settings: Callable,
        runner: Callable[[list[str], Run, int], bytes] | None = None,
    ):
        self._settings = settings
        self._runner = runner or self._execute

    # -- process handling ---------------------------------------------------------------

    def _adb(self) -> list[str]:
        current = self._settings()
        if not getattr(current, "phone_enabled", False):
            raise Denied("Enable phone control (JARVIS_PHONE_ENABLED=true) in your settings.")
        adb = find_adb(getattr(current, "adb_path", None))
        if adb is None:
            raise ToolError(
                "adb was not found. Install Android SDK Platform-Tools or set JARVIS_ADB_PATH."
            )
        argv = [str(adb)]
        serial = getattr(current, "phone_serial", None)
        if serial:
            argv += ["-s", serial]
        return argv

    @staticmethod
    def _execute(argv: list[str], run: Run, limit: int = MAX_OUTPUT) -> bytes:
        run.check()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with subprocess.Popen(
            argv,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=flags,
        ) as process:
            try:
                while True:
                    run.check()
                    try:
                        output, error = process.communicate(timeout=0.1)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        message = (error or b"").decode("utf-8", "replace").strip()
        if process.returncode:
            if "more than one device" in message:
                raise ToolError("Several phones are connected. Set JARVIS_PHONE_SERIAL.")
            if "no devices" in message or "not found" in message:
                raise ToolError("No phone connected. Plug in USB or use phone.connect.")
            if "unauthorized" in message:
                raise ToolError("Allow USB debugging on the phone's screen, then retry.")
            raise ToolError(f"adb failed: {message[:300] or process.returncode}")
        if len(output) > limit:
            raise ToolError("The phone returned more data than expected.")
        return output

    def _run(self, args: list[str], run: Run, limit: int = MAX_OUTPUT) -> bytes:
        return self._runner(self._adb() + args, run, limit)

    def _shell(self, command: str, run: Run, limit: int = MAX_OUTPUT) -> str:
        return self._run(["shell", command], run, limit).decode("utf-8", "replace").strip()

    def _package(self, app: str) -> str:
        name = " ".join(app.strip().lower().split())
        if name not in APPS:
            # "chrome browser" or "my whatsapp messenger" still name a known app.
            words = f" {name} "
            name = next((key for key in APPS if f" {key} " in words), name)
        package = APPS.get(name, app.strip())
        if not re.fullmatch(PACKAGE, package):
            known = ", ".join(sorted(APPS))
            raise ToolError(f"Unknown app. Use a package name or one of: {known}.")
        return package

    def _output_dir(self) -> Path:
        folder = Path(self._settings().profile_dir) / "phone"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    # -- tool catalog ---------------------------------------------------------------------

    def catalog(self) -> tuple[Tool, ...]:
        def devices(p, r, s):
            def listing():
                adb = self._adb()[:1]
                text = self._runner(adb + ["devices", "-l"], r, MAX_OUTPUT).decode(
                    "utf-8", "replace"
                )
                found = []
                for line in text.splitlines()[1:]:
                    parts = line.split()
                    if len(parts) >= 2:
                        details = dict(x.split(":", 1) for x in parts[2:] if ":" in x)
                        found.append(
                            {"serial": parts[0], "state": parts[1], "model": details.get("model")}
                        )
                return found

            return Action({}, listing)

        def info(p, r, s):
            def read():
                props = {
                    "model": "ro.product.model",
                    "manufacturer": "ro.product.manufacturer",
                    "android": "ro.build.version.release",
                }
                result = {k: self._shell(f"getprop {v}", r) for k, v in props.items()}
                battery = self._shell("dumpsys battery", r)
                level = re.search(r"level: (\d+)", battery)
                charging = re.search(r"status: (\d+)", battery)
                result["battery_percent"] = int(level.group(1)) if level else None
                result["charging"] = bool(charging and charging.group(1) in {"2", "5"})
                return result

            return Action({}, read)

        def apps(p, r, s):
            def listing():
                text = self._shell("pm list packages -3", r, 1024 * 1024)
                return sorted(x.removeprefix("package:") for x in text.splitlines() if x)

            return Action({}, listing)

        def launch(p, r, s):
            package = self._package(p.app)

            def start():
                if not self._shell(f"pm path {quote(package)}", r):
                    raise ToolError(f"{package} is not installed on the phone.")
                self._shell(f"monkey -p {quote(package)} -c android.intent.category.LAUNCHER 1", r)
                return {"opened": package}

            return Action({"package": package}, start)

        def key(p, r, s):
            code = KEYS[p.key]

            def press():
                self._shell(f"input keyevent {code}", r)
                return {"pressed": p.key}

            return Action({"key": p.key}, press)

        def tap(p, r, s):
            def touch():
                self._shell(f"input tap {p.x} {p.y}", r)
                return {"tapped": [p.x, p.y]}

            return Action({"x": p.x, "y": p.y}, touch)

        def swipe(p, r, s):
            def move():
                self._shell(f"input swipe {p.x1} {p.y1} {p.x2} {p.y2} {p.milliseconds}", r)
                return {"swiped": [p.x1, p.y1, p.x2, p.y2]}

            return Action({"from": [p.x1, p.y1], "to": [p.x2, p.y2]}, move)

        def type_text(p, r, s):
            argument = input_text(p.text)

            def write():
                self._shell(f"input text {argument}", r)
                return {"typed_characters": len(p.text)}

            return Action({"text": p.text}, write)

        def open_url(p, r, s):
            def view():
                self._shell(f"am start -a android.intent.action.VIEW -d {quote(p.url)}", r)
                return {"opened": p.url}

            return Action({"url": p.url}, view)

        def dial(p, r, s):
            def show():
                # DIAL only fills in the number; the person presses Call on the phone.
                self._shell(f"am start -a android.intent.action.DIAL -d tel:{p.number}", r)
                return {"dialer": p.number, "note": "Press Call on the phone to place the call."}

            return Action({"number": p.number}, show)

        def contacts(p, r, s):
            def lookup():
                rows = self._shell(
                    "content query --uri content://com.android.contacts/data/phones "
                    "--projection display_name:data1 2>&1",
                    r,
                    2 * 1024 * 1024,
                )
                if "SecurityException" in rows or "Error while accessing provider" in rows:
                    raise ToolError("Android denied access to the phone contacts.")
                matches = []
                for row in rows.splitlines():
                    match = re.fullmatch(r"Row: \d+ display_name=(.{1,200}), data1=(.+)", row)
                    if not match or p.name.strip().casefold() not in match[1].casefold():
                        continue
                    number = re.sub(r"[ ().-]", "", match[2])
                    item = {"name": match[1], "number": number}
                    if re.fullmatch(r"\+?[0-9]{3,15}", number) and item not in matches:
                        matches.append(item)
                        if len(matches) > 10:
                            raise ToolError("More than ten matches. Try a more specific name.")
                return matches

            return Action({"name": p.name}, lookup)

        def draft(p, r, s):
            if "\x00" in p.text:
                raise ToolError("Message contains an unsupported character.")
            if p.channel == "whatsapp":
                digits = p.number.lstrip("+")
                url = f"https://wa.me/{digits}?text={url_quote(p.text, safe='')}"
                command = f"am start -a android.intent.action.VIEW -d {quote(url)} -p com.whatsapp"
            else:
                command = (
                    f"am start -a android.intent.action.SENDTO -d sms:{p.number} "
                    f"--es sms_body {quote(p.text)}"
                )

            def compose():
                response = self._shell(command + " 2>&1", r)
                if "Error:" in response or "Exception" in response:
                    raise ToolError("Android could not open the messaging app.")
                return {"channel": p.channel, "number": p.number}

            return Action(p.model_dump(), compose)

        def gesture(p, r, s):
            def move():
                size = self._shell("wm size", r)
                sizes = re.findall(r"^(?:Physical|Override) size: (\d+)x(\d+)$", size, re.M)
                if not sizes:
                    raise ToolError("Could not read the phone screen size.")
                width, height = map(int, sizes[-1])
                if min(width, height) < 4:
                    raise ToolError("Invalid phone screen size.")
                orientation = self._shell("dumpsys input | sed -n '/SurfaceOrientation:/{p;q;}'", r)
                if re.search(r"SurfaceOrientation:\s*[13]\b", orientation):
                    width, height = height, width
                cx, cy = width // 2, height // 2
                dx = {"left": -1, "right": 1}.get(p.direction, 0) * (width // 4)
                dy = {"up": -1, "down": 1}.get(p.direction, 0) * (height // 4)
                coords = [cx - dx, cy - dy, cx + dx, cy + dy]
                self._shell("input swipe " + " ".join(map(str, coords)) + " 300", r)
                return {"swiped": coords}

            return Action({"direction": p.direction}, move)

        def screenshot(p, r, s):
            def capture():
                image = self._run(["exec-out", "screencap", "-p"], r, MAX_SCREENSHOT)
                if not image.startswith(b"\x89PNG"):
                    raise ToolError("The phone did not return a screenshot. Unlock it and retry.")
                path = self._output_dir() / f"screenshot-{uuid4().hex[:12]}.png"
                path.write_bytes(image)
                return {"saved": str(path), "bytes": len(image)}

            return Action({"destination": str(Path("<profile>") / "phone")}, capture)

        def notifications(p, r, s):
            def read():
                return parse_notifications(
                    self._shell("dumpsys notification --noredact", r, 4 * 1024 * 1024)
                )

            return Action({"scope": "Titles and text of current phone notifications"}, read)

        def connect(p, r, s):
            host = private_host(p.host)

            def join():
                adb = self._adb()[:1]
                text = self._runner(adb + ["connect", f"{host}:{p.port}"], r, MAX_OUTPUT)
                message = text.decode("utf-8", "replace").strip()
                if "connected" not in message or "cannot" in message or "failed" in message:
                    raise ToolError(f"Could not connect: {message[:200]}")
                return {"connected": f"{host}:{p.port}"}

            return Action({"address": f"{host}:{p.port}"}, join)

        def pair(p, r, s):
            host = private_host(p.host)

            def join():
                adb = self._adb()[:1]
                text = self._runner(adb + ["pair", f"{host}:{p.port}", p.code], r, MAX_OUTPUT)
                message = text.decode("utf-8", "replace").strip()
                if "Successfully paired" not in message:
                    raise ToolError(f"Pairing failed: {message[:200]}")
                return {"paired": f"{host}:{p.port}", "next": "Run phone.connect."}

            return Action({"address": f"{host}:{p.port}"}, join)

        safe, ask = Permission.SAFE, Permission.APPROVAL
        return (
            Tool("phone.devices", "List connected Android phones.", Arguments, safe, devices),
            Tool("phone.info", "Phone model, Android version and battery.", Arguments, safe, info),
            Tool("phone.apps", "List apps installed on the phone.", Arguments, safe, apps),
            Tool("phone.open_app", "Open an app on the phone.", AppTarget, ask, launch),
            Tool("phone.key", "Press a button: home, back, volume, media.", Key, ask, key),
            Tool(
                "phone.contacts",
                "Look up phone numbers by contact name.",
                ContactQuery,
                ask,
                contacts,
            ),
            Tool("phone.draft", "Open a message draft for review.", Draft, ask, draft),
            Tool("phone.gesture", "Swipe relative to the screen size.", Gesture, ask, gesture),
            Tool("phone.tap", "Tap the phone screen at a pixel position.", Point, ask, tap),
            Tool("phone.swipe", "Swipe on the phone screen.", Swipe, ask, swipe),
            Tool("phone.type", "Type text into the focused phone field.", Text, ask, type_text),
            Tool("phone.open_url", "Open an HTTPS link on the phone.", Url, ask, open_url),
            Tool(
                "phone.dial", "Open the dialer with a number (you press Call).", Number, ask, dial
            ),
            Tool(
                "phone.screenshot",
                "Save a screenshot of the phone to the profile folder.",
                Arguments,
                ask,
                screenshot,
                timeout=30,
            ),
            Tool(
                "phone.notifications",
                "Read current notification titles and text.",
                Arguments,
                ask,
                notifications,
            ),
            Tool("phone.connect", "Connect to a phone over Wi-Fi.", Address, ask, connect),
            Tool("phone.pair", "Pair with a phone for wireless debugging.", Pairing, ask, pair),
        )
