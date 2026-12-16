"""Fixed GitHub, Calendar and Gmail operations exposed only through the tool registry."""

import base64
from collections import OrderedDict
from datetime import UTC, datetime
from email.message import EmailMessage
from threading import Lock
from typing import Literal
from urllib.parse import quote

from pydantic import Field, model_validator

from integrations.oauth import SCOPES, Grants, request
from tools.registry import Action, Arguments, Permission, Tool, ToolError

GITHUB = "https://api.github.com"
CALENDAR = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
MAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


class Capability(Arguments):
    capability: Literal["github", "calendar.read", "calendar.write", "email.read", "email.send"]


class Page(Arguments):
    page: int = Field(default=1, ge=1, le=10000)
    limit: int = Field(default=20, ge=1, le=50)


class Repository(Arguments):
    owner: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9-]{0,38}$")
    repo: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,100}$")

    @model_validator(mode="after")
    def validate_repo(self):
        if self.repo in (".", ".."):
            raise ValueError("Invalid repository")
        return self


class Collection(Repository, Page):
    pass


class Item(Collection):
    number: int | None = Field(default=None, gt=0)


class GooglePage(Arguments):
    limit: int = Field(default=20, ge=1, le=50)
    page_token: str = Field(default="", max_length=2048)


class MailId(Arguments):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,128}$")


class Mail(Arguments):
    to: str = Field(pattern=r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,63}$", max_length=254)
    subject: str = Field(min_length=1, max_length=256, pattern=r"^[^\r\n\x00]+$")
    body: str = Field(min_length=1, max_length=16000)


class CreateEvent(Arguments):
    title: str = Field(min_length=1, max_length=256)
    start: str = Field(max_length=40, description="ISO 8601 date/time including UTC offset")
    end: str = Field(max_length=40, description="ISO 8601 date/time including UTC offset")

    @model_validator(mode="after")
    def check_times(self):
        start, end = datetime.fromisoformat(self.start), datetime.fromisoformat(self.end)
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("Supply an increasing interval with explicit UTC offsets.")
        return self


def _fields(obj, names):
    if not isinstance(obj, dict):
        raise ToolError("Provider response was incomplete.")
    return {k: obj[k] for k in names.split() if k in obj}


def _github(name, p):
    params = {"per_page": p.limit, "page": p.page} if isinstance(p, Page) else {}
    if name == "repositories":
        return GITHUB + "/user/repos", params
    path = f"{GITHUB}/repos/{p.owner}/{p.repo}"
    if name != "repository":
        path += (
            "/"
            + {"issues": "issues", "pulls": "pulls", "commits": "commits", "branches": "branches"}[
                name
            ]
        )
        if isinstance(p, Item) and p.number is not None:
            return f"{path}/{p.number}", {}
        if name in ("issues", "pulls"):
            params["state"] = "all"
    return path, params


def _plan(name, p, *, calendar_query=None):
    if name.startswith("github."):
        url, params = _github(name.split(".")[1], p)
        return "GET", url, {"params": params}
    if name == "email.metadata":
        return (
            "GET",
            MAIL + "/" + quote(p.id, safe=""),
            {
                "params": {
                    "format": "metadata",
                    "metadataHeaders": ["From", "To", "Subject", "Date"],
                }
            },
        )
    if name == "email.send":
        message = EmailMessage()
        message["To"], message["Subject"] = p.to, p.subject
        message.set_content(p.body)
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        return "POST", MAIL + "/send", {"json": {"raw": raw}}
    if name == "calendar.create":
        data = {
            "summary": p.title,
            "start": {"dateTime": datetime.fromisoformat(p.start).isoformat()},
            "end": {"dateTime": datetime.fromisoformat(p.end).isoformat()},
        }
        return "POST", CALENDAR, {"json": data, "params": {"sendUpdates": "none"}}
    params = {"maxResults": p.limit}
    if p.page_token:
        params["pageToken"] = p.page_token
    if name == "calendar.events":
        if calendar_query is None:
            params.update(
                singleEvents="true",
                orderBy="startTime",
                timeMin=datetime.now(UTC).isoformat(timespec="seconds"),
            )
        else:
            params.update(calendar_query)
        return "GET", CALENDAR, {"params": params}
    return "GET", MAIL, {"params": params}


def _github_data(name, value):
    if name in ("github.repositories", "github.repository"):
        return _fields(value, "id full_name private description default_branch html_url")
    if name == "github.commits":
        result = _fields(value, "sha html_url")
        result["message"] = _fields(value.get("commit"), "message").get("message", "")[:2048]
        return result
    if name == "github.branches":
        result = _fields(value, "name protected")
        result.update(_fields(value.get("commit"), "sha"))
        return result
    return _fields(value, "number title state body html_url updated_at")


def _output(name, data):
    if name.startswith("github."):
        if isinstance(data, list):
            return [
                _github_data(name, r)
                for r in data[:50]
                if name != "github.issues" or "pull_request" not in r
            ]
        if name == "github.issues" and "pull_request" in data:
            raise ToolError("That number identifies a pull request. Use github.pulls.")
        return _github_data(name, data)
    if not isinstance(data, dict):
        raise ToolError("Provider response was incomplete.")
    if name in ("email.send", "calendar.create"):
        if not isinstance(data.get("id"), str) or not data["id"]:
            raise ToolError("Delivery uncertain. Check the service before retrying.")
        return _fields(data, "id htmlLink status threadId")
    if name == "email.metadata":
        result = _fields(data, "id threadId internalDate")
        result["headers"] = [
            _fields(h, "name value")
            for h in data.get("payload", {}).get("headers", [])
            if h.get("name", "").lower() in ("subject", "from", "to", "date")
        ]
        return result
    key = "items" if name == "calendar.events" else "messages"
    fields = "id summary start end status" if key == "items" else "id threadId"
    return {
        key: [_fields(v, fields) for v in data.get(key, [])[:50]],
        "next_page_token": data.get("nextPageToken"),
    }


def catalog(db):
    grants = Grants(db)
    calendar_pages = OrderedDict()
    calendar_lock = Lock()

    def connect(p, run, _):
        existing = grants.status()[p.capability]
        return Action(
            {
                "capability": p.capability,
                "scope": SCOPES[p.capability] or "public access",
                "replace_grant": existing,
                "action": "Open provider authorization page",
            },
            lambda: grants.connect(p.capability, existing, run),
        )

    def disconnect(p, run, _):
        grant = grants.status()[p.capability]
        return Action(
            {"capability": p.capability, "forget_local_grant": grant},
            lambda: grants.disconnect(p.capability, grant),
        )

    def remote(name, cap):
        def prepare(p, run, _):
            grant = grants.status()[cap]
            if not grant:
                raise ToolError(f"Connect {cap} using accounts.connect.")
            calendar_query = None
            if name == "calendar.events" and p.page_token:
                with calendar_lock:
                    calendar_query = calendar_pages.get((grant, p.page_token))
                if calendar_query is None:
                    raise ToolError("Start a new calendar listing to get a current page token.")
            method, url, kwargs = _plan(name, p, calendar_query=calendar_query)

            def execute():
                token = grants.access(cap, grant, run)
                headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
                status, data = request(
                    method, url, run, mutation=method == "POST", headers=headers, **kwargs
                )
                if status == 401:
                    grants.invalidate(cap, grant)
                    raise ToolError(f"Authorization expired or revoked. Reconnect {cap}.")
                if status == 403:
                    raise ToolError("Provider denied access. Check permissions or rate limits.")
                if status == 429:
                    raise ToolError("Provider rate limit reached. Try again later.")
                if status not in (200, 201):
                    raise ToolError(f"Provider rejected the request (HTTP {status}).")
                if data is None and method == "POST":
                    raise ToolError("Delivery uncertain. Check the service before retrying.")
                result = _output(name, data)
                if name == "calendar.events":
                    next_token = result["next_page_token"]
                    if isinstance(next_token, str) and 0 < len(next_token) <= 2048:
                        key = grant, next_token
                        original_query = kwargs["params"].copy()
                        original_query.pop("pageToken", None)
                        with calendar_lock:
                            calendar_pages[key] = original_query
                            calendar_pages.move_to_end(key)
                            if len(calendar_pages) > 64:
                                calendar_pages.popitem(last=False)
                return result

            preview = {
                "service": cap,
                "grant_id": grant,
                "method": method,
                "url": url,
                "input": p.model_dump(exclude_none=True),
            }
            return Action(preview, execute)

        return prepare

    required = Permission.APPROVAL
    tools = [
        Tool(
            "accounts.status",
            "Inspect local OAuth connections.",
            Arguments,
            Permission.SAFE,
            lambda p, r, s: Action({}, grants.status),
        ),
        Tool(
            "accounts.connect",
            "Authorize one account capability in your browser.",
            Capability,
            required,
            connect,
            timeout=300,
        ),
        Tool(
            "accounts.disconnect",
            "Forget one locally stored OAuth grant.",
            Capability,
            required,
            disconnect,
        ),
    ]
    for name, cap, schema, desc in (
        ("github.repositories", "github", Page, "List repositories accessible to the account."),
        ("github.repository", "github", Repository, "Read repository information."),
        ("github.issues", "github", Item, "List issues or read one by number."),
        ("github.pulls", "github", Item, "List pull requests or read one by number."),
        ("github.commits", "github", Collection, "List recent commits on the default branch."),
        ("github.branches", "github", Collection, "List repository branches and their heads."),
        ("calendar.events", "calendar.read", GooglePage, "List upcoming primary calendar events."),
        ("calendar.create", "calendar.write", CreateEvent, "Create a primary calendar event."),
        ("email.list", "email.read", GooglePage, "List Gmail message IDs."),
        ("email.metadata", "email.read", MailId, "Read selected Gmail message headers."),
        ("email.send", "email.send", Mail, "Send the exact reviewed email through Gmail."),
    ):
        tools.append(Tool(name, desc, schema, required, remote(name, cap)))
    return tuple(tools)
