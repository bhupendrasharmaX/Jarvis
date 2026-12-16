"""One in-memory visual workspace per orchestrator. No image or OCR persistence."""

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock

from ai.providers import AIError
from config.settings import Settings
from vision import imaging, providers


@dataclass(frozen=True, eq=False)
class Frame:
    source: str
    png: bytes = field(repr=False)


class VisionSession:
    def __init__(self, reserve: Callable[[int, int], None]):
        self._reserve = reserve
        self._lock = Lock()
        self._current: Frame | None = None
        self._revision = 0

    @property
    def current(self) -> Frame | None:
        with self._lock:
            return self._current

    def clear(self) -> None:
        with self._lock:
            self._revision += 1
            self._current = None

    def _replace(self, source, read, approve=None):
        with self._lock:
            self._revision += 1
            revision = self._revision
        if approve is not None and approve() is not True:
            raise AIError("Capture permission denied.")
        with self._lock:
            if revision != self._revision:
                raise AIError("Capture was cancelled.")
        frame = Frame(source, imaging.normalize(read()))
        with self._lock:
            if revision != self._revision:
                raise AIError("Capture was cancelled.")
            self._current = frame
        return frame

    def capture_screen(self, approve, capture) -> Frame:
        if not callable(approve):
            raise AIError("Screenshot capture requires approval.")
        return self._replace("Screenshot", capture, approve)

    def capture_camera(self, device: int, approve) -> Frame:
        if (
            not callable(approve)
            or type(device) is not int
            or not 0 <= device <= imaging.MAX_CAMERA_INDEX
        ):
            raise AIError("Select a camera device and approve one capture.")
        return self._replace(f"Camera {device}", lambda: imaging.capture_camera(device), approve)

    def open_image(self, raw: bytes) -> Frame:
        return self._replace("Opened image", lambda: raw)

    def _require_current(self, frame):
        if frame is None or self._current is not frame:
            raise AIError("Preview changed. Select the current image and try again.")

    def analyze(
        self, frame: Frame, mode: str, question: str, settings: Settings, approve_cloud=None
    ):
        with self._lock:
            self._require_current(frame)
        if mode in ("ocr", "error"):
            text = imaging.extract_text(frame.png)
            result = imaging.explain_error(text) if mode == "error" else text
        elif mode in ("local", "cloud"):
            if not isinstance(question, str) or not 0 < len(question.strip()) <= 2000:
                raise AIError("Enter an image question of up to 2000 characters.")
            if mode == "local":
                if not settings.local_enabled:
                    raise AIError("Local AI is disabled.")
                result = providers.answer_local(settings, frame.png, question)
            else:
                if settings.local_only or not settings.cloud_enabled:
                    raise AIError("Cloud image analysis is disabled in Settings.")
                if not settings.vision_cloud_model or not settings.openai_api_key:
                    raise AIError("Configure the cloud vision model and credentials.")
                if not settings.cloud_rate_cents or not settings.cloud_daily_cents:
                    raise AIError("Configure the cloud rate and daily budget.")
                tokens = (
                    settings.vision_image_token_allowance
                    + len(question.encode())
                    + settings.output_tokens
                    + 256
                )
                cents = (tokens * settings.cloud_rate_cents + 999999) // 1000000
                if cents > settings.cloud_daily_cents:
                    raise AIError("Image request exceeds the daily budget.")
                if (
                    not callable(approve_cloud)
                    or approve_cloud(settings.vision_cloud_model, cents) is not True
                ):
                    raise AIError("Cloud image request requires one-time approval.")
                with self._lock:
                    self._require_current(frame)
                    self._reserve(cents, settings.cloud_daily_cents)
                result = providers.answer_cloud(settings, frame.png, question)
        else:
            raise AIError("Choose an available image analysis mode.")
        with self._lock:
            self._require_current(frame)
        return result
