import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from unittest.mock import MagicMock

import pytest

from agents.report_tools import catalog
from automation.files import Files
from database.store import Database
from tools.registry import Denied, Registry, ToolError

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Uses native NTFS file handles")


@pytest.fixture
def workspace(tmp_path):
    pytest.importorskip("win32file")
    database = Database(tmp_path / "state.sqlite3")
    database.open()
    try:
        with TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            files = Files(root)
            approve = MagicMock(return_value=True)
            registry = Registry(database, catalog(files), approve, lambda: None)
            yield root, files, approve, registry
    finally:
        database.close()


def test_report_real_git_and_task_sources(workspace):
    root, _, approve, registry = workspace
    git = shutil.which("git")
    if not git:
        pytest.skip("Git required for real repository fixture")
    subprocess.run([git, "init", "--quiet"], cwd=root, check=True)
    subprocess.run(
        [
            git,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.org",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "core.hooksPath=NUL",
            "commit",
            "--quiet",
            "--allow-empty",
            "-m",
            "Deliver report",
        ],
        cwd=root,
        check=True,
    )
    (root / "TASKS.md").write_text(
        "- [x] Write specs\n- [ ] Review\n- [x] API key: private\n```md\n- [ ] Example\n```",
        encoding="utf-8",
    )
    commits = registry.dispatch("project.weekly_commits", {}, Event())
    assert commits["project"] == root.name
    assert len(commits["commits"]) == 1 and commits["commits"][0].endswith(" Deliver report")
    tasks = registry.dispatch("project.tasks", {}, Event())
    assert tasks["completed"] == ["Write specs"] and tasks["outstanding"] == ["Review"]
    approve.assert_called_once()


def test_scope_changes_and_rejected_approval(workspace):
    _, files, approve, registry = workspace
    approve.return_value = False
    with pytest.raises(Denied):
        registry.dispatch("project.weekly_commits", {}, Event())

    def revoke(*_):
        files.grant(None)
        return True

    approve.side_effect = revoke
    with pytest.raises(ToolError, match="permission changed"):
        registry.dispatch("project.weekly_commits", {}, Event())
    with pytest.raises(ToolError, match="workspace"):
        registry.dispatch("project.tasks", {}, Event())


def test_missing_sources_and_weekly_filter(workspace):
    root, _, _, registry = workspace
    assert "unavailable" in registry.dispatch("project.tasks", {}, Event())["note"]
    assert "unavailable" in registry.dispatch("project.weekly_commits", {}, Event())["note"]
    head = root / ".git" / "logs" / "HEAD"
    head.parent.mkdir(parents=True)
    now = int(time())
    lines = [
        (now, "commit: Accepted"),
        (now - 8 * 86400, "commit: Last month"),
        (now, "checkout: moving from branch to main"),
        (now, "commit: Password is private"),
    ]
    head.write_text(
        "".join(
            f"{'0' * 40} {i:040x} Tester <test@example.org> {stamp} +0000\t{msg}\n"
            for i, (stamp, msg) in enumerate(lines, 1)
        ),
        encoding="utf-8",
    )
    assert registry.dispatch("project.weekly_commits", {}, Event())["commits"] == [
        "000000000000 Accepted"
    ]
