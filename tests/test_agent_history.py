import pytest
from sqlalchemy import text

from agents.history import TaskHistory
from database.store import Database
from tools.registry import ToolError


@pytest.fixture
def db(tmp_path):
    store = Database(tmp_path / "tasks.sqlite3")
    store.open()
    try:
        yield store
    finally:
        store.close()


def test_history_persists_ordered_receipts(db):
    history = TaskHistory(db)
    first = history.start("Weekly report", 2, 60)
    history.event(first, 1, "project.tasks", "started")
    history.event(first, 1, "project.tasks", "verified")
    history.finish(first, "cancelled", "Cancelled after one verified step.")
    second = history.start("System status", 1, 60)
    db.close()
    db.open()
    recent = TaskHistory(db).recent()
    assert [row["id"] for row in recent] == [second, first]
    assert recent[0]["events"] == [] and recent[0]["status"] == "running"
    completed = recent[1]
    assert completed["summary"] == "Cancelled after one verified step."
    assert [event["status"] for event in completed["events"]] == ["started", "verified"]
    with pytest.raises(ToolError):
        history.event(first, 2, "project.tasks", "started")
    with pytest.raises(ToolError):
        history.finish(first, "completed", "Late outcome")


def test_interruption_view_does_not_steal_active_worker_completion(db, monkeypatch):
    clock = [100]
    monkeypatch.setattr("agents.history.time", lambda: clock[0])
    writer = TaskHistory(db)
    old = writer.start("Weekly report", 2, 5)
    current = writer.start("Weekly report", 2, 30)
    writer.event(old, 1, "project.weekly_commits", "started")
    clock[0] += 6
    viewer = TaskHistory(db)
    live, stale = viewer.recent()
    assert live["id"] == current and live["status"] == "running"
    assert stale["id"] == old and stale["status"] == "interrupted"
    writer.finish(old, "expired", "Timed out during review.")
    assert viewer.recent()[1]["status"] == "expired"


def test_history_limit_preserves_in_flight_tasks(db, monkeypatch):
    monkeypatch.setattr("agents.history.HISTORY_LIMIT", 2)
    history = TaskHistory(db)
    pending = history.start("Weekly report", 2, 60)
    for _ in range(4):
        task = history.start("System status", 1, 60)
        history.event(task, 1, "system.info", "verified")
        history.finish(task, "completed", "One verified step.")
    assert len(history.recent()) == 2
    history.finish(pending, "cancelled", "Cancelled during review.")
    with db.session() as session:
        assert session.scalar(text("SELECT count(*) FROM agent_events")) == 2
