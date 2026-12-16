import json
import logging
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import text

from agents.history import TaskHistory
from ai.providers import AIError
from app.cli import main
from app.desktop import DesktopService
from app.diagnostics import probe_cloud, probe_local
from app.profile import profile_lock
from app.startup import StartupError, startup
from config.settings import Settings
from core.logging import application_log
from database.conversations import Conversations
from database.snapshots import SnapshotError, backup, restore
from database.store import Database


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("JARVIS_PROFILE_DIR", str(tmp_path / "profile"))
    return Settings()


def test_snapshot_preserves_committed_wal_and_restore_saves_previous_database(profile, tmp_path):
    db = Database(profile.database_path)
    db.open()
    try:
        with db.session() as session:
            session.execute(text("CREATE TABLE notes (message TEXT)"))
            session.execute(text("INSERT INTO notes VALUES ('before')"))
        snapshot = tmp_path / "backup with spaces.sqlite3"
        backup(db.path, snapshot)
        with db.session() as session:
            session.execute(text("UPDATE notes SET message='after'"))
    finally:
        db.close()

    with pytest.raises(SnapshotError, match="already exists"):
        backup(db.path, snapshot)
    with pytest.raises(SnapshotError, match="outside"):
        backup(db.path, db.path)
    unrelated = tmp_path / "unrelated.sqlite3"
    with closing(sqlite3.connect(unrelated)) as other:
        other.execute("CREATE TABLE unrelated (id INTEGER)")
    with pytest.raises(SnapshotError, match="JARVIS backup"):
        restore(db.path, unrelated, profile.profile_dir / "backups")
    safety = restore(db.path, snapshot, profile.profile_dir / "backups")
    assert safety and safety.is_file()
    with closing(sqlite3.connect(safety)) as check:
        assert check.execute("SELECT message FROM notes").fetchone() == ("after",)
    db.open()
    try:
        with db.session() as session:
            assert session.scalar(text("SELECT message FROM notes")) == "before"
    finally:
        db.close()
    fresh = tmp_path / "new profile" / "jarvis.sqlite3"
    assert restore(fresh, snapshot, tmp_path / "backups") is None
    with closing(sqlite3.connect(fresh)) as check:
        assert check.execute("SELECT message FROM notes").fetchone() == ("before",)
    fresh.write_bytes(b"corrupt SQLite file")
    preserved = restore(fresh, snapshot, tmp_path / "backups")
    assert preserved and (preserved / fresh.name).read_bytes() == b"corrupt SQLite file"
    with closing(sqlite3.connect(fresh)) as check:
        assert check.execute("SELECT message FROM notes").fetchone() == ("before",)


def test_profile_lock_blocks_other_cli_then_recovers(profile, capsys):
    db = Database(profile.database_path)
    db.open()
    history = TaskHistory(db)
    history.start("review build", 1, 600)
    db.close()
    root = Path(__file__).resolve().parents[1]
    with profile_lock(profile.profile_dir):
        result = subprocess.run(
            [sys.executable, "-m", "app", "--check"],
            cwd=root,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=20,
        )
    assert result.returncode == 1 and "profile is in use" in result.stderr

    marker = profile.profile_dir / "session.unclean"
    marker.touch()
    assert main(["--check"]) == 0
    assert not marker.exists()
    assert json.loads(capsys.readouterr().out)["healthy"]
    db.open()
    try:
        assert history.recent()[0]["status"] == "interrupted"
    finally:
        db.close()
    assert "application.recovered" in (profile.profile_dir / "logs/jarvis.log").read_text()


@pytest.mark.parametrize("older_reservation", [None, 1])
def test_restore_preserves_current_cloud_spending(profile, tmp_path, older_reservation):
    db = Database(profile.database_path)
    db.open()
    snapshot = tmp_path / "older.sqlite3"
    try:
        if older_reservation is not None:
            Conversations(db).reserve(older_reservation, 10)
        backup(db.path, snapshot)
        Conversations(db).reserve(10 - (older_reservation or 0), 10)
    finally:
        db.close()

    restore(db.path, snapshot, profile.profile_dir / "backups")

    db.open()
    try:
        with pytest.raises(AIError, match="Daily cloud budget exhausted"):
            Conversations(db).reserve(1, 10)
    finally:
        db.close()


def test_offline_overrides_saved_opt_in_without_persisting(profile, capsys, monkeypatch):
    profile = profile.model_copy(
        update={"cloud_enabled": True, "local_only": False, "openai_model": "test"}
    )
    db = Database(profile.database_path)
    db.open()
    desktop = DesktopService(profile, db, offline=True)
    try:
        desktop.configure({"local_only": False, "cloud_enabled": True})
        assert desktop.settings.local_only
        assert not desktop.saved_settings.local_only
    finally:
        desktop.close()
        db.close()
    monkeypatch.setenv("JARVIS_OPENAI_API_KEY", "private-key")
    monkeypatch.setenv("JARVIS_OPENAI_MODEL", "test")
    monkeypatch.setenv("JARVIS_LOCAL_ENABLED", "false")
    client = Mock(side_effect=AssertionError("Network access attempted"))
    monkeypatch.setattr("app.diagnostics.httpx.Client", client)
    assert main(["--diagnostics", "--check-cloud", "--offline"]) == 0
    assert json.loads(capsys.readouterr().out)["openai"] == "disabled"
    client.assert_not_called()


def test_health_probes_use_only_expected_endpoints(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request)
        if request.url.host == "127.0.0.1":
            return httpx.Response(
                200, json={"models": [{"name": "local", "details": {"format": "gguf"}}]}
            )
        return httpx.Response(200, json={"data": [{"id": "cloud"}]})

    client = httpx.Client
    monkeypatch.setattr(
        "app.diagnostics.httpx.Client",
        lambda **options: client(transport=httpx.MockTransport(handler), **options),
    )
    settings = Settings(
        local_only=False,
        cloud_enabled=True,
        openai_model="cloud",
        openai_api_key="private-key",
        local_model="local",
    )
    assert probe_cloud(settings) == "configured, untested"
    assert calls == []
    assert probe_local(settings) == "ready"
    assert probe_cloud(settings, requested=True) == "ready"
    assert [str(request.url) for request in calls] == [
        "http://127.0.0.1:11434/api/tags",
        "https://api.openai.com/v1/models",
    ]
    assert "Authorization" not in calls[0].headers
    assert all(request.method == "GET" and not request.content for request in calls)


def test_errors_are_redacted_and_log_rotation_is_bounded(profile, capsys, monkeypatch):
    monkeypatch.setattr("app.cli._run", Mock(side_effect=RuntimeError("private-token")))
    assert main(["--check"]) == 1
    log = profile.profile_dir / "logs/jarvis.log"
    failure = [json.loads(line) for line in log.read_text().splitlines()][-1]
    stderr = capsys.readouterr().err
    assert failure["event"] == "application.failed" and failure["incident"] in stderr
    assert "private-token" not in log.read_text() + stderr
    with application_log(log.parent, "INFO") as logger:
        logger.handlers[0].maxBytes = 150
        for _ in range(10):
            logger.log(logging.INFO, "rotation.test")
    assert sorted(path.name for path in log.parent.iterdir()) == [
        "jarvis.log",
        "jarvis.log.1",
        "jarvis.log.2",
        "jarvis.log.3",
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows startup settings")
def test_startup_requires_opt_in_and_can_be_disabled(tmp_path, monkeypatch):
    import winreg

    registry = {}
    key = Mock()
    key.__enter__ = Mock(return_value=key)
    key.__exit__ = Mock(return_value=False)
    create = Mock(return_value=key)

    def read(*_):
        if "value" not in registry:
            raise FileNotFoundError
        return registry["value"], winreg.REG_SZ

    monkeypatch.setattr(winreg, "OpenKey", lambda *_: key)
    monkeypatch.setattr(winreg, "CreateKeyEx", create)
    monkeypatch.setattr(winreg, "QueryValueEx", read)
    monkeypatch.setattr(winreg, "SetValueEx", lambda *args: registry.update(value=args[-1]))
    monkeypatch.setattr(winreg, "DeleteValue", lambda *_: registry.pop("value"))
    assert startup("status", tmp_path) == "disabled"
    with pytest.raises(StartupError):
        startup("enable", None)
    create.assert_not_called()
    bundle = tmp_path / "install folder"
    bundle.mkdir()
    (bundle / "JARVIS.exe").touch()
    assert startup("enable", bundle) == "configured"
    assert registry["value"] == f'"{bundle / "JARVIS.exe"}"'
    assert startup("status", bundle) == "configured"
    assert startup("disable", bundle) == "disabled"
    assert startup("status", bundle) == "disabled"
