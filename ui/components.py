import ctypes
from collections import deque
from sys import platform

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

STYLE = """
QMainWindow, QWidget#desktopPage, QStackedWidget#pages {background:#0b1424}
QWidget {color:#f3f7ff;font-family:'Segoe UI';font-size:11pt}
QFrame#rail {background:#0d182a;border-right:1px solid #2a3e5a}
QFrame#topbar {background:#0d192c;border-bottom:1px solid #2a3e5a}
QLabel {background:transparent}
QLabel#brand {font-size:13pt;font-weight:700;letter-spacing:2px}
QLabel#title {font-size:27pt;font-weight:650}
QLabel#section {font-size:13pt;font-weight:650}
QLabel#caption {font-size:10pt;color:#aabbd2}
QLabel#value {font-size:16pt;font-weight:650}
QFrame#card {background:#101e33;border:1px solid #2a3e5a;border-radius:14px}
QGroupBox {background:#101e33;border:1px solid #2a3e5a;border-radius:12px;
 margin-top:14px;font-weight:650}
QGroupBox::title {subcontrol-origin:margin;subcontrol-position:top left;
 left:13px;padding:0 6px;background:#0b1424}
QListWidget,QPlainTextEdit,QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox {
 background:#0b172a;border:2px solid #4e6583;border-radius:8px;padding:6px 9px;
 selection-background-color:#244f7c;selection-color:#ffffff}
QComboBox QAbstractItemView {background:#14253d;color:#f3f7ff;
 selection-background-color:#244f7c;selection-color:#ffffff}
QListWidget#nav {border:0;background:transparent;padding:0}
QListWidget#nav::item {padding:8px 9px;color:#c3d4e9;border:2px solid transparent;border-radius:7px}
QListWidget#nav::item:hover {background:#172b43}
QListWidget#nav::item:selected {background:#183655;color:#f3f7ff;border-left:3px solid #73bbff}
QListWidget#nav::item:focus {border-color:#a8d8ff}
QPushButton {background:#182d47;border:2px solid #4e6583;padding:7px 12px;border-radius:8px}
QPushButton:hover {background:#214267;border-color:#73bbff}
QPushButton#primary {background:#73bbff;color:#08182b;border-color:#73bbff;font-weight:650}
QPushButton#primary:hover {background:#a8d8ff;border-color:#a8d8ff}
QPushButton#quiet {background:#142842;color:#cce5ff}
QPushButton#cardAction {background:transparent;color:#73bbff;border-color:transparent;
 text-align:left;padding:5px 8px;font-weight:650}
QPushButton#cardAction:hover {background:#183655;color:#cce5ff}
QPushButton#cardAction:focus {border-color:#a8d8ff}
QPushButton#primary:focus {border-color:#ffffff}
QPushButton:disabled,QPushButton#primary:disabled {
 background:#19273c;color:#aabbd2;border-color:#364861}
QPushButton:focus,QLineEdit:focus,QPlainTextEdit:focus,QComboBox:focus,
QSpinBox:focus,QDoubleSpinBox:focus,QListWidget:focus,QTabBar::tab:focus {border-color:#a8d8ff}
QCheckBox {border:2px solid transparent}
QCheckBox:focus {border-color:#a8d8ff}
QTabWidget::pane {background:#0f1d30;border:1px solid #2a3e5a;border-radius:8px}
QTabBar::tab {background:#13243b;border:2px solid transparent;padding:7px 12px;border-radius:7px}
QTabBar::tab:selected {background:#183655;border-bottom-color:#73bbff}
QProgressBar {background:#273d59;border:0;border-radius:4px;min-height:8px;max-height:8px}
QProgressBar::chunk {background:#73bbff;border-radius:4px}
QScrollBar:vertical {background:#0d182a;width:14px;margin:0}
QScrollBar::handle:vertical {background:#6685ab;min-height:26px;border-radius:5px;margin:2px}
QScrollBar::handle:vertical:hover {background:#a8c6e9}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent}
QStatusBar {background:#0d192c;border-top:1px solid #2a3e5a;color:#aabbd2}
QScrollArea {border:0;background:transparent}
QMessageBox {background:#101e33}
"""


def label(text="", name=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


def button(text, action, primary=False):
    widget = QPushButton(text)
    widget.clicked.connect(lambda: action())
    if primary:
        widget.setObjectName("primary")
    return widget


def card(title: str):
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 14, 18, 14)
    layout.setSpacing(7)
    layout.addWidget(label(title, "caption"))
    value = label(name="value")
    layout.addWidget(value)
    return frame, value


def windows_appearance() -> tuple[bool, bool]:
    """Return the native contrast theme and permission to animate."""
    if platform != "win32":
        return False, False

    class HighContrast(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint),
            ("flags", ctypes.c_uint),
            ("scheme", ctypes.c_wchar_p),
        ]

    contrast = HighContrast(ctypes.sizeof(HighContrast))
    animations = ctypes.c_int()
    read = ctypes.windll.user32.SystemParametersInfoW
    high_contrast = read(0x0042, contrast.size, ctypes.byref(contrast), 0) and contrast.flags & 1
    animate = read(0x1042, 0, ctypes.byref(animations), 0) and animations.value
    return bool(high_contrast), bool(animate and not high_contrast)


class Waveform(QWidget):
    """Show the peak envelope during consented microphone capture."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(82)
        self.setAccessibleName("Microphone amplitude history")
        self.samples = deque([0.0] * 80, maxlen=80)
        self.peak = 0.0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.setInterval(40)
        self.hide()

    def set_recording(self, recording: bool):
        if recording == self.timer.isActive():
            return
        self.setVisible(recording)
        if recording:
            self.timer.start()
        else:
            self.timer.stop()
            self.samples = deque([0.0] * 80, maxlen=80)
            self.peak = 0.0

    def advance(self):
        self.samples.append(self.peak)
        self.peak *= 0.55
        if self.isVisible():
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#73bbff"))
        step = w / len(self.samples)
        for i, peak in enumerate(self.samples):
            height = max(2.0, min(1.0, peak**0.55) * h * 0.85)
            p.drawRoundedRect(
                QRectF(i * step, h / 2 - height / 2, max(1.0, step * 0.55), height), 2, 2
            )
        p.end()
