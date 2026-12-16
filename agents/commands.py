"""Run typed or spoken commands through the tool registry.

Common phrases are recognised by fixed patterns, offline and without a model. When no pattern
matches and the request looks like a command, a local model may suggest one tool from a fixed
allowlist. Either way the call goes through Registry.dispatch, so arguments are validated,
sensitive actions need approval and every attempt is audited.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event

from automation.android import APPS
from tools.registry import Denied, Permission, ToolError

# Tools a model suggestion may name. Everything else needs the Active Tasks page.
SUGGESTIBLE = (
    "phone.devices",
    "phone.info",
    "phone.apps",
    "phone.open_app",
    "phone.key",
    "phone.open_url",
    "phone.dial",
    "phone.screenshot",
    "phone.notifications",
    "phone.type",
    "system.info",
    "process.list",
    "apps.launch",
    "clipboard.read",
)

PC_APPS = {"notepad": "notepad", "paint": "paint", "ms paint": "paint", "mspaint": "paint"}

KEY_PHRASES = {
    "volume_up": (
        "volume up",
        "turn up the volume",
        "turn the volume up",
        "increase volume",
        "increase the volume",
        "louder",
        "awaaz badhao",
        "awaz badhao",
        "volume badhao",
        "awaaz tez karo",
    ),
    "volume_down": (
        "volume down",
        "turn down the volume",
        "turn the volume down",
        "decrease volume",
        "decrease the volume",
        "lower the volume",
        "quieter",
        "awaaz kam karo",
        "awaz kam karo",
        "volume kam karo",
    ),
    "mute": ("mute", "silence", "silent"),
    "play_pause": (
        "play",
        "pause",
        "play music",
        "pause music",
        "resume music",
        "play the music",
        "pause the music",
        "stop music",
        "gaana chalao",
        "gaana band karo",
    ),
    "next": ("next song", "next track", "skip song", "skip this song", "next", "agla gaana"),
    "previous": ("previous song", "previous track", "last song", "previous", "pichla gaana"),
    "home": ("go home", "home", "home screen", "go to home screen", "go to the home screen"),
    "back": ("go back", "back"),
    "sleep": ("lock", "lock it", "lock screen", "sleep", "screen off", "turn off the screen"),
    "wake": ("wake up", "wake", "screen on", "turn on the screen"),
    "recent_apps": ("recent apps", "show recent apps", "app switcher"),
}
KEYS = {phrase: key for key, phrases in KEY_PHRASES.items() for phrase in phrases}

KEY_LABELS = {
    "volume_up": "Volume up",
    "volume_down": "Volume down",
    "mute": "Muted",
    "play_pause": "Play/pause pressed",
    "next": "Skipped to the next track",
    "previous": "Went back to the previous track",
    "home": "Went to the home screen",
    "back": "Went back",
    "sleep": "Locked the screen",
    "wake": "Woke the screen",
    "recent_apps": "Opened recent apps",
    "power": "Pressed power",
    "enter": "Pressed enter",
}

PHONE = r"(?:phone|mobile|cell ?phone|android)"
PHONE_SUFFIX = re.compile(
    rf"\s+(?:(?:on|in|from|of) (?:my |the )?{PHONE}|{PHONE} (?:pe|par|me|mein))$", re.I
)
PHONE_PREFIX = re.compile(
    rf"^(?:(?:my |the )?{PHONE}(?:'s)?(?: (?:pe|par|me|mein|ki|ka|ke))?)\s+", re.I
)
PHONE_INSIDE = re.compile(rf"\b(?:my |the )?{PHONE}(?:'s)?\b\s*", re.I)
POLITE_PREFIX = re.compile(
    r"^(?:(?:hey |ok |okay )?jarvis[,:]?\s+)?(?:(?:please|kindly|can you|could you|would you|"
    r"will you|i want you to|i want to|i'd like to)\s+)*",
    re.I,
)
POLITE_SUFFIX = re.compile(r"(?:\s+(?:please|for me|now|right now|jarvis))+$", re.I)
COMMAND_WORDS = re.compile(
    r"\b(?:open|launch|start|run|close|call|dial|type|press|tap|swipe|scroll|take|show|read|"
    r"check|play|pause|volume|mute|lock|unlock|connect|screenshot|notifications?|battery|"
    rf"kholo|chalao|band|{PHONE})\b",
    re.I,
)


@dataclass(frozen=True)
class Intent:
    tool: str
    arguments: dict = field(default_factory=dict)
    source: str = "pattern"

    @property
    def phone(self) -> bool:
        return self.tool.startswith("phone.")


def clean(text: str) -> str:
    text = " ".join(text.strip().split())
    text = text.rstrip(".!?").strip()
    text = POLITE_PREFIX.sub("", text)
    return POLITE_SUFFIX.sub("", text).strip()


def split_phone(text: str) -> tuple[str, bool]:
    """Remove phone wording like 'on my phone' or 'phone pe' and report whether it was there."""
    rest, count = PHONE_SUFFIX.subn("", text)
    if not count:
        rest, count = PHONE_PREFIX.subn("", text)
    if not count:
        rest, count = PHONE_INSIDE.subn("", text)
    return " ".join(rest.split()), bool(count)


def app_name(raw: str) -> str:
    name = raw.strip().strip("'\"")
    name = re.sub(r"^(?:the|my)\s+", "", name, flags=re.I)
    name = re.sub(r"\s+(?:app|application)$", "", name, flags=re.I)
    return name.strip()


def parse(text: str) -> Intent | None:
    """Recognise a known command phrase. Returns None for ordinary conversation."""
    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        return None
    # Match before cleaning so punctuation and whitespace in the draft survive.
    draft = re.fullmatch(
        r"(?:draft\s+)?(sms|whatsapp)\s+(?:to\s+)?(\+?[0-9]{3,15})(?:\s*:\s?|\s+)(.+)",
        POLITE_PREFIX.sub("", text.lstrip()),
        re.I | re.S,
    )
    if draft:
        return Intent(
            "phone.draft", {"channel": draft[1].lower(), "number": draft[2], "text": draft[3]}
        )
    phrase = clean(text)
    lower = phrase.casefold()

    # Typing keeps the original letter case.
    typed = re.fullmatch(rf"type (.+?)\s+(?:on|in) (?:my |the )?{PHONE}", phrase, re.I)
    if typed:
        return Intent("phone.type", {"text": typed.group(1).strip("'\"")})

    connect = re.fullmatch(
        rf"connect (?:to )?(?:my |the )?{PHONE}(?: (?:at|on|to))? "
        r"(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?",
        lower,
    )
    if connect:
        arguments = {"host": connect.group(1)}
        if connect.group(2):
            arguments["port"] = int(connect.group(2))
        return Intent("phone.connect", arguments)

    dial = re.fullmatch(r"(?:call|dial|phone|ring)(?: to)? (\+?[0-9][0-9 ()-]{1,24})", lower)
    if dial:
        number = re.sub(r"[ ()-]", "", dial.group(1))
        if re.fullmatch(r"\+?[0-9]{3,15}", number):
            return Intent("phone.dial", {"number": number})

    contact = re.fullmatch(r"call (.+)|(.+) ko call karo", phrase, re.I)
    if contact:
        name = contact[1] or contact[2]
        if len(name) <= 100 and any(c.isalpha() for c in name):
            return Intent("phone.contacts", {"name": name})

    rest, on_phone = split_phone(lower)

    if re.fullmatch(
        r"(?:(?:show|read|check|any|what are)(?: me)? )?(?:my |the |new |all )*notifications?"
        r"(?: (?:do i have|are there))?",
        rest,
    ):
        return Intent("phone.notifications")

    if re.fullmatch(
        r"(?:list |show |which |are there )?(?:any |all )?(?:connected |attached )?"
        r"(?:phones?|devices?)(?: connected| attached)?|is (?:my |the )?phone connected",
        lower,
    ):
        return Intent("phone.devices")

    if on_phone or lower.startswith(("phone ", "mobile ")):
        if re.fullmatch(
            r"(?:take |capture |grab )?(?:a )?screen ?shot|screen ?shot (?:lo|le lo)", rest
        ):
            return Intent("phone.screenshot")
        if re.fullmatch(
            r"(?:what(?:'s| is) (?:the )?|how much |check (?:the )?|show (?:the )?)?"
            r"(?:battery(?: level| percentage| status)?|info|information|status|details)"
            r"(?: left| kitni hai| hai)?",
            rest,
        ):
            return Intent("phone.info")
        if re.fullmatch(r"(?:list|show)(?: me)?(?: my| the| all| installed)* apps", rest):
            return Intent("phone.apps")
        key = KEYS.get(rest)
        if key:
            return Intent("phone.key", {"key": key})
        swipe = re.fullmatch(r"(?:swipe|scroll) (up|down|left|right)", rest)
        if swipe:
            direction = swipe[1]
            if rest.startswith("scroll"):
                direction = {"up": "down", "down": "up", "left": "right", "right": "left"}[
                    direction
                ]
            return Intent("phone.gesture", {"direction": direction})
        tap = re.fullmatch(r"tap(?: at| on)? (\d{1,5})[ ,x]+(\d{1,5})", rest)
        if tap:
            return Intent("phone.tap", {"x": int(tap.group(1)), "y": int(tap.group(2))})

    opened = re.fullmatch(r"(?:open|launch|start|run|go to) (.+)", rest) or re.fullmatch(
        r"(.+?) (?:kholo|khol do|kholiye|chalao|chala do|open karo|open kar do|open)", rest
    )
    if opened:
        target = app_name(opened.group(1))
        url = re.fullmatch(r"https://\S+", target)
        if on_phone and url:
            # Recover the original case of the link.
            original = re.search(re.escape(target), phrase, re.I)
            return Intent("phone.open_url", {"url": original.group(0) if original else target})
        if on_phone and target:
            return Intent("phone.open_app", {"app": target})
        if target in PC_APPS:
            return Intent("apps.launch", {"app": PC_APPS[target]})
        return None

    if re.fullmatch(
        r"(?:show |what(?:'s| is) (?:my )?)?(?:system|computer|pc) (?:info|information|details)",
        lower,
    ):
        return Intent("system.info")
    if re.fullmatch(
        r"(?:list|show)(?: me)?(?: the| all)?(?: running)? (?:processes|programs)|"
        r"what(?:'s| is) running(?: on my (?:pc|computer))?",
        lower,
    ):
        return Intent("process.list")
    if re.fullmatch(
        r"(?:read|show|check)(?: me)?(?: my| the)? clipboard|what(?:'s| is) (?:on|in) my clipboard",
        lower,
    ):
        return Intent("clipboard.read")
    if re.fullmatch(r"(?:what(?:'s| is) )?(?:my |the )?(?:computer name|hostname)", lower):
        return Intent("terminal.run", {"command": "hostname"})
    if re.fullmatch(r"who am i|whoami|which user am i", lower):
        return Intent("terminal.run", {"command": "identity"})
    return None


def looks_like_command(text: str) -> bool:
    phrase = clean(text)
    return (
        bool(phrase)
        and len(phrase) <= 200
        and "?" not in phrase[:-1]
        and bool(COMMAND_WORDS.search(phrase))
    )


SUGGEST_PROMPT = """You map one user request to one tool call for a desktop assistant.
Reply with JSON only: {"tool": "<name>", "arguments": {...}} or {"tool": "none"}.
Use "none" for questions, chat, or anything the tools below cannot do exactly.
Never guess phone numbers, URLs or app package names that the user did not say.

Tools:
"""


def suggestion_prompt(catalog: dict) -> str:
    lines = []
    for name in SUGGESTIBLE:
        if name not in catalog:
            continue
        properties = catalog[name]["schema"].get("properties", {})
        arguments = {
            key: value.get("enum") or value.get("type", "string")
            for key, value in properties.items()
        }
        lines.append(f"- {name}: {catalog[name]['description']} arguments={json.dumps(arguments)}")
    return SUGGEST_PROMPT + "\n".join(lines)


def read_suggestion(reply: str, catalog: dict) -> Intent | None:
    try:
        data = json.loads(reply)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    tool = data.get("tool")
    arguments = data.get("arguments", {})
    if tool not in SUGGESTIBLE or tool not in catalog or not isinstance(arguments, dict):
        return None
    if catalog[tool]["permission"] == Permission.RESTRICTED.value:
        return None
    return Intent(tool, arguments, "model")


def describe(intent: Intent, result) -> str:
    """A short spoken-style reply for a completed tool call."""
    tool, args = intent.tool, intent.arguments
    try:
        if tool == "phone.open_app":
            name = args["app"] if "." not in args["app"] else result["opened"]
            return f"Opened {name.title() if '.' not in name else name} on your phone."
        if tool == "phone.key":
            return f"{KEY_LABELS.get(args['key'], 'Done')} on your phone."
        if tool == "phone.info":
            maker = (result.get("manufacturer") or "").title()
            text = f"Your {maker} {result.get('model') or 'phone'}".replace("  ", " ")
            if result.get("android"):
                text += f" is on Android {result['android']}"
            if result.get("battery_percent") is not None:
                text += f", battery {result['battery_percent']}%"
                text += " and charging" if result.get("charging") else ""
            return text + "."
        if tool == "phone.screenshot":
            return f"Saved a screenshot of your phone to {result['saved']}."
        if tool == "phone.notifications":
            if not result:
                return "You have no notifications on your phone."
            items = []
            for item in result[:5]:
                app = item["app"].rsplit(".", 1)[-1].title()
                body = " — ".join(x for x in (item["title"], item["text"]) if x)
                items.append(f"{app}: {body}")
            more = f" and {len(result) - 5} more" if len(result) > 5 else ""
            return f"You have {len(result)} notifications. " + "; ".join(items) + more + "."
        if tool == "phone.dial":
            return f"The dialer is open with {args['number']}. Press Call on your phone."
        if tool == "phone.apps":
            names = ", ".join(result[:15])
            more = f" and {len(result) - 15} more" if len(result) > 15 else ""
            return f"{len(result)} apps are installed: {names}{more}."
        if tool == "phone.devices":
            if not result:
                return "No phone is connected."
            return (
                "Connected: "
                + ", ".join(
                    f"{d.get('model') or 'phone'} ({d['serial']}, {d['state']})" for d in result
                )
                + "."
            )
        if tool == "phone.type":
            return "Typed it on your phone."
        if tool == "phone.open_url":
            return f"Opened {args['url']} on your phone."
        if tool == "phone.draft":
            return f"Review the {args['channel']} draft on your phone and press Send when ready."
        if tool in {"phone.tap", "phone.swipe", "phone.gesture"}:
            return "Done on your phone."
        if tool == "phone.connect":
            return f"Connected to your phone at {result['connected']}."
        if tool == "system.info":
            return (
                f"This computer runs {result['system']} {result['release']} ({result['machine']})."
            )
        if tool == "process.list":
            return f"{len(result)} processes are running."
        if tool == "apps.launch":
            return f"Opened {args['app'].title()}."
        if tool == "clipboard.read":
            return f"Your clipboard says: {result}"
        if tool == "terminal.run":
            return str(result)
    except (KeyError, TypeError, AttributeError):
        pass
    text = json.dumps(result, ensure_ascii=False, default=str)
    return f"Done. {text[:500]}"


YES = re.compile(
    r"\b(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|allow|haan|han|haa|ha|ji|"
    r"theek hai|thik hai|kar do)\b|हाँ|हां|जी",
    re.I,
)
NO = re.compile(r"\b(?:no|nope|don'?t|do not|stop|cancel|deny|nahi|nahin|mat)\b|नहीं|ना", re.I)


def is_yes(answer: str) -> bool:
    """A spoken approval: a clear yes and no refusal words."""
    return bool(YES.search(answer)) and not NO.search(answer)


def question(tool: str, preview: dict) -> str:
    """How JARVIS asks for approval out loud."""
    names = {package: name for name, package in APPS.items()}
    if tool == "phone.open_app":
        package = preview.get("package", "")
        return f"Shall I open {names.get(package, package).title()} on your phone?"
    if tool == "phone.key":
        label = preview.get("key", "").replace("_", " ")
        return f"Shall I press {label} on your phone?"
    if tool == "phone.contacts":
        return f"Shall I look up {preview['name']} in your phone contacts?"
    if tool == "phone.draft":
        return f"Open a {preview['channel']} draft to {preview['number']} saying {preview['text']}?"
    if tool == "phone.gesture":
        return f"Shall I swipe {preview['direction']} on your phone?"
    if tool == "phone.dial":
        return f"Shall I open the dialer with {preview.get('number')}?"
    if tool == "phone.type":
        return f"Shall I type {preview.get('text')} on your phone?"
    if tool == "phone.open_url":
        return f"Shall I open {preview.get('url')} on your phone?"
    fixed = {
        "phone.screenshot": "Shall I take a screenshot of your phone?",
        "phone.notifications": "Shall I read your phone notifications?",
        "phone.tap": "Shall I tap the phone screen?",
        "phone.swipe": "Shall I swipe on the phone screen?",
        "phone.connect": "Shall I connect to your phone over Wi-Fi?",
        "clipboard.read": "Shall I read your clipboard?",
    }
    if tool in fixed:
        return fixed[tool]
    if tool == "apps.launch" and preview.get("executable"):
        return f"Shall I open {preview['executable'].rsplit(chr(92), 1)[-1]}?"
    return f"Shall I run {tool}?"


def local_suggester(ollama, model: str) -> Callable[[str, str], str]:
    """Suggest commands with a local Ollama model. Requests never leave this computer."""
    return lambda system, prompt: ollama.choose(model, system, prompt)


class Commands:
    """Recognise and run one command through the registry."""

    def __init__(self, registry):
        self.registry = registry

    def interpret(self, text: str, suggest: Callable[[str, str], str] | None = None):
        intent = parse(text)
        if intent is not None or suggest is None or not looks_like_command(text):
            return intent
        catalog = self.registry.catalog()
        try:
            reply = suggest(suggestion_prompt(catalog), clean(text))
        except Exception:
            return None
        return read_suggestion(reply, catalog)

    def run(self, intent: Intent, cancel: Event) -> str | None:
        try:
            result = self.registry.dispatch(intent.tool, dict(intent.arguments), cancel)
            if intent.tool == "phone.contacts":
                if not result:
                    return "No matching phone number found."
                if len(result) > 1:
                    options = ", ".join(f"{item['name']} ({item['number']})" for item in result)
                    return (
                        f"Which number should I open? {options}. Say or type 'call' and the number."
                    )
                intent = Intent("phone.dial", {"number": result[0]["number"]})
                result = self.registry.dispatch(intent.tool, intent.arguments, cancel)
        except Denied as error:
            if "Approval denied" in str(error):
                return "Okay, I won't do that."
            return str(error)
        except ToolError as error:
            if intent.source == "model" and str(error).startswith("Invalid arguments"):
                return None  # A poor suggestion: answer as ordinary conversation instead.
            return str(error)
        return describe(intent, result)

    def handle(
        self, text: str, cancel: Event, suggest: Callable[[str, str], str] | None = None
    ) -> str | None:
        """Run the command in text and return a reply, or None when text is not a command."""
        intent = self.interpret(text, suggest)
        return None if intent is None else self.run(intent, cancel)
