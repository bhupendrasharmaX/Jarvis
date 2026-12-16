import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError

from ai.conversation import Conversation
from ai.providers import AIError, Message, Ollama, OpenAIProvider
from ai.router import ModelRouter
from app.cli import main
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Conversations]:
    db = Database(tmp_path / "chat.sqlite")
    db.open()
    try:
        yield Conversations(db)
    finally:
        db.close()


def response(content: str, done: bool) -> str:
    return json.dumps({"message": {"content": content}, "done": done}) + "\n"


@contextmanager
def ollama(lines: str = "", remote: bool = False):
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": name, "details": {"format": "gguf"}} for name in ("small", "large")
                    ]
                },
            )
        if request.url.path == "/api/show":
            return httpx.Response(
                200,
                json={
                    "details": {"format": "gguf"},
                    "capabilities": ["completion"],
                    "remote_host": remote,
                },
            )
        assert request.url.path == "/api/chat"
        requests.append(json.loads(request.content))
        return httpx.Response(200, text=lines)

    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handle)) as client:
        yield Ollama(client), requests


def test_stream_and_resume(store: Conversations) -> None:
    with ollama(response("hel", False) + response("lo", True)) as (local, calls):
        router = ModelRouter(Settings(local_model="small", complex_model="large"), local, None)
        identifier = store.create("System rules")
        chat = Conversation(router, store, session_id=identifier)
        assert list(chat.stream("Question", complex_task=True)) == ["hel", "lo"]
        assert calls[0]["model"] == "large"
        resumed = Conversation(router, store, session_id=identifier)
        assert resumed.generate("Again") == "hello"
        assert calls[-1]["messages"] == [
            {"role": role, "content": content}
            for role, content in [
                ("system", "System rules"),
                ("user", "Question"),
                ("assistant", "hello"),
                ("user", "Again"),
            ]
        ]
        assert calls[-1]["model"] == "small"


@pytest.mark.parametrize("saved", [True, False])
def test_context_retains_only_the_fitting_suffix_of_complete_turns(store, saved):
    turns = [("old", "reply"), ("wide", "न" * 5500), ("recent", "detail")]
    with ollama(response("answer", True)) as (local, calls):
        identifier = store.create("system") if saved else None
        chat = Conversation(
            ModelRouter(Settings(local_model="small", memory_recall=False), local, None),
            store,
            session_id=identifier,
            system="system",
        )
        for sequence, (prompt, reply) in enumerate(turns, 1):
            if saved:
                store.append(identifier, sequence, prompt, reply, True)
            else:
                chat.messages.extend((Message("user", prompt), Message("assistant", reply)))
        if saved:
            store.append(identifier, 4, "interrupted", "partial", False)

        assert chat.generate("continue") == "answer"
        assert [message["content"] for message in calls[0]["messages"]] == [
            "system",
            "recent",
            "detail",
            "continue",
        ]
        if saved:
            sequence, transcript = store.history(identifier)
            assert sequence == 5
        else:
            transcript = chat.messages
        assert [message.content for message in transcript[1:7]] == [
            content for turn in turns for content in turn
        ]


@pytest.mark.parametrize("lines", [response("partial", False), "invalid\n", '{"error":"secret"}\n'])
def test_invalid_stream(store: Conversations, lines: str) -> None:
    with ollama(lines) as (local, _):
        identifier = store.create("system")
        chat = Conversation(
            ModelRouter(Settings(local_model="small"), local, None), store, session_id=identifier
        )
        with pytest.raises(AIError) as error:
            chat.generate("question")
        assert "secret" not in str(error.value)
        seq, history = store.history(identifier)
        assert seq == 1 and len(history) == 1


def test_remote_model_rejected(store: Conversations) -> None:
    with ollama(remote=True) as (local, calls):
        chat = Conversation(ModelRouter(Settings(local_model="small"), local, None), store)
        with pytest.raises(AIError, match="local GGUF"):
            chat.generate("question")
        assert calls == []


def test_disconnected(store: Conversations) -> None:
    def offline(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sensitive connection details")

    with httpx.Client(
        base_url="http://localhost", transport=httpx.MockTransport(offline)
    ) as client:
        chat = Conversation(ModelRouter(Settings(), Ollama(client), None), store)
        with pytest.raises(AIError, match="discovery failed"):
            chat.generate("hello")


def test_local_model_preferences() -> None:
    with ollama() as (local, _):
        router = ModelRouter(Settings(local_model="small", complex_model="missing"), local, None)
        assert router.select(complex_task=True, request_cloud=False, private=True)[1] == "small"
        router = ModelRouter(Settings(local_model="missing"), local, None)
        with pytest.raises(AIError, match="unavailable"):
            router.select(complex_task=False, request_cloud=False, private=False)


@pytest.mark.parametrize(
    "overrides",
    [
        {"local_only": True},
        {"cloud_enabled": False},
        {"cloud_daily_cents": 0},
        {"cloud_rate_cents": 0},
        {"openai_model": None},
    ],
)
def test_cloud_gates(store: Conversations, overrides: dict) -> None:
    remote = MagicMock()
    settings = Settings(
        **(
            {
                "local_only": False,
                "cloud_enabled": True,
                "cloud_daily_cents": 5,
                "cloud_rate_cents": 1,
                "openai_model": "test",
            }
            | overrides
        )
    )
    chat = Conversation(ModelRouter(settings, MagicMock(), remote), store)
    with pytest.raises(AIError):
        list(chat.stream("hello", request_cloud=True, private=False, approve=lambda *_: True))
    remote.stream.assert_not_called()


def test_cloud_budget_consent_and_privacy(store: Conversations) -> None:
    settings = Settings(
        local_only=False,
        cloud_enabled=True,
        cloud_daily_cents=1,
        cloud_rate_cents=1,
        openai_model="test",
    )
    provider = MagicMock()
    provider.stream.return_value = (s for s in ["cloud"])
    chat = Conversation(ModelRouter(settings, MagicMock(), provider), store)
    with pytest.raises(AIError, match="disabled"):
        list(chat.stream("hello", request_cloud=True))
    with pytest.raises(AIError, match="approval"):
        list(chat.stream("hello", request_cloud=True, private=False))
    approve = MagicMock(return_value=True)
    assert list(chat.stream("hello", request_cloud=True, private=False, approve=approve)) == [
        "cloud"
    ]
    assert approve.call_args.args[1] == provider.stream.call_args.args[1]
    with pytest.raises(AIError, match="exhausted"):
        list(chat.stream("hello", request_cloud=True, private=False, approve=approve))
    provider.stream.assert_called_once()


def test_sdk_stream_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    factory = MagicMock()
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=factory))
    create = factory.return_value.__enter__.return_value.chat.completions.create
    chunk = SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content="hello"), finish_reason="stop")]
    )
    create.return_value.__enter__.return_value = [chunk]
    provider = OpenAIProvider("private-test-key")
    assert list(provider.stream("test", [], 10)) == ["hello"]
    assert create.call_args.kwargs["max_completion_tokens"] == 10
    create.side_effect = RuntimeError("private-test-key")
    with pytest.raises(AIError) as error:
        list(provider.stream("test", [], 10))
    assert "private-test-key" not in str(error.value)


def test_settings_validation() -> None:
    with pytest.raises(ValidationError):
        Settings(cloud_daily_cents=-1)
    with pytest.raises(ValidationError):
        Settings(ollama_port=0)
    assert "private-test-key" not in repr(Settings(openai_api_key="private-test-key"))


def test_cli_saved_chat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_PROFILE_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_LOCAL_MODEL", "unit:test")
    answers = iter(["Hello", "/quit"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    def handle(_: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "unit:test", "details": {"format": "gguf"}}]}
            )
        if request.url.path == "/api/show":
            return httpx.Response(
                200, json={"details": {"format": "gguf"}, "capabilities": ["completion"]}
            )
        assert request.url.path == "/api/chat"
        return httpx.Response(200, text=response("Hi", True))

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    assert main(["--models"]) == 0
    assert json.loads(capsys.readouterr().out) == ["unit:test"]
    assert main(["--chat", "--save"]) == 0
    output = capsys.readouterr().out.splitlines()
    identifier = output[0].split()[1]
    assert output[1] == "Hi"
    db = Database(Settings().database_path)
    db.open()
    try:
        _, history = Conversations(db).history(identifier)
        assert [m.content for m in history[1:]] == ["Hello", "Hi"]
    finally:
        db.close()
