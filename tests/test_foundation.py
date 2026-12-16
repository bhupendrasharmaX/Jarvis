import importlib
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from app.cli import main
from app.lifecycle import Application
from config.settings import Settings
from core.logging import application_log
from database.store import Database


@pytest.fixture(autouse=True)
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv("JARVIS_PROFILE_DIR", raising=False)
    monkeypatch.delenv("JARVIS_LOG_LEVEL", raising=False)


def test_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().database_path == tmp_path / "JARVIS/data/jarvis.sqlite3"
    Path(".env").write_text("JARVIS_LOG_LEVEL=DEBUG\n", encoding="utf-8")
    assert Settings().log_level == "DEBUG"
    monkeypatch.setenv("JARVIS_LOG_LEVEL", "WARNING")
    assert Settings().log_level == "WARNING"
    monkeypatch.setenv("JARVIS_LOG_LEVEL", "private-invalid-value")
    with pytest.raises(ValidationError):
        Settings()


def test_structured_log(tmp_path: Path) -> None:
    for _ in range(2):
        with application_log(tmp_path, "INFO") as logger:
            logger.debug("ignored")
            logger.info("ready")
    entries = [json.loads(line) for line in (tmp_path / "jarvis.log").read_text().splitlines()]
    assert [entry["event"] for entry in entries] == ["ready", "ready"]
    assert all(entry["level"] == "INFO" and entry["time"] for entry in entries)


def test_database_transactions(tmp_path: Path) -> None:
    db = Database(tmp_path / "nested folder/store.sqlite3")
    db.open()
    try:
        with db.session() as session:
            assert session.scalar(text("PRAGMA foreign_keys")) == 1
            assert session.scalar(text("PRAGMA journal_mode")) == "wal"
            session.execute(text("CREATE TABLE sample (id INTEGER)"))
            session.execute(text("INSERT INTO sample VALUES (1)"))
        with pytest.raises(ValueError), db.session() as session:
            session.execute(text("INSERT INTO sample VALUES (2)"))
            raise ValueError
    finally:
        db.close()
    db.open()
    try:
        with db.session() as session:
            assert session.scalars(text("SELECT id FROM sample")).all() == [1]
    finally:
        db.close()


def test_lifecycle(tmp_path: Path) -> None:
    application = Application(Database(tmp_path / "store"), logging.getLogger("test"))
    assert not application.health().healthy
    with pytest.raises(ValueError), application.run():
        assert application.running and application.health().healthy
        raise ValueError
    assert not application.running and not application.health().healthy
    with application.run():
        assert application.health().healthy


def test_failed_start_can_retry(tmp_path: Path) -> None:
    parent = tmp_path / "blocked"
    parent.touch()
    application = Application(Database(parent / "store"), logging.getLogger("test"))
    with pytest.raises(OSError), application.run():
        pytest.fail("startup should fail")
    assert not application.running and not application.health().healthy
    parent.unlink()
    with application.run():
        assert application.health().healthy


def test_cli_invalid_settings(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setenv("JARVIS_LOG_LEVEL", "sensitive-input")
    assert main(["--check"]) == 2
    error = capsys.readouterr().err
    assert "log_level" in error and "sensitive-input" not in error


def test_cli_bad_database(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    path = Settings().database_path
    path.parent.mkdir(parents=True)
    path.write_bytes(b"broken" * 100)
    assert main(["--check"]) == 1
    assert "failure" in capsys.readouterr().err


def test_module_entrypoint(tmp_path: Path) -> None:
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    result = subprocess.run(
        [sys.executable, "-m", "app", "--check"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    assert json.loads(result.stdout) == {"healthy": True, "database": "ready"}


def test_imports(tmp_path: Path) -> None:
    for name in (
        "app.__main__",
        "config",
        "core",
        "database",
        "ai",
        "voice",
        "memory",
        "vision",
        "automation",
        "tools",
        "agents",
        "integrations",
        "scheduler",
        "api",
        "ui",
        "security",
    ):
        importlib.import_module(name)
    assert list(tmp_path.iterdir()) == []
