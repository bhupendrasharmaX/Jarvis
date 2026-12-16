import os
from threading import Event
from time import monotonic
from types import SimpleNamespace

import pytest

from app.desktop import DesktopService
from config.settings import Settings
from database.store import Database
from tools.registry import Run, ToolError


def test_agent_task_controls_and_history(tmp_path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from ui.desktop import Window

    app = QApplication.instance() or QApplication([])
    db = Database(tmp_path / "desktop.sqlite3")
    db.open()
    service = DesktopService(Settings(profile_dir=tmp_path), db)
    monkeypatch.setattr(service.local, "models", lambda: [])
    entered = Event()

    def run(request, cancel, progress):
        assert cancel is service.jobs.cancel
        progress("Reviewing system information")
        if request == "Prepare a system status report":
            return "Verified system report"
        if request == "Prepare and save a weekly development report":
            allowed = service.jobs.approve_tool(
                SimpleNamespace(name="files.create"),
                {"path": "report.md"},
                Run(cancel, monotonic() + 5),
            )
            if not allowed:
                raise ToolError("Approval denied.")
            return "Report saved"
        entered.set()
        assert cancel.wait(5)
        raise ToolError("Task cancelled.")

    task = {
        "id": "previous-run",
        "intent": "System report",
        "status": "completed",
        "summary": "Two steps verified",
        "events": [{"step": 1, "tool": "system.info", "status": "verified"}],
    }
    agent = SimpleNamespace(run=run, history=SimpleNamespace(recent=lambda: [task]))
    monkeypatch.setattr(service.orchestrator, "agent", agent, raising=False)
    window = Window(service)
    try:
        service.jobs.future.result(timeout=5)
        window.poll()
        window.nav.setCurrentRow(6)
        panel = window.automation
        panel.task_request.setCurrentText("Prepare a system status report")
        panel.run_task()
        service.jobs.future.result(timeout=5)
        window.poll()
        assert panel.task_log.toPlainText().splitlines() == [
            "Reviewing system information",
            "Verified system report",
        ]
        panel.task_request.setCurrentText("Prepare a weekly development report")
        panel.run_task()
        assert entered.wait(5)
        window.poll()
        assert window.stop_buttons[-1].isEnabled()
        assert "Verified system report" not in panel.task_log.toPlainText()
        window.stop_buttons[-1].click()
        service.jobs.future.result(timeout=5)
        window.poll()
        assert "Task cancelled." in panel.task_log.toPlainText()
        assert not window.active
        previews = []

        def reject(dialog):
            previews.append((dialog.text(), dialog.detailedText(), dialog.defaultButton().text()))
            return QMessageBox.StandardButton.No

        monkeypatch.setattr(QMessageBox, "exec", reject)
        panel.task_request.setCurrentText("Prepare and save a weekly development report")
        panel.run_task()
        deadline = monotonic() + 5
        while not service.jobs.future.done() and monotonic() < deadline:
            window.poll()
            service.jobs.cancel.wait(0.01)
        service.jobs.future.result(timeout=1)
        window.poll()
        assert len(previews) == 1
        prompt, details, default = previews[0]
        assert "files.create" in prompt and "report.md" in details and "No" in default
        assert "Approval denied." in panel.task_log.toPlainText()
        assert "Report saved" not in panel.task_log.toPlainText()
        window.nav.setCurrentRow(7)
        service.jobs.future.result(timeout=5)
        window.poll()
        history = window.agent_history.toPlainText()
        assert "previous-run" in history and "system.info   verified" in history
        assert "Two steps verified" in history
    finally:
        service.jobs.cancel.set()
        service.close()
        window.poll()
        window.close()
        app.processEvents()
        db.close()
