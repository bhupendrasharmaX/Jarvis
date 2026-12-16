from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from database.store import Database
from scheduler.local import LocalSchedules
from tools.registry import Action, Arguments, Denied, Permission, Registry, Tool, ToolError


@pytest.fixture
def profile(tmp_path):
    db = Database(tmp_path / "profile.db")
    db.open()
    schedules = LocalSchedules(db)
    approve = MagicMock(return_value=True)
    apps = Tool(
        "apps.list",
        "List apps",
        Arguments,
        Permission.SAFE,
        lambda p, r, s: Action({}, lambda: ["notepad"]),
    )
    registry = Registry(db, schedules.catalog() + (apps,), approve, lambda: None)
    try:
        yield db, registry, approve
    finally:
        db.close()


def test_wake_after_missed_reminders_and_restart(profile, monkeypatch):
    db, registry, _ = profile
    now = 1_800_000_000
    monkeypatch.setattr("scheduler.local.time", lambda: now)
    item = registry.dispatch(
        "reminders.create",
        {"due": "2026-01-01T10:00:00+05:30", "repeat": "daily", "message": "Review build"},
        Event(),
    )
    db.close()
    db.open()
    schedules = LocalSchedules(db)
    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(lambda _: schedules.tick(registry, Event()), range(2)))
    assert results.count("Review build") == 1
    assert schedules.listing()[0]["due"] > schedules.history()[0]["finished"]
    assert len(schedules.history()) == 1
    registry.dispatch("schedules.remove", {"id": item["id"]}, Event())
    assert not schedules.listing() and not schedules.history()


def test_idle_scheduler_does_not_attempt_a_database_write(profile):
    db, registry, _ = profile
    schedules = LocalSchedules(db)
    statements = []

    def record(_, __, statement, *args):
        statements.append(statement.split()[0])

    event.listen(db._engine, "before_cursor_execute", record)
    try:
        assert schedules.tick(registry, Event()) is None
    finally:
        event.remove(db._engine, "before_cursor_execute", record)
    assert statements == ["SELECT"]


def test_only_read_only_diagnostics_can_be_scheduled(profile):
    db, registry, approve = profile
    due = "2020-01-01T00:00:00Z"
    with pytest.raises(ToolError):
        registry.dispatch("schedules.create", {"due": due, "tool": "email.send"}, Event())
    with pytest.raises(ToolError):
        registry.dispatch("schedules.create", {"due": "2020-01-01", "tool": "apps.list"}, Event())
    approve.assert_not_called()
    approve.return_value = False
    with pytest.raises(Denied):
        registry.dispatch("schedules.create", {"due": due, "tool": "apps.list"}, Event())
    assert not LocalSchedules(db).listing()
    approve.return_value = True
    registry.dispatch("schedules.create", {"due": due, "tool": "apps.list"}, Event())
    schedules = LocalSchedules(db)
    assert "notepad" in schedules.tick(registry, Event())
    assert schedules.tick(registry, Event()) is None
    assert schedules.listing()[0]["state"] == "finished"


def test_shutdown_during_diagnostic_leaves_occurrence_pending(profile, monkeypatch):
    db, registry, _ = profile
    registry.dispatch(
        "schedules.create", {"due": "2020-01-01T00:00:00Z", "tool": "apps.list"}, Event()
    )
    schedules = LocalSchedules(db)
    stop = Event()
    dispatch = registry.dispatch

    def dispatch_on_shutdown(name, arguments, cancel):
        stop.set()
        return dispatch(name, arguments, cancel)

    with monkeypatch.context() as patch:
        patch.setattr(registry, "dispatch", dispatch_on_shutdown)
        assert schedules.tick(registry, stop) is None

    assert schedules.listing()[0]["state"] == "active"
    assert schedules.history() == []
    assert schedules.tick(registry, Event()) == "Available applications: notepad"
    assert len(schedules.history()) == 1
