from collections.abc import Callable
from contextlib import ExitStack
from threading import Event

RATE = 16000
FRAMES = 1280


class VoiceError(RuntimeError):
    """Diagnostic suitable for display to the speaker."""


class Microphone:
    def __init__(self, audio, device: int | None, enabled: bool) -> None:
        self.audio = audio
        self.device = device
        self.enabled = enabled

    def capture(
        self,
        finish: Event,
        cancel: Event,
        seconds: int,
        status: Callable[[str], None],
        trigger: Callable[[bytes], bool] | None = None,
        observe: Callable[[bytes], None] | None = None,
        *,
        end_on_silence: bool = False,
    ) -> bytes:
        if not self.enabled:
            raise VoiceError("Microphone access disabled.")
        chunks = bytearray()
        detect_silence = trigger is not None or end_on_silence
        heard_speech = False
        quiet_frames = 0
        if cancel.is_set():
            return b""
        with ExitStack() as capture:
            capture.callback(status, "Microphone OFF")
            stream = capture.enter_context(
                self.audio.RawInputStream(
                    device=self.device, samplerate=RATE, channels=1, dtype="int16", blocksize=FRAMES
                )
            )
            capture.callback(status, "Closing microphone")
            status(
                "Microphone ON: waiting for Hey Jarvis" if trigger else "Microphone ON: listening"
            )
            while not cancel.is_set() and not finish.is_set() and len(chunks) < seconds * RATE * 2:
                block, overflow = stream.read(FRAMES)
                if overflow:
                    raise VoiceError("Microphone overflow. Please repeat the utterance.")
                frame = bytes(block)
                if len(frame) != FRAMES * 2:
                    raise VoiceError("Microphone returned an incomplete frame.")
                if observe is not None:
                    observe(frame)
                if trigger:
                    if trigger(frame):
                        trigger = None
                        status("Microphone ON: listening")
                    continue
                chunks.extend(frame)
                if detect_silence:
                    import numpy as np

                    samples = np.frombuffer(frame, dtype="<i2").astype(np.float32)
                    active = np.mean(samples * samples) > 250**2
                    heard_speech |= bool(active)
                    quiet_frames = 0 if active else quiet_frames + FRAMES
                    if heard_speech and quiet_frames >= RATE:
                        break
        return b"" if cancel.is_set() else bytes(chunks)
