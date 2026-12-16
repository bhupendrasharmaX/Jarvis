from contextlib import ExitStack
from pathlib import Path
from threading import Event

from voice.audio import VoiceError


class Speaker:
    def __init__(self, audio, device: int | None, models: dict[str, Path | None]) -> None:
        self.audio = audio
        self.device = device
        self.models = models
        self.voices = {}

    def speak(self, text: str, language: str, cancel: Event) -> None:
        if cancel.is_set():
            return
        if language not in self.voices:
            path = self.models.get(language)
            if path is None or not path.is_file():
                raise VoiceError("Install and configure a Piper voice for the recognized language.")
            from piper import PiperVoice

            self.voices[language] = PiperVoice.load(str(path))
        with ExitStack() as resources:
            output = None
            for chunk in self.voices[language].synthesize(text):
                if cancel.is_set():
                    break
                if output is None:
                    output = resources.enter_context(
                        self.audio.RawOutputStream(
                            device=self.device,
                            samplerate=chunk.sample_rate,
                            channels=chunk.sample_channels,
                            dtype="int16",
                        )
                    )
                data = chunk.audio_int16_bytes
                size = max(1, chunk.sample_rate // 25) * chunk.sample_channels * 2
                for pos in range(0, len(data), size):
                    if cancel.is_set():
                        output.abort()
                        return
                    if output.write(data[pos : pos + size]):
                        raise VoiceError("Playback underflow. Check the output device.")
            if output is not None and cancel.is_set():
                output.abort()
