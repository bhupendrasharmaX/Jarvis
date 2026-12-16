"""Decode a still image using the installed desktop extra when Pillow is unavailable."""

from ai.providers import AIError
from vision.imaging import MAX_IMAGE_BYTES, _check_size


def normalize_with_qt(raw: bytes) -> bytes:
    try:
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QImage, QImageReader, QPainter
    except ImportError:
        raise AIError("Install the desktop or vision extra to open images.") from None

    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt = b"png"
        offset = 8
        while offset + 12 <= len(raw):
            chunk = raw[offset + 4 : offset + 8]
            if chunk == b"acTL":
                raise AIError("Choose a single still image.")
            if chunk == b"IDAT":
                break
            offset += 12 + int.from_bytes(raw[offset : offset + 4], "big")
    elif raw.startswith(b"\xff\xd8"):
        fmt = b"jpeg"
    else:
        raise AIError("Choose a PNG or JPEG image.")
    source = QBuffer()
    source.setData(raw)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, fmt)
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(True)
    size = reader.size()
    _check_size(size.width(), size.height())
    image = reader.read()
    if image.isNull():
        raise AIError("Unable to decode this PNG or JPEG image.")
    clean = QImage(image.size(), QImage.Format.Format_RGB32)
    clean.fill(Qt.GlobalColor.white)
    with QPainter(clean) as painter:
        painter.drawImage(0, 0, image)
    output = QBuffer()
    output.open(QIODevice.OpenModeFlag.WriteOnly)
    if not clean.save(output, "PNG") or output.size() > MAX_IMAGE_BYTES:
        raise AIError("Unable to encode the image within the 16 MiB PNG limit.")
    return bytes(output.data())
