"""In-memory still images, one-frame camera acquisition and offline OCR."""

import os
import re
import subprocess
from io import BytesIO
from pathlib import Path

from ai.providers import AIError

MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_EDGE = 8192
MAX_IMAGE_PIXELS = 16 * 1024 * 1024
MAX_CAMERA_INDEX = 31


def _check_size(width: int, height: int) -> None:
    if min(width, height) < 1 or max(width, height) > MAX_IMAGE_EDGE:
        raise AIError("Image dimensions exceed the supported range.")
    if width * height > MAX_IMAGE_PIXELS:
        raise AIError("Image has too many pixels. Choose a smaller image.")


def normalize(raw: bytes) -> bytes:
    """Decode the visible still image, apply its orientation and discard metadata."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_IMAGE_BYTES:
        raise AIError("Choose a non-empty PNG or JPEG of at most 16 MiB.")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        from vision.qt_image import normalize_with_qt

        return normalize_with_qt(raw)
    try:
        with Image.open(BytesIO(raw), formats=("PNG", "JPEG")) as image:
            _check_size(*image.size)
            if getattr(image, "is_animated", False):
                raise AIError("Choose a single still image.")
            oriented = ImageOps.exif_transpose(image)
            # Composite visible pixels onto white. Also removes hidden RGB under transparent pixels.
            rgba = oriented.convert("RGBA")
            clean = Image.new("RGB", rgba.size, "white")
            clean.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            clean.save(output, format="PNG")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise AIError("Unable to decode this PNG or JPEG image.") from None
    if output.tell() > MAX_IMAGE_BYTES:
        raise AIError("The decoded image exceeds the 16 MiB PNG limit.")
    return output.getvalue()


def capture_camera(device: int) -> bytes:
    """Read a single frame from the approved local device."""
    if type(device) is not int or not 0 <= device <= MAX_CAMERA_INDEX:
        raise AIError("Choose a camera device index from 0 to 31.")
    try:
        import cv2
    except ImportError:
        raise AIError("Install the vision extra to use an OpenCV camera.") from None
    try:
        camera = cv2.VideoCapture(device)
        try:
            if not camera.isOpened():
                raise AIError(
                    "Camera unavailable. Check the device and Windows camera permissions."
                )
            received, frame = camera.read()
        finally:
            camera.release()
        if not received or frame is None or frame.ndim not in (2, 3):
            raise AIError("Camera returned no usable frame.")
        _check_size(frame.shape[1], frame.shape[0])
        encoded, png = cv2.imencode(".png", frame)
        if not encoded or png.nbytes > MAX_IMAGE_BYTES:
            raise AIError("Unable to encode the camera frame within the image limit.")
        return png.tobytes()
    except cv2.error:
        raise AIError("Camera capture failed. Check the selected device.") from None


def _tesseract() -> str:
    # Search explicit absolute PATH entries. Windows otherwise also checks the working directory.
    if os.name == "nt":
        binary = "tesseract.exe"
        for variable in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(variable)
            if root:
                candidate = Path(root) / "Tesseract-OCR" / binary
                if candidate.is_file():
                    return str(candidate)
    else:
        binary = "tesseract"
    for directory in os.get_exec_path():
        path = Path(directory.strip('"'))
        if path.is_absolute() and path != Path.cwd():
            candidate = path / binary
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
    raise AIError("Install Tesseract with English language data and add its directory to PATH.")


def extract_text(png: bytes) -> str:
    """Read one metadata-free image locally, keeping pixels and output in memory."""
    pixels = normalize(png)
    try:
        executable = _tesseract()
    except AIError:
        if os.name != "nt":
            raise
        from vision.windows_ocr import recognize

        return recognize(pixels)
    try:
        result = subprocess.run(
            [executable, "stdin", "stdout", "-l", "eng", "--psm", "11"],
            input=pixels,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AIError("Local OCR timed out. Try a smaller image.") from None
    except OSError:
        raise AIError("Unable to start local Tesseract OCR.") from None
    if result.returncode:
        raise AIError("Local OCR failed. Check the Tesseract English language data.")
    return result.stdout.decode("utf-8", errors="replace").strip()


_ERRORS = (
    (
        r"ModuleNotFoundError|No module named",
        "Python could not import a module.",
        "Check the import spelling and that the dependency is installed in the active environment.",
    ),
    (
        r"PermissionError|access (?:is )?denied|permission denied|0x80070005",
        "The operation appears to lack permission.",
        "Check the account running the app and its access to the selected resource.",
    ),
    (
        r"FileNotFoundError|no such file or directory|cannot find the (?:file|path)|ENOENT",
        "The application could not locate a file or directory.",
        "Check the displayed path, spelling and working directory.",
    ),
    (
        r"ConnectionRefusedError|connection (?:was )?refused|ECONNREFUSED",
        "The destination refused a connection.",
        "Check whether the expected service is running and confirm its address and port.",
    ),
    (
        r"SyntaxError|IndentationError",
        "The parser found invalid syntax or indentation.",
        "Inspect this line and the preceding line for mismatched delimiters or indentation.",
    ),
    (
        r"no space left|disk (?:is )?full|ENOSPC",
        "The destination appears to be out of space.",
        "Check available space on the destination volume and choose a location with room.",
    ),
    (
        r"\b404\s+not found\b",
        "The server could not find the requested resource.",
        "Verify the URL or endpoint and whether the resource still exists.",
    ),
)


def explain_error(text: str) -> str:
    """Explain a recognizable message using local rules and the visible OCR evidence."""
    if not text.strip():
        return "No readable text was detected. Capture a clearer view of the error dialog."
    for line in reversed(text.splitlines()):
        for pattern, meaning, suggestion in _ERRORS:
            match = re.search(pattern, line, re.IGNORECASE)
            if match:
                return f"The image appears to say “{match[0]}”. {meaning} {suggestion}"
    return (
        "The extracted text does not identify a specific cause. Check the exact message and "
        "any error code, or ask the local vision model about the visible context."
    )
