"""The photo or video each check-in / check-out was made from, kept on disk for HR to look at.

Files live in data/proofs/<YYYY-MM-DD>/<random>.jpg|.mp4 and the attendance record keeps the
path (proof_in / proof_out). Photos are shrunk to at most MAX_SIDE pixels. They show employees'
faces: they are deleted after "keep_days" (WhatsApp bot settings, default 90).
"""
import logging
import shutil
import uuid
from datetime import date, timedelta
from pathlib import Path

import cv2
import numpy as np

from .config import DATA_DIR

log = logging.getLogger("netkom.proofs")
ROOT = DATA_DIR / "proofs"
MAX_SIDE = 1600


def save(data: bytes, is_video: bool, day: date | None = None) -> str | None:
    """Store the file; returns its path relative to ROOT (None if it could not be stored)."""
    folder = ROOT / (day or date.today()).isoformat()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex}.{'mp4' if is_video else 'jpg'}"
        if is_video:
            (folder / name).write_bytes(data)
        else:
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                return None
            s = MAX_SIDE / max(img.shape[:2])
            if s < 1:
                img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                return None
            (folder / name).write_bytes(buf.tobytes())
        return f"{folder.name}/{name}"
    except OSError:
        log.exception("could not store proof file")
        return None


def path(rel: str | None) -> Path | None:
    """The stored file for a record's proof path, if it is still there (and inside ROOT)."""
    if not rel:
        return None
    f = (ROOT / rel).resolve()
    return f if f.is_file() and ROOT.resolve() in f.parents else None


def media_type(f: Path) -> str:
    return "video/mp4" if f.suffix == ".mp4" else "image/jpeg"


def cleanup(db, keep_days: int, today: date | None = None) -> int:
    """Delete proof folders older than keep_days and clear the records' paths. Returns folders removed."""
    from .db import Attendance
    if keep_days <= 0 or not ROOT.exists():
        return 0
    cutoff = (today or date.today()) - timedelta(days=keep_days)
    removed = 0
    for folder in ROOT.iterdir():
        try:
            day = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if folder.is_dir() and day < cutoff:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    if removed:
        db.query(Attendance).filter(Attendance.day < cutoff).update(
            {Attendance.proof_in: None, Attendance.proof_out: None}, synchronize_session=False)
        from .db import GroupPhoto
        db.query(GroupPhoto).filter(GroupPhoto.day < cutoff).update({GroupPhoto.proof: None}, synchronize_session=False)
        db.commit()
        log.info("deleted %d proof folders older than %d days", removed, keep_days)
    return removed
