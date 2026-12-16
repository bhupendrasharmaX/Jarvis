import json
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.components import button, label


class AutomationPanel:
    def __init__(self, window, layout):
        self.window = window
        self.engine = window.service.orchestrator
        self.catalog = self.engine.registry.catalog()
        self.scope = label("File access disabled")
        layout.addWidget(self.scope)
        layout.addWidget(button("Grant workspace access…", self.choose))
        layout.addWidget(button("Revoke workspace access", self.revoke))
        tabs = QTabWidget()
        tabs.setAccessibleName("Automation mode")
        self.tabs = tabs
        layout.addWidget(tabs)
        agent_page = QWidget()
        tabs.addTab(agent_page, "Agent task")
        agent_layout = QVBoxLayout(agent_page)
        agent_layout.addWidget(
            label(
                "The granted workspace identifies the project. Review the report before sharing.",
                "caption",
            )
        )
        self.task_request = QComboBox()
        self.task_request.setEditable(True)
        self.task_request.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.task_request.setAccessibleName("Agent task request")
        self.task_request.addItems(
            [
                "Prepare a weekly development report",
                "Prepare and save a weekly development report",
                "Prepare and copy a weekly development report",
                "Prepare a system status report",
            ]
        )
        agent_layout.addWidget(self.task_request)
        agent_layout.addWidget(button("Run task", self.run_task, True))
        self.task_log = QPlainTextEdit()
        self.task_log.setReadOnly(True)
        self.task_log.setAccessibleName("Agent task progress and result")
        self.task_log.setPlaceholderText("Task progress and final report")
        agent_layout.addWidget(self.task_log)
        tool_page = QWidget()
        tabs.addTab(tool_page, "Single tool")
        layout = QVBoxLayout(tool_page)
        self.selector = QComboBox()
        self.selector.setAccessibleName("Automation tool")
        self.selector.addItems(self.catalog.keys())
        layout.addWidget(self.selector)
        self.description = label()
        layout.addWidget(self.description)
        self.args = QPlainTextEdit()
        self.args.setAccessibleName("Tool arguments in JSON")
        self.args.setMaximumHeight(100)
        layout.addWidget(self.args)
        self.selector.currentTextChanged.connect(self.select)
        self.select(self.selector.currentText())
        layout.addWidget(button("Request tool", self.execute))
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setAccessibleName("Automation tool result")
        self.output.setPlaceholderText("Tool result")
        layout.addWidget(self.output)

    def select(self, name):
        tool = self.catalog[name]
        schema = tool["schema"]["properties"]
        args = {}
        for key, field in schema.items():
            if key == "due" and name in {"reminders.create", "schedules.create"}:
                value = (datetime.now().astimezone() + timedelta(minutes=30)).isoformat(
                    timespec="minutes"
                )
            elif "default" in field:
                value = field["default"]
            elif "enum" in field:
                value = field["enum"][0]
            else:
                value = {"integer": 1, "boolean": False, "object": {}, "array": []}.get(
                    field.get("type"), ""
                )
            args[key] = value
        self.args.setPlainText(json.dumps(args, indent=2))
        self.description.setText(f"{tool['permission']} · {tool['description']}")
        self.args.setToolTip(json.dumps(tool["schema"], indent=2, ensure_ascii=False))

    def choose(self):
        if self.window.active:
            return
        path = QFileDialog.getExistingDirectory(
            self.window, "Grant file tools access to a workspace"
        )
        if path:

            def grant():
                self.engine.grant_workspace(Path(path))
                self.window.jobs.emit("tool_scope", path)

            self.window.begin("Grant workspace", grant)

    def revoke(self):
        if self.window.active:
            self.window.stop()
        self.engine.revoke_workspace()
        self.scope.setText("File access disabled")
        self.output.clear()
        self.task_log.clear()

    def run_task(self):
        request = self.task_request.currentText().strip()
        if not request:
            self.window.statusBar().showMessage("Enter a task request.")
            return
        jobs = self.window.jobs

        def run():
            summary = self.engine.agent.run(
                request, jobs.cancel, lambda message: jobs.emit("agent_progress", message)
            )
            jobs.emit("agent_result", summary)

        if self.window.begin("Agent task", run):
            self.task_log.clear()

    def execute(self):
        try:
            args = json.loads(self.args.toPlainText())
        except ValueError:
            self.output.setPlainText("Enter valid JSON arguments.")
            return
        name = self.selector.currentText()

        def run():
            result = self.engine.execute(name, args, self.window.jobs.cancel)
            self.window.jobs.emit("tool_result", json.dumps(result, indent=2, ensure_ascii=False))

        if self.window.begin("Windows tool", run):
            self.output.clear()

    def approve(self, decision):
        if decision.answered.is_set() or self.window.closing:
            decision.answered.set()
            return
        box = QMessageBox(self.window)
        box.setWindowTitle("Approve Windows action")
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(f"Allow {decision.name} once?")
        box.setInformativeText("Review the exact action under Show Details.")
        box.setDetailedText(decision.preview)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        timer = QTimer(box)
        timer.timeout.connect(lambda: box.reject() if decision.answered.is_set() else None)
        timer.start(100)
        decision.allowed = box.exec() == QMessageBox.StandardButton.Yes
        timer.stop()
        decision.answered.set()
