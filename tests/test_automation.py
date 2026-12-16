import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import MagicMock

import pytest
from sqlalchemy import text

from automation.files import parts
from automation.windows import terminal
from core.orchestrator import Orchestrator
from database.store import Database
from tools.registry import Run, ToolError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows automation")


@pytest.fixture
def engine(tmp_path):
    pytest.importorskip("win32file")
    db = Database(tmp_path / "audit.sqlite3")
    db.open()
    approval = MagicMock(return_value=True)
    app = Orchestrator(db, approval)
    try:
        # Exercise the real grant path outside the excluded Windows AppData temp directory.
        with TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory) / "workspace"
            root.mkdir()
            app.grant_workspace(root)
            yield app, approval, root
    finally:
        db.close()


@pytest.mark.parametrize(
    "path",
    [
        "../bad",
        "a/../b",
        "C:/Windows",
        "a:ads",
        "\\\\server\\a",
        "NUL.txt",
        ".ssh/key",
        "a./b",
        "trailing ",
        "name~1.txt",
        "a//b",
        "x|y",
    ],
)
def test_paths(path):
    with pytest.raises(ToolError):
        parts(path)


def test_validation_and_denial(engine):
    app, approve, root = engine
    for tool, args in [
        ("powershell", {}),
        ("terminal.run", {"command": "cmd.exe"}),
        ("terminal.run", {"command": "hostname", "args": ["/c"]}),
        ("files.create", {"path": "a.txt", "content": "secret", "approved": True}),
        ("files.create", {"path": "a.py", "content": "code"}),
        ("files.read", {"path": "../audit.sqlite3"}),
    ]:
        with pytest.raises(ToolError):
            app.execute(tool, args, Event())
    approve.assert_not_called()
    approve.return_value = False
    with pytest.raises(ToolError, match="denied"):
        app.execute("files.create", {"path": "test.txt", "content": "secret"}, Event())
    assert not list(root.iterdir())
    with app.registry.db.session() as s:
        events = s.execute(text("SELECT tool,event FROM tool_audit")).all()
    assert ("files.create", "denied") in events
    assert "secret" not in repr(events)


def test_real_file_lifecycle(engine):
    app, approval, root = engine

    def call(name, **args):
        return app.execute("files." + name, args, Event())

    call("mkdir", path="notes")
    call("create", path="notes/test.txt", content="first")
    assert call("read", path="notes/test.txt") == "first"
    call("edit", path="notes/test.txt", content="second")
    assert call("list", path="notes")["entries"] == ["test.txt"]
    assert call("search", query="TEST")["entries"] == [str(Path("notes/test.txt"))]
    call("delete", path="notes/test.txt")
    assert not (root / "notes/test.txt").exists()
    assert approval.call_count == 4


def test_cancel_during_approval(engine):
    app, approval, root = engine
    cancel = Event()

    def revoke(*_):
        cancel.set()
        return True

    approval.side_effect = revoke
    with pytest.raises(ToolError, match="Cancelled"):
        app.execute("files.create", {"path": "a.txt", "content": "x"}, cancel)
    assert not (root / "a.txt").exists()


def test_link_rejected(engine):
    app, approval, root = engine
    private = root.parent / "private.txt"
    private.write_text("outside")
    os.link(private, root / "link.txt")
    with pytest.raises(ToolError):
        app.execute("files.edit", {"path": "link.txt", "content": "change"}, Event())
    approval.assert_not_called()
    assert private.read_text() == "outside"


def test_workspace_scope(engine):
    app, _, _ = engine
    app.revoke_workspace()
    with pytest.raises(ToolError, match="workspace"):
        app.execute("files.list", {"path": "root"}, Event())
    with pytest.raises(ToolError):
        app.grant_workspace(Path.home())


def test_scope_revoked_during_review(engine):
    app, approve, root = engine

    def revoke(*_):
        app.revoke_workspace()
        return True

    approve.side_effect = revoke
    with pytest.raises(ToolError, match="permission changed"):
        app.execute("files.mkdir", {"path": "later"}, Event())
    assert not (root / "later").exists()


def test_scan_discards_results_if_workspace_revoked(engine, monkeypatch):
    app, _, root = engine
    (root / "note.txt").touch()
    scandir = os.scandir

    def revoke_when_scan_starts(path):
        app.revoke_workspace()
        return scandir(path)

    monkeypatch.setattr(os, "scandir", revoke_when_scan_starts)
    with pytest.raises(ToolError, match="permission changed"):
        app.execute("files.list", {"path": "root"}, Event())


def test_approval_requires_an_explicit_boolean(engine):
    app, approve, root = engine
    approve.return_value = "yes"
    with pytest.raises(ToolError, match="denied"):
        app.execute("files.mkdir", {"path": "notes"}, Event())
    assert not (root / "notes").exists()


def test_target_cannot_be_swapped_during_review(engine):
    app, approve, root = engine
    target = root / "approved.txt"
    target.write_text("old")

    def swap(*_):
        with pytest.raises(OSError):
            target.rename(root / "moved.txt")
        return False

    approve.side_effect = swap
    with pytest.raises(ToolError, match="denied"):
        app.execute("files.delete", {"path": target.name}, Event())
    assert target.read_text() == "old"


def test_create_collision_after_approval(engine):
    app, approve, root = engine

    def collide(*_):
        (root / "new.txt").write_text("other writer")
        return True

    approve.side_effect = collide
    with pytest.raises(ToolError):
        app.execute("files.create", {"path": "new.txt", "content": "approved"}, Event())
    assert (root / "new.txt").read_text() == "other writer"


def test_no_dispatch_when_audit_fails(engine, monkeypatch):
    app, approve, root = engine
    original = app.registry._audit

    def fail(request, name, event):
        if event == "dispatching":
            raise OSError("unavailable")
        original(request, name, event)

    monkeypatch.setattr(app.registry, "_audit", fail)
    with pytest.raises(ToolError):
        app.execute("files.mkdir", {"path": "denied"}, Event())
    assert not (root / "denied").exists()


def test_expired_approval(engine, monkeypatch):
    app, approve, root = engine
    now = [100.0]
    monkeypatch.setattr("tools.registry.monotonic", lambda: now[0])

    def delayed(*_):
        now[0] += 120
        return True

    approve.side_effect = delayed
    with pytest.raises(ToolError, match="expired"):
        app.execute("files.create", {"path": "a.txt", "content": "x"}, Event())
    assert not (root / "a.txt").exists()


def test_real_command_and_failure(engine, monkeypatch):
    app, _, _ = engine
    assert app.execute("terminal.run", {"command": "hostname"}, Event()).strip()
    process = MagicMock()
    process.__enter__.return_value = process
    process.communicate.return_value = (b"", b"private")
    process.returncode = 1
    popen = MagicMock(return_value=process)
    monkeypatch.setattr("automation.windows.subprocess.Popen", popen)
    with pytest.raises(ToolError, match="code 1"):
        terminal([Path("C:/Windows/System32/hostname.exe")], Run(Event(), monotonic() + 5))
    assert popen.call_args.kwargs["shell"] is False


def test_window_outside_session_cannot_be_controlled(engine):
    app, approval, _ = engine
    with pytest.raises(ToolError, match="launched"):
        app.execute("windows.manage", {"pid": os.getpid(), "mode": "minimize"}, Event())
    approval.assert_not_called()


def test_denied_clipboard_never_opens(engine, monkeypatch):
    import win32clipboard

    app, approval, _ = engine
    monkeypatch.setattr(win32clipboard, "GetClipboardSequenceNumber", lambda: 12)
    opened = MagicMock()
    monkeypatch.setattr(win32clipboard, "OpenClipboard", opened)
    approval.return_value = False
    with pytest.raises(ToolError, match="denied"):
        app.execute("clipboard.read", {}, Event())
    opened.assert_not_called()


def test_new_dispatch_requires_new_decision(engine):
    app, approval, root = engine
    approval.side_effect = [True, False]
    app.execute("files.create", {"path": "first.txt", "content": "one"}, Event())
    with pytest.raises(ToolError, match="denied"):
        app.execute("files.create", {"path": "second.txt", "content": "two"}, Event())
    assert (root / "first.txt").read_text() == "one"
    assert not (root / "second.txt").exists()


def test_audit_survives_reopening_without_document_contents(engine):
    app, approve, _ = engine
    approve.return_value = False
    with pytest.raises(ToolError, match="denied"):
        app.execute("files.create", {"path": "private.txt", "content": "private note"}, Event())
    reopened = Orchestrator(app.registry.db, approve)
    events = reopened.registry.history()
    assert [row["event"] for row in events] == ["denied", "requested"]
    assert len({row["request"] for row in events}) == 1
    assert "private" not in repr(events)


def test_terminated_command_is_reaped(monkeypatch):
    import subprocess

    cancel = Event()
    process = MagicMock()
    process.__enter__.return_value = process
    process.poll.return_value = None

    def interrupt(timeout):
        cancel.set()
        raise subprocess.TimeoutExpired("command", timeout)

    process.communicate.side_effect = interrupt
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: process)
    with pytest.raises(ToolError, match="Cancelled"):
        terminal([Path("C:/Windows/System32/hostname.exe")], Run(cancel, monotonic() + 5))
    process.kill.assert_called_once()
    process.wait.assert_called_once()


def test_restricted_registration_never_prepares(engine):
    from tools.registry import Arguments, Permission, Registry, Tool

    app, approve, _ = engine
    prepare = MagicMock()
    tool = Tool("restricted", "Unavailable", Arguments, Permission.RESTRICTED, prepare)
    reg = Registry(app.registry.db, (tool,), approve, app.standard_user)
    with pytest.raises(ToolError, match="restricted"):
        reg.dispatch("restricted", {}, Event())
    prepare.assert_not_called()
    approve.assert_not_called()
