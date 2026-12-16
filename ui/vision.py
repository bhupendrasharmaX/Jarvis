"""One-shot image capture, review and analysis in the desktop."""

import re
from concurrent.futures import Future
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
)

from ai.providers import AIError
from ui.components import button, label
from vision.imaging import MAX_CAMERA_INDEX, MAX_IMAGE_BYTES


def is_screen_error_request(prompt):
    return bool(
        re.fullmatch(
            r"(?:jarvis[, ]+)?(?:please )?explain (?:the |this )?error on my screen[.!?]?",
            prompt,
            re.IGNORECASE,
        )
    )


def screen_mode(prompt):
    if is_screen_error_request(prompt) or re.fullmatch(
        r"(?:what does this error mean|explain this error)[?.!]?", prompt, re.I
    ):
        return "error"
    if re.fullmatch(r"read (?:the text on )?my screen[?.!]?", prompt, re.I):
        return "ocr"
    if re.search(r"\bon my screen\b|^describe my screen\b", prompt, re.I):
        return "local"
    return None


def thumbnail(frame):
    pixmap = QPixmap()
    if not pixmap.loadFromData(frame.png, "PNG"):
        raise AIError("Unable to preview this image.")
    return pixmap.scaled(
        560, 300, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


class VisionPanel:
    screen_delay = 3

    def __init__(self, window, layout):
        self.window = window
        self.jobs = window.jobs
        self.service = window.service.orchestrator.vision
        self.indicator = label("Capture idle")
        layout.addWidget(self.indicator)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(button("Capture screen once", self.screen))
        row.addWidget(button("Open image", self.open_file))
        row.addStretch()
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(label("Camera device index"))
        self.device = QSpinBox()
        self.device.setRange(0, MAX_CAMERA_INDEX)
        self.device.setAccessibleName("Camera device index")
        row.addWidget(self.device)
        row.addWidget(button("Capture camera frame", self.camera))
        row.addStretch()
        self.preview = label("No image selected")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setAccessibleName("Current image preview")
        layout.addWidget(self.preview)
        self.mode = QComboBox()
        self.mode.setAccessibleName("Image analysis mode")
        for title, value in (
            ("Extract screen text (local OCR)", "ocr"),
            ("Explain an error (local OCR)", "error"),
            ("Ask local vision model", "local"),
            ("Ask OpenAI", "cloud"),
        ):
            self.mode.addItem(title, value)
        layout.addWidget(self.mode)
        self.question = QLineEdit()
        self.question.setAccessibleName("Question about the image")
        self.question.setMaxLength(2000)
        self.question.setPlaceholderText("Ask a question about the image")
        self.question.setText("Describe what is visible in this image.")
        layout.addWidget(self.question)
        self.mode.currentIndexChanged.connect(self.update_question)
        self.update_question()
        row = QHBoxLayout()
        row.addWidget(button("Analyze preview", self.analyze, True))
        row.addWidget(button("Clear image and result", self.clear))
        self.window.stop_buttons.append(button("Stop", window.stop))
        row.addWidget(self.window.stop_buttons[-1])
        layout.addLayout(row)
        self.result = QPlainTextEdit()
        self.result.setReadOnly(True)
        self.result.setAccessibleName("Image analysis result")
        self.result.setPlaceholderText("Image analysis")
        layout.addWidget(self.result)

    def update_question(self):
        self.question.setEnabled(self.mode.currentData() in ("local", "cloud"))

    def ready(self):
        if self.window.active or self.window.closing:
            self.window.statusBar().showMessage("Wait for the current operation or stop it.")
            return False
        return True

    def clear(self):
        if self.ready():
            self.service.clear()
            self.preview.setText("No image selected")
            self.result.clear()
            self.indicator.setText("Capture idle")

    def confirm(self, title, message, frame=None):
        if self.jobs.cancel.is_set() or self.window.closing:
            return False
        box = QMessageBox(self.window)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(message)
        if frame is not None:
            box.setIconPixmap(thumbnail(frame))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        timer = QTimer(box)
        timer.timeout.connect(lambda: box.reject() if self.jobs.cancel.is_set() else None)
        timer.start(75)
        try:
            return (
                box.exec() == QMessageBox.StandardButton.Yes
                and not self.window.closing
                and not self.jobs.cancel.is_set()
            )
        finally:
            timer.stop()
            box.deleteLater()

    def on_gui(self, operation):
        """Marshal a worker's specific consent or screen-grab request to the Qt thread."""
        reply = Future()

        def deliver():
            try:
                if self.jobs.cancel.is_set() or self.window.closing:
                    raise AIError("Vision operation stopped.")
                reply.set_result(operation())
            except Exception as error:
                reply.set_exception(error)

        self.jobs.emit("vision_gui", deliver)
        while True:
            if self.jobs.cancel.is_set():
                raise AIError("Vision operation stopped.")
            try:
                value = reply.result(timeout=0.05)
            except TimeoutError:
                continue
            if self.jobs.cancel.is_set():
                raise AIError("Vision operation stopped.")
            return value

    def indicate(self, message):
        self.indicator.setText(message)
        self.indicator.repaint()
        self.window.statusBar().showMessage(message)

    def approve_capture(self, target, message, indicator):
        if self.confirm(target, message):
            self.indicate(indicator)
            return True
        return False

    @staticmethod
    def grab(display):
        if display not in QGuiApplication.screens():
            raise AIError("The selected display disconnected.")
        pixmap = display.grabWindow(0)
        buffer = QBuffer()
        if (
            pixmap.isNull()
            or not buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            or not pixmap.save(buffer, "PNG")
        ):
            raise AIError("Screen capture unavailable.")
        return bytes(buffer.data())

    def screen(self, explain=False):
        if not self.ready():
            return
        capture = self.screen_capture()
        settings = self.window.service.settings

        def work():
            frame = capture()
            if explain and not self.jobs.cancel.is_set():
                text = self.service.analyze(frame, "error", "", settings)
                self.jobs.emit("vision_result", (frame, text))

        self.window.begin("Capture screen", work)

    def screen_capture(self):
        display = self.window.screen()
        name = display.name()

        def approve():
            return self.on_gui(
                lambda: self.approve_capture(
                    "Capture screen",
                    f"Capture display {name} once in three seconds? "
                    "Switch to the window you want to capture after approving.",
                    f"Screen capture armed · {name} · switch to the target window",
                )
            )

        def take():
            if self.jobs.cancel.wait(self.screen_delay):
                raise AIError("Screen capture stopped.")
            return self.on_gui(lambda: self.grab(display))

        def capture():
            frame = self.service.capture_screen(approve, take)
            self.jobs.emit("vision_frame", frame)
            return frame

        return capture

    def conversation_screen_answer(self):
        capture = self.screen_capture()
        settings = self.window.service.settings

        def answer(prompt):
            mode = screen_mode(prompt)
            if mode is None:
                return None
            frame = capture()
            if self.jobs.cancel.is_set():
                raise AIError("Screen analysis stopped.")
            result = self.service.analyze(frame, mode, prompt, settings)
            self.jobs.emit("vision_result", (frame, result))
            return result

        return answer

    def camera(self):
        if not self.ready():
            return
        device = self.device.value()

        def approve():
            return self.on_gui(
                lambda: self.approve_capture(
                    "Capture camera",
                    f"Open camera device {device} and capture one frame?",
                    f"Camera {device} active · capturing one frame",
                )
            )

        def work():
            frame = self.service.capture_camera(device, approve)
            self.jobs.emit("vision_frame", frame)

        self.window.begin("Capture camera", work)

    def open_file(self):
        if not self.ready():
            return
        path, _ = QFileDialog.getOpenFileName(
            self.window, "Open image", "", "PNG and JPEG images (*.png *.jpg *.jpeg)"
        )
        if path:

            def read():
                with Path(path).open("rb") as file:
                    raw = file.read(MAX_IMAGE_BYTES + 1)
                if len(raw) > MAX_IMAGE_BYTES:
                    raise AIError("Image exceeds the file size limit.")
                frame = self.service.open_image(raw)
                self.jobs.emit("vision_frame", frame)

            self.window.begin("Open vision image", read)

    def analyze(self):
        if not self.ready():
            return
        frame = self.service.current
        if frame is None:
            self.result.setPlainText("Capture or open an image first.")
            return
        mode = self.mode.currentData()
        question = self.question.text().strip() if self.question.isEnabled() else ""
        settings = self.window.service.settings

        def approve_cloud(model, cents):
            return self.on_gui(
                lambda: self.confirm(
                    "Send image to OpenAI",
                    f"Send this image and question to OpenAI model {model} once?\n\n"
                    f"{question}\n\nBudget reservation: {cents} US cents.",
                    frame,
                )
            )

        def work():
            result = self.service.analyze(frame, mode, question, settings, approve_cloud)
            self.jobs.emit("vision_result", (frame, result))

        if self.window.begin("Analyze vision image", work):
            self.result.clear()

    def receive(self, kind, value):
        if kind == "vision_gui":
            value()
        elif not self.jobs.cancel.is_set() and not self.window.closing:
            if kind == "vision_frame" and value is self.service.current:
                self.preview.setPixmap(thumbnail(value))
                self.result.clear()
                self.indicator.setText(f"Preview · {value.source} · capture idle")
            elif kind == "vision_result" and value[0] is self.service.current:
                self.result.setPlainText(value[1])

    def finished(self, name, outcome):
        if name in {"Capture screen", "Capture camera", "Open vision image"}:
            if outcome == "Stopped":
                self.clear()
            self.indicator.setText("Capture idle")
