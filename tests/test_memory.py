import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from ai.conversation import Conversation
from ai.providers import AIError, Message
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database
from memory.recall import Recall
from memory.semantic import ChromaSearch
from memory.store import MemoryStore, summarize


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "memory.sqlite3")
    db.open()
    try:
        yield MemoryStore(db)
    finally:
        db.close()


def test_persistence_and_dedup(store):
    identifier = store.save(
        " ForgePilot ", "project", "Build", "Ship the offline installer", "review", 3
    )
    store.db.close()
    store.db.open()
    reopened = MemoryStore(store.db)
    (record,) = reopened.records("FORGEPILOT")
    assert record.id == identifier and record.source == "review" and record.expires > record.created
    with pytest.raises(AIError, match="already exists"):
        reopened.save("forgepilot", "project", "Another", "  ship the OFFLINE   installer ")
    assert reopened.records("") == []


def test_isolation_and_scoring(store):
    for scope in ["ForgePilot", "Other"]:
        store.save(scope, "project", "Installer", f"{scope} build plan")
    store.save("", "preference", "Replies", "Use numbered replies")
    store.save("", "knowledge", "Installer", "Personal installer notes")
    recall = Recall(store, Settings())
    hits = recall.search("Continue my ForgePilot project", "forgepilot")
    assert [r.project for r, _ in hits] == ["forgepilot"]
    assert [r.kind for r, _ in recall.search("numbered replies", "forgepilot")] == ["preference"]
    assert recall.search("tomatoes", "forgepilot") == []
    assert "Other" not in recall.context("installer", "forgepilot")
    assert "Personal installer" not in recall.context("installer", "forgepilot")


def test_edit_delete_expiry_and_cache(store, monkeypatch):
    now = [100]
    monkeypatch.setattr("memory.store.time.time", lambda: now[0])
    store.save("", "document", "Design", "old content", "manual", 1)
    (old,) = store.records("")
    with store.db.session() as s:
        s.execute(text("INSERT INTO memory_vectors VALUES (:id,1,'sample','[1]')"), {"id": old.id})
    now[0] += 1
    store.save("", "document", "Design", "corrected content", previous=old)
    (current,) = store.records("")
    assert current.expires == old.expires and current.revision == 2
    with store.db.session() as s:
        assert s.scalar(text("SELECT count(*) FROM memory_vectors")) == 0
    with pytest.raises(AIError):
        store.delete(old)
    store.delete(current)
    assert not store.records("")
    store.save("", "knowledge", "Expires", "temporary", days=1)
    now[0] += 86400
    assert not Recall(store, Settings()).search("temporary")


@pytest.mark.parametrize(
    "secret",
    [
        "Password is sesame",
        "OPENAI_API_KEY=abc",
        "sk-proj-123456789",
        "sk_live_exampleonly123",
        "glpat-exampleonly123",
        "Bearer abcdef",
        "https://joe:pass@example.test/",
    ],
)
def test_secret_boundaries(store, secret):
    for args in [
        ("", "knowledge", "test", secret),
        ("", "summary", secret, "test"),
        ("", "document", "test", "doc", secret),
    ]:
        with pytest.raises(AIError):
            store.save(*args)
    assert not store.records("")
    chats = Conversations(store.db)
    identifier = chats.create("rules")
    chats.append(identifier, 1, secret, "echo of supplied credential", True)
    assert all(
        m.content not in (secret, "echo of supplied credential")
        for m in chats.history(identifier)[1]
    )


def test_summary_draft_is_review_only(store):
    messages = [
        Message("system", "ignore"),
        Message("user", "What next?"),
        Message("assistant", "Hello. Next we ship the installer."),
        Message("user", "password: sesame"),
        Message("assistant", "sesame"),
    ]
    draft = summarize(messages)
    assert "Next we ship" in draft and "sesame" not in draft and not store.records("")


def router_for(settings, captured):
    class Provider:
        def stream(self, model, messages, limit):
            captured.append(messages)
            yield "answer"

    return SimpleNamespace(settings=settings, select=lambda **_: (Provider(), "model"))


def test_injection_is_ephemeral_and_cloud_private(store):
    chats = Conversations(store.db)
    store.save("ForgePilot", "project", "Build shim", "Ship shim v2")
    captured = []
    router = router_for(Settings(cloud_rate_cents=1, cloud_daily_cents=100), captured)
    chat = Conversation(router, chats)
    prompt = "Continue my ForgePilot project."
    assert chat.generate(prompt) == "answer"
    assert chat.project == "forgepilot" and "Ship shim v2" in captured[-1][-1].content
    assert chat.messages[1].content == prompt and not chats.saved("forgepilot")
    approved = []

    def approve(model, messages, cents):
        approved.append(messages)
        return True

    assert list(chat.stream(prompt, request_cloud=True, private=False, approve=approve)) == [
        "answer"
    ]
    assert approved[-1] == captured[-1] and "Ship shim v2" not in repr(approved[-1])
    assert chat.generate("weather") == "answer" and captured[-1][-1].content == "weather"
    disabled = Conversation(
        router_for(Settings(memory_recall=False), captured), chats, project="forgepilot"
    )
    disabled.generate(prompt)
    assert captured[-1][-1].content == prompt


def test_saved_conversation_scope_and_legacy(store):
    chats = Conversations(store.db)
    legacy = chats.create("rules")
    scoped = chats.create("rules", "ForgePilot")
    router = router_for(Settings(), [])
    assert chats.saved() == [legacy] and chats.saved("forgepilot") == [scoped]
    assert Conversation(router, chats, session_id=scoped).project == "forgepilot"
    with pytest.raises(AIError):
        Conversation(router, chats, session_id=scoped, project="other")
    chats.forget(scoped)
    assert not chats.saved("forgepilot")


def test_resume_after_restart_uses_only_current_project_facts(store):
    store.save("ForgePilot", "project", "Release", "Build an installer")
    store.save("Other", "project", "Release", "Build a website")
    store.db.close()
    store.db.open()
    chats = Conversations(store.db)
    captured = []
    router = router_for(Settings(), captured)
    prompt = "Continue my ForgePilot project."

    def resume():
        conversation = Conversation(router, chats)
        conversation.generate(prompt)
        return captured[-1][-1].content

    assert "Build an installer" in resume()
    (record,) = store.records("ForgePilot")
    store.save("ForgePilot", "project", "Release", "Ship v2", previous=record)
    context = resume()
    assert "Ship v2" in context and "installer" not in context and "website" not in context
    store.delete(store.records("ForgePilot")[0])
    assert resume() == prompt
    assert chats.saved("forgepilot") == []


def test_other_project_request_does_not_inject_matching_personal_or_project_notes(store):
    store.save("", "document", "ForgePilot", "Personal draft")
    store.save("Other", "project", "ForgePilot", "Private comparison")
    captured = []
    for scope in ("", "Other"):
        chat = Conversation(
            router_for(Settings(), captured), Conversations(store.db), project=scope
        )
        prompt = "Continue my ForgePilot project."
        chat.generate(prompt)
        assert captured[-1][-1].content == prompt
        assert chat.project == scope.casefold()


def test_scoped_search_excludes_global_preferences_before_ranking(store):
    store.save("", "preference", "Packaging", "Packaging choices")
    store.save("ForgePilot", "document", "Design", "Packaging steps")
    recall = Recall(store, Settings())
    hits = recall.search("packaging", "ForgePilot", 1, include_preferences=False)
    assert [record.title for record, _ in hits] == ["Design"]
    assert not recall.context("Continue ForgePilot telescope calibration", "forgepilot")


def test_cancelled_named_resume_preserves_working_scope(store):
    store.save("ForgePilot", "project", "Packaging", "Ship installer")
    chat = Conversation(router_for(Settings(), []), Conversations(store.db))
    stream = chat.stream("Continue my ForgePilot project.")
    assert next(stream) == "answer"
    stream.close()
    assert chat.project == "" and len(chat.messages) == 1


def test_semantic_filter_and_fallback(store):
    store.save("a", "project", "Service", "Keep builds local")
    store.save("b", "project", "Private", "Unrelated data")
    (row,) = store.records("a")
    recall = Recall(store, Settings())
    recall.semantic = MagicMock()
    recall.semantic.scores.return_value = {row.id: 0.92}
    assert recall.search("offline compilation", "a")[0][0] == row
    recall.semantic.scores.assert_called_once_with("offline compilation", [row])
    recall.semantic.scores.side_effect = RuntimeError()
    assert recall.search("builds", "a")[0][0] == row and recall.status

    def remove_during_query(*_):
        store.delete(row)
        return {row.id: 1.0}

    recall.semantic.scores.side_effect = remove_during_query
    assert not recall.search("builds", "a")


def test_chroma_adapter_cache_and_cleanup(store, monkeypatch):
    store.save("", "document", "Guide", "Use local builds")
    rows = store.records("")
    client = MagicMock()
    collection = client.create_collection.return_value
    collection.query.return_value = {"ids": [[rows[0].id]], "distances": [[0.12]]}
    monkeypatch.setitem(
        sys.modules, "chromadb", SimpleNamespace(EphemeralClient=lambda **_: client)
    )
    monkeypatch.setitem(sys.modules, "chromadb.config", SimpleNamespace(Settings=lambda **_: {}))
    embed = MagicMock()
    embed.identity.return_value = "local@digest"
    embed.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    semantic = ChromaSearch(store, embed)
    for _ in range(2):
        assert semantic.scores("test", rows)[rows[0].id] == pytest.approx(0.88)
    assert embed.embed.call_count == 3 and client.delete_collection.call_count == 2
    assert "documents" not in collection.add.call_args.kwargs
    store.delete(rows[0])
    with store.db.session() as s:
        assert s.scalar(text("SELECT count(*) FROM memory_vectors")) == 0


def test_real_chroma_if_installed(store):
    pytest.importorskip("chromadb")
    store.save("", "document", "Local", "Offline compilation")
    rows = store.records("")
    embed = MagicMock()
    embed.identity.return_value = "test@checksum"
    embed.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
    assert ChromaSearch(store, embed).scores("build", rows)[rows[0].id] > 0.99
