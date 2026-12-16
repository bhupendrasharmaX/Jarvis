import math
import time
from datetime import UTC, datetime

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
)

from memory.store import KINDS
from ui.components import button, label


class MemoryPanel:
    def __init__(self, window, layout):
        self.window = window
        self.service = window.service
        self.records = []
        self.selected = None
        self.scope = QComboBox()
        self.scope.setEditable(True)
        self.scope.setAccessibleName("Memory scope")
        self.scope.lineEdit().setPlaceholderText("Personal or enter project name")
        scope_row = QHBoxLayout()
        scope_row.addWidget(self.scope, 1)
        scope_row.addWidget(button("Switch scope", self.switch))
        layout.addLayout(scope_row)
        self.status = label("Active scope: Personal", "caption")
        layout.addWidget(self.status)
        self.query = QLineEdit()
        self.query.setAccessibleName("Search memories")
        self.query.setPlaceholderText("Find relevant memories")
        self.query.returnPressed.connect(self.search)
        layout.addWidget(self.query)
        layout.addWidget(button("Search / refresh", self.search))
        self.listing = QListWidget()
        self.listing.setAccessibleName("Saved memories")
        self.listing.currentRowChanged.connect(self.inspect)
        layout.addWidget(self.listing)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.kind = QComboBox()
        self.kind.addItems(KINDS)
        self.title = QLineEdit()
        self.source = QLineEdit()
        self.body = QPlainTextEdit()
        self.body.setPlaceholderText("Enter a fact, preference or document excerpt to remember.")
        self.days = QSpinBox()
        self.days.setRange(0, 3650)
        self.days.setSpecialValueText("No expiry")
        for title, widget in (
            ("Type", self.kind),
            ("Title", self.title),
            ("Source", self.source),
            ("Content", self.body),
            ("Expires in days", self.days),
        ):
            widget.setAccessibleName(title)
            form.addRow(title, widget)
        layout.addLayout(form)
        self.meta = label("", "caption")
        layout.addWidget(self.meta)
        row = QHBoxLayout()
        layout.addLayout(row)
        for title, action in (("New", self.clear), ("Save", self.save), ("Delete", self.delete)):
            row.addWidget(button(title, action))
        layout.addWidget(
            button(
                "Draft summary of current chat",
                lambda: window.begin("Draft summary", self.service.summary_draft),
            )
        )

    def switch(self):
        value = self.scope.currentText()
        if (
            value.strip().casefold() != self.service.chat.project
            and self.window.chatlog.toPlainText()
        ):
            if (
                QMessageBox.question(
                    self.window,
                    "Switch project",
                    "Start a fresh working conversation in the selected scope?",
                )
                != QMessageBox.StandardButton.Yes
            ):
                return
        self.window.begin("Switch memory scope", lambda: self.service.switch_project(value))

    def search(self):
        query = self.query.text()
        self.window.begin("Search memories", lambda: self.service.refresh_memories(query))

    def clear(self):
        self.listing.setCurrentRow(-1)
        self.selected = None
        self.title.clear()
        self.source.clear()
        self.body.clear()
        self.days.setValue(0)
        self.meta.clear()

    def show_records(self, value):
        project, hits, status, projects = value
        self.scope.clear()
        self.scope.addItems(["", *projects])
        self.scope.setCurrentText(project)
        self.status.setText(f"Active scope: {project or 'Personal'}   {status}".strip())
        self.records = [record for record, _ in hits]
        self.listing.clear()
        for record, score in hits:
            suffix = f" · {score:.2f}" if score is not None else ""
            self.listing.addItem(f"{record.title} · {record.kind}{suffix}")
        self.clear()

    def inspect(self, index):
        if index < 0 or index >= len(self.records):
            return
        r = self.records[index]
        self.selected = r
        self.kind.setCurrentText(r.kind)
        self.title.setText(r.title)
        self.source.setText(r.source)
        self.body.setPlainText(r.body)
        self.days.setValue(max(1, math.ceil((r.expires - time.time()) / 86400)) if r.expires else 0)
        self.original_days = self.days.value()
        created = datetime.fromtimestamp(r.created, UTC).date()
        updated = datetime.fromtimestamp(r.updated, UTC).date()
        expiry = (
            datetime.fromtimestamp(r.expires, UTC).isoformat(timespec="minutes")
            if r.expires
            else "never"
        )
        self.meta.setText(
            f"Revision {r.revision} · created {created} UTC · updated {updated} UTC"
            f" · expires {expiry} · {r.id}"
        )

    def summary(self, body):
        self.clear()
        self.kind.setCurrentText("summary")
        self.title.setText("Conversation summary")
        self.source.setText("Current conversation")
        self.body.setPlainText(body)

    def save(self):
        previous = self.selected
        args = (
            self.service.chat.project,
            self.kind.currentText(),
            self.title.text(),
            self.body.toPlainText(),
            self.source.text(),
            None if previous and self.days.value() == self.original_days else self.days.value(),
        )

        def persist():
            self.service.chat.recall.store.save(*args, previous=previous)
            self.service.refresh_memories()

        self.window.begin("Save memory", persist)

    def delete(self):
        record = self.selected
        if (
            record
            and QMessageBox.question(
                self.window, "Delete memory", f"Delete {record.title} from this scope?"
            )
            == QMessageBox.StandardButton.Yes
        ):

            def remove():
                self.service.chat.recall.store.delete(record)
                self.service.refresh_memories()

            self.window.begin("Delete memory", remove)
