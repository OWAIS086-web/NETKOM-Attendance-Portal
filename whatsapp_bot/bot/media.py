"""Image / video validation and temporary file handling."""
from __future__ import annotations

import contextlib
import os
import tempfile
import time
from pathlib import Path

ALLOWED = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "video/mp4": ".mp4"}


class InvalidImage(ValueError):
    pass


def sniff_type(data: bytes) -> str | None:
    """Detect the real type from magic bytes; the declared mimetype is not trusted."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:8] == b"ftyp":   # MP4 / 3GP, what WhatsApp sends for videos and video notes
        return "video/mp4"
    return None


def validate_image(data: bytes, max_bytes: int) -> str:
    if not data:
        raise InvalidImage("empty image")
    if len(data) > max_bytes:
        raise InvalidImage("image too large")
    kind = sniff_type(data)
    if kind is None or kind.startswith("video/"):
        raise InvalidImage("unsupported image type")
    return kind


def validate_video(data: bytes, max_bytes: int) -> str:
    if not data:
        raise InvalidImage("empty video")
    if len(data) > max_bytes:
        raise InvalidImage("video too large")
    if sniff_type(data) != "video/mp4":
        raise InvalidImage("unsupported video type")
    return "video/mp4"


@contextlib.contextmanager
def temp_image(data: bytes, kind: str, directory: Path):
    """Write the image to a private temp file and always delete it."""
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=ALLOWED[kind], prefix="wa_", dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        yield path
    finally:
        with contextlib.suppress(OSError):
            path.unlink()


def sweep_temp(directory: Path, older_than_s: int = 3600) -> int:
    """Remove leftovers from a crashed run."""
    removed = 0
    cutoff = time.time() - older_than_s
    for p in directory.glob("wa_*"):
        with contextlib.suppress(OSError):
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                removed += 1
    return removed
