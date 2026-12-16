import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import MagicMock

import pytest

from agents.engine import REPORT_FILE
from core.orchestrator import Orchestrator
from database.store import Database
from tools.registry import Cancelled, Denied, Expired, ResourceBusy, ToolError


@pytest.fixture
def project(tmp_path):
    pytest.importorskip("win32file")
    db = Database(tmp_path / "state.db")
    db.open()
    try:
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            approve = MagicMock(return_value=True)
            app = Orchestrator(db, approve)
            root = Path(folder)
            app.grant_workspace(root)
            (root / "TASKS.md").write_text("- [x] Release docs\n- [ ] Finish packaging")
            yield app, approve, root
    finally:
        db.close()


def test_report_generation_save_and_readback(project):
    app, approval, root = project
    log = []
    result = app.agent.run("Prepare and save a weekly development report", Event(), log.append)
    report = (root / REPORT_FILE).read_text(encoding="utf-8")
    assert report in result and "Finish packaging" in report and "Release docs" in report
    assert "reflog unavailable" in report
    assert [call.args[0].name for call in approval.call_args_list] == [
        "project.weekly_commits",
        "files.create",
    ]
    history = app.agent.history.recent()[0]
    assert history["status"] == "completed" and history["summary"] == "Verified 4/4 steps."
    assert "Finish packaging" not in repr(history)
    assert "files.read" in log[-1]


def test_cancel_during_approval(project):
    app, approve, root = project
    cancel = Event()

    def cancel_review(*args):
        cancel.set()
        return True

    approve.side_effect = cancel_review
    with pytest.raises(Cancelled):
        app.agent.run("Prepare and save a weekly development report", cancel)
    assert app.agent.history.recent()[0]["status"] == "cancelled"
    assert not (root / REPORT_FILE).exists()


def test_denied_share_stops_before_clipboard_access(project, monkeypatch):
    import win32clipboard

    app, approve, _ = project
    opened = MagicMock()
    monkeypatch.setattr(win32clipboard, "OpenClipboard", opened)
    approve.side_effect = [True, False]
    with pytest.raises(Denied):
        app.agent.run("Prepare and copy a weekly development report", Event())
    opened.assert_not_called()
    assert approve.call_args.args[1]["destination"] == "Windows clipboard"
    assert "Finish packaging" in approve.call_args.args[1]["replace_with"]
    assert app.agent.history.recent()[0]["status"] == "denied"


def test_temporary_read_failure_recovers_once(project, monkeypatch):
    app, _, _ = project
    dispatch = app.registry.dispatch
    calls = []

    def busy_once(name, *args, **kwargs):
        if name == "project.tasks":
            calls.append(name)
            if len(calls) == 1:
                raise ResourceBusy("Busy.")
        return dispatch(name, *args, **kwargs)

    monkeypatch.setattr(app.registry, "dispatch", busy_once)
    assert "Finish packaging" in app.agent.run("Prepare a weekly development report", Event())
    assert len(calls) == 2
    assert "retrying" in [event["status"] for event in app.agent.history.recent()[0]["events"]]


def test_invalid_receipt_stops_before_write(project, monkeypatch):
    app, _, root = project
    dispatch = app.registry.dispatch

    def malformed(name, *args, **kwargs):
        if name == "project.tasks":
            return {"completed": "unverified"}
        return dispatch(name, *args, **kwargs)

    monkeypatch.setattr(app.registry, "dispatch", malformed)
    with pytest.raises(ToolError, match="verify"):
        app.agent.run("Prepare and save a weekly development report", Event())
    assert not (root / REPORT_FILE).exists()
    assert app.agent.history.recent()[0]["status"] == "failed"


def test_total_deadline_bounds_approval(project, monkeypatch):
    app, approve, _ = project
    clock = [100.0]
    monkeypatch.setattr("agents.engine.monotonic", lambda: clock[0])
    monkeypatch.setattr("tools.registry.monotonic", lambda: clock[0])
    monkeypatch.setattr("agents.engine.TASK_SECONDS", 5)

    def delayed(tool, preview, run):
        assert run.deadline == 105
        clock[0] = 106
        return True

    approve.side_effect = delayed
    with pytest.raises(Expired):
        app.agent.run("Prepare a weekly development report", Event())
    assert app.agent.history.recent()[0]["status"] == "expired"


def test_step_limit_and_unknown_intent_never_dispatch(project, monkeypatch):
    app, approve, _ = project
    with pytest.raises(ToolError):
        app.agent.run("Send the report to everyone", Event())
    monkeypatch.setattr("agents.engine.MAX_STEPS", 1)
    with pytest.raises(Denied):
        app.agent.run("Prepare a system status report", Event())
    assert not app.registry.history()
    approve.assert_not_called()


def test_retry_budget_and_changed_workspace(project, monkeypatch):
    app, _, _ = project
    busy = MagicMock(side_effect=ResourceBusy("busy"))
    with monkeypatch.context() as patch:
        patch.setattr(app.registry, "dispatch", busy)
        with pytest.raises(ResourceBusy):
            app.agent.run("Prepare a weekly development report", Event())
    assert busy.call_count == 2

    def revoke_after_read(message):
        if "weekly_commits" in message and "verified" in message:
            app.revoke_workspace()

    with pytest.raises(Denied):
        app.agent.run("Prepare a weekly development report", Event(), revoke_after_read)
    assert app.agent.history.recent()[0]["summary"] == "Verified 1/2 steps."


def test_save_collision_preserves_original_and_stops(project):
    app, _, root = project
    (root / REPORT_FILE).write_text("Earlier report")
    with pytest.raises(ToolError, match="exists"):
        app.agent.run("Prepare and save a weekly development report", Event())
    assert (root / REPORT_FILE).read_text() == "Earlier report"
    assert app.agent.history.recent()[0]["summary"] == "Verified 2/4 steps."


@pytest.mark.skipif(sys.platform != "win32", reason="System report needs Windows automation")
def test_system_report_without_grant(tmp_path):
    db = Database(tmp_path / "system.sqlite3")
    db.open()
    try:
        approve = MagicMock()
        app = Orchestrator(db, approve)
        result = app.agent.run("Prepare a system status report", Event())
        assert "Windows" in result and "Processes observed:" in result
        approve.assert_not_called()
        assert app.agent.history.recent()[0]["summary"] == "Verified 2/2 steps."
    finally:
        db.close()


def test_approved_copy_checks_clipboard_content(project, monkeypatch):
    import win32clipboard

    app, _, _ = project
    buffer = []
    monkeypatch.setattr(win32clipboard, "OpenClipboard", lambda: None)
    monkeypatch.setattr(win32clipboard, "EmptyClipboard", buffer.clear)
    monkeypatch.setattr(win32clipboard, "SetClipboardText", lambda value, fmt: buffer.append(value))
    monkeypatch.setattr(win32clipboard, "GetClipboardData", lambda fmt: buffer[0])
    close = MagicMock()
    monkeypatch.setattr(win32clipboard, "CloseClipboard", close)
    result = app.agent.run("Prepare and copy a weekly development report", Event())
    assert buffer[0] in result and result.endswith("Verified clipboard copy.")
    close.assert_called_once()
