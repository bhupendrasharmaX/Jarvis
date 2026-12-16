from pathlib import Path

from voice.audio import VoiceError


class Recognizer:
    def __init__(self, directory: Path | None, language: str) -> None:
        self.directory = directory
        self.language = language
        self.model = None

    def transcribe(self, pcm: bytes) -> tuple[str, str]:
        import numpy as np

        if self.model is None:
            if self.directory is None or not self.directory.is_dir():
                raise VoiceError(
                    "Set JARVIS_WHISPER_DIR to an installed multilingual model directory."
                )
            from faster_whisper import WhisperModel

            if not (self.directory / "tokenizer.json").is_file():
                raise VoiceError("The local Whisper model directory needs tokenizer.json.")
            self.model = WhisperModel(
                str(self.directory.resolve()),
                device="cpu",
                compute_type="int8",
                local_files_only=True,
            )
        audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        audio /= 32768
        segments, info = self.model.transcribe(
            audio,
            task="transcribe",
            vad_filter=True,
            language=None if self.language == "auto" else self.language,
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        if not text:
            raise VoiceError("No speech recognized.")
        return text, info.language
