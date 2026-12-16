import struct
import subprocess
import zlib
from io import BytesIO
from unittest.mock import Mock

import pytest

from ai.providers import AIError
from vision import imaging


@pytest.fixture
def error_image():
    image = pytest.importorskip("PIL.Image")
    draw = pytest.importorskip("PIL.ImageDraw")
    fonts = pytest.importorskip("PIL.ImageFont")
    picture = image.new("RGB", (800, 120), "white")
    draw.Draw(picture).text(
        (20, 30), "FileNotFoundError: missing file", font=fonts.load_default(size=32), fill="black"
    )
    data = BytesIO()
    picture.save(data, format="PNG")
    return data.getvalue()


def test_normalized_visible_pixels_drop_metadata_and_hidden_pixels():
    image = pytest.importorskip("PIL.Image")
    png = pytest.importorskip("PIL.PngImagePlugin")
    picture = image.new("RGBA", (2, 1), (250, 0, 0, 0))
    picture.putpixel((1, 0), (24, 36, 48, 255))
    meta = png.PngInfo()
    meta.add_text("Comment", "PRIVATE-METADATA")
    data = BytesIO()
    picture.save(data, format="PNG", pnginfo=meta)
    normalized = imaging.normalize(data.getvalue())
    assert b"PRIVATE-METADATA" not in normalized
    with image.open(BytesIO(normalized)) as preview:
        assert preview.info == {}
        assert preview.getpixel((0, 0)) == (255, 255, 255)
        assert preview.getpixel((1, 0)) == (24, 36, 48)


def test_jpeg_orientation_is_applied_before_metadata_removal():
    image = pytest.importorskip("PIL.Image")
    data = BytesIO()
    photo = image.new("RGB", (50, 20), "blue")
    exif = image.Exif()
    exif[274] = 6
    exif[270] = "PRIVATE-METADATA"
    photo.save(data, format="JPEG", exif=exif)
    with image.open(BytesIO(imaging.normalize(data.getvalue()))) as result:
        assert result.format == "PNG" and result.size == (20, 50)
        assert not result.getexif()


def test_dimensions_rejected_before_pixel_decode(error_image, monkeypatch):
    image = pytest.importorskip("PIL.Image")
    large = bytearray(error_image)
    large[16:24] = struct.pack(">II", 6000, 6000)
    large[29:33] = struct.pack(">I", zlib.crc32(large[12:29]))
    monkeypatch.setattr(image.Image, "load", Mock(side_effect=AssertionError("Unexpected decode")))
    with pytest.raises(AIError, match="pixels"):
        imaging.normalize(bytes(large))
    with pytest.raises(AIError, match="decode"):
        imaging.normalize(b"not image data")


@pytest.mark.parametrize("available,received", [(True, True), (False, False), (True, False)])
def test_camera_reads_one_frame_and_releases(monkeypatch, available, received):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    device = Mock()
    device.isOpened.return_value = available
    frame = np.full((30, 40, 3), 200, np.uint8) if received else None
    device.read.return_value = (received, frame)
    open_device = Mock(return_value=device)
    monkeypatch.setattr(cv2, "VideoCapture", open_device)
    if received:
        assert imaging.capture_camera(2).startswith(b"\x89PNG")
    else:
        with pytest.raises(AIError):
            imaging.capture_camera(2)
    open_device.assert_called_once_with(2)
    assert device.read.call_count == int(available)
    device.release.assert_called_once_with()
    with pytest.raises(AIError):
        imaging.capture_camera(-1)
    assert open_device.call_count == 1


def test_ocr_passes_pixels_via_pipes_and_explains_error(error_image, monkeypatch):
    exe = "test-tesseract"
    monkeypatch.setattr(imaging, "_tesseract", lambda: exe)
    run = Mock(
        return_value=subprocess.CompletedProcess([], 0, b"FileNotFoundError: missing file\n")
    )
    monkeypatch.setattr(subprocess, "run", run)
    text = imaging.extract_text(error_image)
    assert "working directory" in imaging.explain_error(text)
    args, kwargs = run.call_args
    assert args[0][:3] == [exe, "stdin", "stdout"]
    assert kwargs["input"] == imaging.normalize(error_image)
    assert kwargs["timeout"] == 20 and kwargs["stderr"] == subprocess.DEVNULL
    run.side_effect = subprocess.TimeoutExpired(exe, 20)
    with pytest.raises(AIError, match="timed out"):
        imaging.extract_text(error_image)


def test_uncertain_ocr_results_have_no_invented_cause():
    assert "No readable text" in imaging.explain_error("")
    assert "does not identify a specific cause" in imaging.explain_error("Status panel")


def test_live_tesseract_with_sample_when_installed(error_image):
    try:
        imaging._tesseract()
    except AIError:
        pytest.skip("Local Tesseract with English language data required")
    text = imaging.extract_text(error_image)
    assert "missing file" in text.casefold()
