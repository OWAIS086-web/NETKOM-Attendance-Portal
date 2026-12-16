"""The Chats page: every message the WhatsApp bot received or sent in private chats, with the photos and
videos themselves.

The bot posts what it received and sent: text in small batches (POST /api/bot/chat) and each photo/video
with its file (POST /api/bot/chat/media). Files are stored once per content (data/chat_media/<sha256>),
so a logo sent with every reminder is kept only once. Messages (and files no message uses any more) older
than the keep_days setting are deleted.
"""
import hashlib
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from . import botapi
from .config import DATA_DIR
from .db import ChatMessage, Person, PersonPhoto, get_db
from .security import current_hr, hr_or_device

router = APIRouter(tags=["chats"])
MEDIA_DIR = DATA_DIR / "chat_media"
MAX_MEDIA = 20 * 1024 * 1024
KINDS = "^(text|photo|video|location|image)$"
TYPES = {".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".mp4": "video/mp4"}


class ChatIn(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    direction: str = Field(pattern="^(in|out)$")
    kind: str = Field("text", pattern=KINDS)
    text: str = Field("", max_length=4000)
    at: float | None = None          # unix seconds (when it happened); default now


def _digits(phone: str) -> str:
    return "".join(c for c in phone if c.isdigit())


def _owner(phones: dict[int, str], phone: str) -> int | None:
    tail = phone[-9:]
    for pid, p in phones.items():
        if _digits(p)[-9:] == tail:
            return pid
    return None


def _ext(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[4:8] == b"ftyp":
        return ".mp4"
    return None


def _store(data: bytes) -> str:
    ext = _ext(data)
    if ext is None:
        raise HTTPException(400, "Only JPEG, PNG, WebP photos and MP4 videos")
    name = hashlib.sha256(data).hexdigest() + ext
    f = MEDIA_DIR / name[:2] / name
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(f)
    return f"{name[:2]}/{name}"


def _add(db: Session, phones: dict, it: ChatIn, media: str | None = None) -> None:
    phone = _digits(it.phone)
    if not phone:
        return
    at = datetime.fromtimestamp(it.at) if it.at else datetime.now()
    db.add(ChatMessage(phone=phone, person_id=_owner(phones, phone), direction=it.direction, kind=it.kind,
                       text=it.text[:4000], media=media, at=at))


def _purge(db: Session) -> None:
    keep = int(botapi.settings(db).get("keep_days") or 90)
    old = db.query(ChatMessage).filter(ChatMessage.at < datetime.now() - timedelta(days=keep))
    files = {m for (m,) in old.with_entities(ChatMessage.media) if m}
    old.delete()
    db.flush()
    for m in files:
        if not db.query(ChatMessage.id).filter(ChatMessage.media == m).first():
            (MEDIA_DIR / m).unlink(missing_ok=True)


@router.post("/api/bot/chat")
def save_chat(items: list[ChatIn], db: Session = Depends(get_db), _=Depends(hr_or_device)):
    phones = botapi._phones()
    for it in items[:500]:
        _add(db, phones, it)
    _purge(db)
    db.commit()
    return {"saved": len(items)}


@router.post("/api/bot/chat/media")
async def save_chat_media(file: UploadFile = File(...), phone: str = Form(...), direction: str = Form(...),
                          kind: str = Form("photo"), text: str = Form(""), at: float | None = Form(None),
                          db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """One message with its photo/video."""
    data = await file.read(MAX_MEDIA + 1)
    if len(data) > MAX_MEDIA:
        raise HTTPException(413, "File too large")
    it = ChatIn(phone=phone, direction=direction, kind=kind, text=text[:4000], at=at)
    _add(db, botapi._phones(), it, _store(data))
    db.commit()
    return {"saved": 1}


@router.get("/api/chats")
def conversations(db: Session = Depends(get_db), _=Depends(current_hr)):
    """One row per phone, newest first: name, face photo?, last message, number of messages."""
    names = {i: n for i, n in db.query(Person.id, Person.name)}
    with_photo = {i for (i,) in db.query(PersonPhoto.person_id)}
    last_ids = db.query(func.max(ChatMessage.id)).group_by(ChatMessage.phone).subquery()
    counts = dict(db.query(ChatMessage.phone, func.count(ChatMessage.id)).group_by(ChatMessage.phone))
    rows = db.query(ChatMessage).filter(ChatMessage.id.in_(db.query(last_ids))).order_by(ChatMessage.at.desc())
    out = []
    for m in rows:
        pid = m.person_id or db.query(ChatMessage.person_id).filter(ChatMessage.phone == m.phone,
                                                                    ChatMessage.person_id.isnot(None)).scalar()
        out.append({"phone": m.phone, "person_id": pid, "name": names.get(pid), "has_photo": pid in with_photo,
                    "count": counts.get(m.phone, 0),
                    "last": {"direction": m.direction, "kind": m.kind, "text": m.text[:120],
                             "at": m.at.isoformat(timespec="seconds")}})
    return out


@router.get("/api/chats/media/{message_id}")
def chat_media(message_id: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    m = db.get(ChatMessage, message_id)
    f = MEDIA_DIR / m.media if m and m.media else None
    if f is None or not f.is_file() or MEDIA_DIR.resolve() not in f.resolve().parents:
        raise HTTPException(404, "No photo or video for this message")
    return FileResponse(f, media_type=TYPES.get(f.suffix, "application/octet-stream"),
                        headers={"Cache-Control": "private, max-age=86400"})


@router.get("/api/chats/{phone}")
def conversation(phone: str, limit: int = 500, db: Session = Depends(get_db), _=Depends(current_hr)):
    """The messages with one phone, oldest first (the newest `limit`)."""
    rows = (db.query(ChatMessage).filter(ChatMessage.phone == _digits(phone))
            .order_by(ChatMessage.at.desc(), ChatMessage.id.desc()).limit(max(1, min(limit, 2000))).all())
    return [{"id": m.id, "direction": m.direction, "kind": m.kind, "text": m.text, "media": bool(m.media),
             "at": m.at.isoformat(timespec="seconds")} for m in reversed(rows)]
