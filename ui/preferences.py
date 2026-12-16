from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLineEdit,
    QSpinBox,
)

from ui.components import button, label

GROUPS = {
    "Privacy and network": {
        "local_only": "Enforce local-only mode",
        "cloud_enabled": "Allow approved OpenAI requests",
        "github_enabled": "Enable GitHub integration",
        "browser_enabled": "Enable browser integration",
        "calendar_enabled": "Enable Google Calendar integration",
        "email_enabled": "Enable Gmail integration",
        "mcp_enabled": "Enable configured MCP server",
    },
    "Models and memory": {
        "desktop_provider": "Preferred text provider",
        "local_model": "Ollama model",
        "openai_model": "OpenAI model",
        "vision_local_model": "Ollama vision model",
        "vision_cloud_model": "OpenAI vision model",
        "memory_recall": "Use relevant memories in local chats",
        "semantic_memory": "Enable local semantic search",
        "embedding_model": "Ollama embedding model",
    },
    "Voice and devices": {
        "microphone_enabled": "Allow microphone capture",
        "voice_language": "Speech language",
        "input_device": "Microphone device ID",
        "output_device": "Playback device ID",
        "whisper_dir": "Whisper model directory",
        "piper_en": "English Piper voice",
        "piper_hi": "Hindi Piper voice",
        "wake_model": "Wake-word ONNX file",
        "wake_threshold": "Wake detection threshold",
    },
}


class Preferences:
    def __init__(self, layout, settings, apply):
        self.fields = {}
        for group, names in GROUPS.items():
            panel = QGroupBox(group)
            form = QFormLayout(panel)
            form.setContentsMargins(16, 16, 16, 16)
            form.setHorizontalSpacing(20)
            form.setVerticalSpacing(9)
            form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            layout.addWidget(panel)
            for key, title in names.items():
                field = self._field(key, getattr(settings, key))
                field.setAccessibleName(title)
                if isinstance(field, QCheckBox):
                    field.setText(title)
                    form.addRow(field)
                else:
                    name = label(title)
                    name.setBuddy(field)
                    form.addRow(name, field)
                self.fields[key] = field
        self.apply = button("Save desktop settings", lambda: apply(self.values()), True)
        layout.addWidget(self.apply)

    @staticmethod
    def _field(key, value):
        if isinstance(value, bool):
            field = QCheckBox()
            field.setChecked(value)
        elif key in ("voice_language", "desktop_provider"):
            field = QComboBox()
            field.addItems(
                ["auto", "en", "hi"] if key == "voice_language" else ["Ollama", "OpenAI"]
            )
            field.setCurrentText(value)
        elif key == "wake_threshold":
            field = QDoubleSpinBox()
            field.setRange(0.01, 1.0)
            field.setSingleStep(0.05)
            field.setValue(value)
        elif key in ("input_device", "output_device"):
            field = QSpinBox()
            field.setRange(-1, 9999)
            field.setSpecialValueText("System default")
            field.setValue(value if value is not None else -1)
        else:
            field = QLineEdit(str(value) if value is not None else "")
        return field

    def values(self):
        values = {}
        for key, field in self.fields.items():
            if isinstance(field, QCheckBox):
                value = field.isChecked()
            elif isinstance(field, QComboBox):
                value = field.currentText()
            elif isinstance(field, (QSpinBox, QDoubleSpinBox)):
                value = field.value()
                if value == -1:
                    value = None
            else:
                value = field.text().strip() or None
            values[key] = value
        return values
