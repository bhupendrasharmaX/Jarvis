import json
from threading import Event
from unittest.mock import MagicMock

import httpx
import pytest

from database.store import Database
from integrations import mcp
from tools.registry import Denied, Registry, ToolError


@pytest.fixture
def integration(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_MCP_URL", "http://127.0.0.1:8000/mcp")
    monkeypatch.setenv("JARVIS_MCP_TOOLS", '{"lookup":"read","save":"write"}')
    schema = {"type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]}
    tools = [
        {"name": n, "description": "Read or create a note.", "inputSchema": schema}
        for n in ("lookup", "save", "unlisted")
    ]
    calls = []

    def handle(request):
        if request.method == "DELETE":
            assert request.headers["mcp-session-id"] == "demo"
            return httpx.Response(204)
        message = json.loads(request.content)
        calls.append(message)
        method = message["method"]
        if method != "initialize":
            assert request.headers["mcp-session-id"] == "demo"
            assert request.headers["mcp-protocol-version"] == mcp.VERSION
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "initialize":
            result = {
                "protocolVersion": mcp.VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "notes", "version": "1"},
            }
        elif method == "tools/list":
            result = {"tools": tools}
        else:
            assert method == "tools/call"
            msg = {
                "id": message["id"],
                "jsonrpc": "2.0",
                "result": {"content": [{"type": "text", "text": "ack"}]},
            }
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                content=f"event: message\r\ndata: {json.dumps(msg)}\r\n\r\n",
            )
        return httpx.Response(
            200,
            headers={"Mcp-Session-Id": "demo"},
            json={"jsonrpc": "2.0", "id": message["id"], "result": result},
        )

    transport = httpx.MockTransport(handle)
    client = httpx.Client
    monkeypatch.setattr(mcp.httpx, "Client", lambda **kw: client(transport=transport, **kw))
    database = Database(tmp_path / "audit.sqlite3")
    database.open()
    approve = MagicMock(return_value=True)
    try:
        yield Registry(database, mcp.catalog(), approve, lambda: None), approve, calls, tools
    finally:
        database.close()


def test_discovery_and_approval(integration):
    reg, approve, calls, _ = integration
    approve.return_value = False
    with pytest.raises(Denied):
        reg.dispatch("mcp.discover", {}, Event())
    assert not calls
    approve.return_value = True
    result = reg.dispatch("mcp.discover", {}, Event())
    assert set(result) == {"lookup", "save"}
    args = {"name": "save", "arguments": {"term": "write this"}}
    with pytest.raises(ToolError, match="operation"):
        reg.dispatch("mcp.read", args, Event())
    approve.return_value = False
    with pytest.raises(Denied):
        reg.dispatch("mcp.write", args, Event())
    assert len(calls) == 3
    approve.return_value = True
    assert reg.dispatch("mcp.write", args, Event())["content"] == ["ack"]
    assert calls[-1]["params"] == args
    assert approve.call_args.args[1]["arguments"] == {"term": "write this"}


def test_schema_changes_require_rediscovery(integration):
    reg, approve, calls, tools = integration
    reg.dispatch("mcp.discover", {}, Event())
    for fields in ({"term": True}, {"term": "ok", "extra": False}, {}):
        with pytest.raises(ToolError, match="schema"):
            reg.dispatch("mcp.read", {"name": "lookup", "arguments": fields}, Event())
    assert approve.call_count == 1
    tools[0]["description"] = "Changed operation."
    with pytest.raises(ToolError, match="changed"):
        reg.dispatch("mcp.read", {"name": "lookup", "arguments": {"term": "ok"}}, Event())
    assert all(m["method"] != "tools/call" for m in calls)
    tools[0]["inputSchema"]["properties"]["term"] = {"$ref": "https://example.com/schema"}
    with pytest.raises(ToolError, match="schema"):
        reg.dispatch("mcp.discover", {}, Event())


def test_mcp_disconnect_and_no_cleartext_remote(integration, monkeypatch):
    reg, _, calls, _ = integration
    monkeypatch.setenv("JARVIS_MCP_URL", "http://example.org/mcp")
    with pytest.raises(ToolError, match="trusted"):
        reg.dispatch("mcp.discover", {}, Event())
    assert not calls
    monkeypatch.setenv("JARVIS_MCP_URL", "http://127.0.0.1:8000/mcp")
    monkeypatch.setattr(mcp.httpx, "Client", MagicMock(side_effect=httpx.ConnectError("offline")))
    with pytest.raises(ToolError, match="connection failed"):
        reg.dispatch("mcp.discover", {}, Event())
