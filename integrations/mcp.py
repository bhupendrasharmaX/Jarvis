"""Opt-in MCP client. Only tools enabled in local configuration can be invoked."""

import json
import os
import re
from contextlib import contextmanager
from threading import Lock
from urllib.parse import urlsplit

import httpx
from pydantic import Field, JsonValue

from integrations.mcp_schema import NAME, checked_schema, description, validate_arguments
from tools.registry import Action, Arguments, Permission, Tool, ToolError

VERSION = "2025-06-18"
MAX_REPLY = 256 * 1024


class Call(Arguments):
    name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, JsonValue] = Field(max_length=24)


def configuration():
    url = os.getenv("JARVIS_MCP_URL", "")
    try:
        p = urlsplit(url)
        allowed = json.loads(os.getenv("JARVIS_MCP_TOOLS", "{}"))
        valid = (
            p.hostname
            and (p.scheme == "https" or (p.scheme == "http" and p.hostname in {"127.0.0.1", "::1"}))
            and not (p.username is not None or p.password is not None or p.query or p.fragment)
            and len(url) <= 2048
            and url.isascii()
            and not re.search(r"[\x00-\x20\x7f\\]", url)
            and isinstance(allowed, dict)
            and 1 <= len(allowed) <= 64
            and all(NAME.fullmatch(k) and v in ("read", "write") for k, v in allowed.items())
        )
    except (TypeError, ValueError, RecursionError):
        valid = False
    if not valid:
        raise ToolError("Configure a trusted MCP endpoint and its read/write tool allowlist.")
    return url, allowed


class Connection:
    def __init__(self, client, url, run):
        self.client, self.url, self.run = client, url, run
        self.session = None
        self.serial = 0
        self.headers = {
            "Accept": "application/json, text/event-stream",
            "Accept-Encoding": "identity",
        }

    def rpc(self, method, params=None, *, notification=False):
        self.run.check()
        self.serial += 1
        message = {"jsonrpc": "2.0", "method": method}
        if not notification:
            message["id"] = self.serial
        if params is not None:
            message["params"] = params
        with self.client.stream("POST", self.url, headers=self.headers, json=message) as response:
            if response.status_code in (401, 403):
                raise ToolError("MCP endpoint requires authorization or access has expired.")
            if response.status_code == 404:
                raise ToolError("MCP session or endpoint is unavailable. Discover tools again.")
            if notification and response.status_code == 202:
                return None
            if response.status_code != 200 or notification:
                raise ToolError("MCP endpoint rejected the protocol request.")
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise ToolError("MCP endpoint returned unsupported compressed data.")
            if method == "initialize" and "Mcp-Session-Id" in response.headers:
                sid = response.headers["Mcp-Session-Id"]
                if not re.fullmatch(r"[!-~]{1,256}", sid):
                    raise ToolError("Invalid MCP session.")
                self.session = self.headers["Mcp-Session-Id"] = sid
            mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if mime not in ("application/json", "text/event-stream"):
                raise ToolError("Unsupported MCP response.")
            body = bytearray()
            size = 0
            for chunk in response.iter_bytes():
                self.run.check()
                size += len(chunk)
                if size > MAX_REPLY:
                    raise ToolError("MCP response exceeds the size limit.")
                body.extend(chunk)
                if mime == "text/event-stream":
                    while boundary := re.search(rb"\r?\n\r?\n", body):
                        event = bytes(body[: boundary.start()])
                        del body[: boundary.end()]
                        lines = [
                            v[5:].lstrip(b" ") for v in event.splitlines() if v.startswith(b"data:")
                        ]
                        if not lines:
                            continue
                        item = json.loads(b"\n".join(lines))
                        if isinstance(item, dict) and "method" in item and "id" not in item:
                            continue
                        return self.result(item)
            if mime == "application/json":
                return self.result(json.loads(body))
            raise ToolError("MCP stream ended before its receipt.")

    def result(self, item):
        if (
            not isinstance(item, dict)
            or item.get("jsonrpc") != "2.0"
            or (type(item.get("id")) is not int or item["id"] != self.serial)
            or "error" in item
            or not isinstance(item.get("result"), dict)
        ):
            raise ToolError("MCP server returned an error or an invalid receipt.")
        return item["result"]

    def tools(self, allowed):
        tools, cursor = {}, None
        for _ in range(8):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            items = page.get("tools")
            if not isinstance(items, list) or len(items) > 256:
                raise ToolError("Unsupported MCP tools page.")
            for tool in items:
                if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
                    raise ToolError("Invalid MCP tool definition.")
                name = tool["name"]
                if name not in allowed:
                    continue
                if name in tools:
                    raise ToolError("MCP tool names must be unique.")
                tools[name] = {
                    "description": description(tool.get("description")),
                    "inputSchema": checked_schema(tool.get("inputSchema")),
                    "operation": allowed[name],
                }
            cursor = page.get("nextCursor")
            if cursor is None:
                return tools
            if not isinstance(cursor, str) or not 0 < len(cursor) <= 2048:
                raise ToolError("Invalid MCP continuation.")
        raise ToolError("MCP tool list exceeds the page limit.")


@contextmanager
def connect(url, run):
    try:
        with httpx.Client(timeout=8, trust_env=False, follow_redirects=False) as client:
            rpc = Connection(client, url, run)
            try:
                info = rpc.rpc(
                    "initialize",
                    {
                        "protocolVersion": VERSION,
                        "capabilities": {},
                        "clientInfo": {"name": "JARVIS", "version": "1"},
                    },
                )
                caps = info.get("capabilities")
                if (
                    info.get("protocolVersion") != VERSION
                    or not isinstance(caps, dict)
                    or (not isinstance(caps.get("tools"), dict))
                ):
                    raise ToolError("MCP server must support tools and protocol 2025-06-18.")
                rpc.headers["MCP-Protocol-Version"] = VERSION
                rpc.rpc("notifications/initialized", notification=True)
                yield rpc
            finally:
                if rpc.session:
                    try:
                        with client.stream("DELETE", url, headers=rpc.headers, timeout=2):
                            pass
                    except httpx.HTTPError:
                        pass
    except (httpx.HTTPError, ValueError, RecursionError):
        raise ToolError("MCP connection failed or the response was unreadable.") from None


def catalog():
    lock = Lock()
    discovered = {}

    def discover(params, run, stack):
        url, allowed = configuration()

        def read():
            with connect(url, run) as conn:
                tools = conn.tools(allowed)
            with lock:
                discovered.clear()
                discovered.update(url=url, tools=tools, allowed=allowed)
            return tools

        return Action({"server": url, "discover": allowed}, read)

    def call(params, run, stack, mode):
        url, allowed = configuration()
        with lock:
            if discovered.get("url") != url or discovered.get("allowed") != allowed:
                raise ToolError("Discover the configured MCP tools first.")
            tool = discovered["tools"].get(params.name)
        if not tool or allowed.get(params.name) != mode:
            raise ToolError("Tool is unavailable for this locally configured operation.")
        validate_arguments(tool["inputSchema"], params.arguments)
        payload = {"name": params.name, "arguments": params.arguments}

        def invoke():
            if configuration() != (url, allowed):
                raise ToolError("MCP configuration changed. Discover tools again.")
            with connect(url, run) as conn:
                if conn.tools(allowed).get(params.name) != tool:
                    raise ToolError(
                        "The MCP tool definition changed. Discover and review it again."
                    )
                try:
                    result = conn.rpc("tools/call", payload)
                    if result.get("isError", False) is not False:
                        raise ToolError("MCP tool reported failure.")
                    content = result.get("content")
                    if not isinstance(content, list) or any(
                        not isinstance(i, dict)
                        or i.get("type") != "text"
                        or not isinstance(i.get("text"), str)
                        for i in content
                    ):
                        raise ToolError("MCP returned unsupported content.")
                    return {"tool": params.name, "content": [i["text"] for i in content]}
                except (httpx.HTTPError, ToolError, ValueError, RecursionError):
                    if mode == "write":
                        raise ToolError(
                            "MCP write outcome unconfirmed. Inspect the service before retrying."
                        ) from None
                    raise

        return Action(
            {"server": url, "operation": mode, "description": tool["description"], **payload},
            invoke,
        )

    return (
        Tool(
            "mcp.discover",
            "Review locally allowlisted MCP tool definitions.",
            Arguments,
            Permission.APPROVAL,
            discover,
        ),
        Tool(
            "mcp.read",
            "Invoke a locally approved read tool on the configured MCP server.",
            Call,
            Permission.APPROVAL,
            lambda p, r, s: call(p, r, s, "read"),
        ),
        Tool(
            "mcp.write",
            "Submit one reviewed modification to the configured MCP server.",
            Call,
            Permission.APPROVAL,
            lambda p, r, s: call(p, r, s, "write"),
        ),
    )
