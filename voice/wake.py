from collections.abc import Callable
from pathlib import Path

from voice.audio import VoiceError


def wake_detector(path: Path | None, threshold: float) -> Callable[[bytes], bool]:
    if path is None or path.suffix.lower() != ".onnx" or not path.is_file():
        raise VoiceError("Configure a local Hey Jarvis ONNX wake model first.")
    import numpy as np
    from openwakeword.model import Model

    model = Model(wakeword_models=[str(path.resolve())], inference_framework="onnx")

    def detect(frame: bytes) -> bool:
        scores = model.predict(np.frombuffer(frame, dtype="<i2"))
        return any(score >= threshold for score in scores.values())

    return detect
