"""The Chats page: every message the WhatsApp bot received or sent in private chats, with the photos and
videos themselves.

The bot posts what it received and sent: text in small batches (POST /api/bot/chat) and each photo/video
with its file (POST /api/bot/chat/media). Files are stored once per content (data/chat_media/<sha256>),
so a logo sent with every reminder is kept only once. Messages (and files no message uses any more) older
than the keep_days setting are deleted. HR can also delete a whole chat (DELETE /api/chats/{phone}).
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
from .db import AppSetting, ChatMessage, Person, PersonPhoto, get_db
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


def _delete(db: Session, rows) -> int:
    """Delete these messages, and their photo/video files that no other message uses. Returns how many."""
    files = {m for (m,) in rows.with_entities(ChatMessage.media) if m}
    n = rows.delete(synchronize_session=False)
    db.flush()
    for m in files:
        if not db.query(ChatMessage.id).filter(ChatMessage.media == m).first():
            (MEDIA_DIR / m).unlink(missing_ok=True)
    return n


def _purge(db: Session) -> None:
    keep = int(botapi.settings(db).get("keep_days") or 90)
    _delete(db, db.query(ChatMessage).filter(ChatMessage.at < datetime.now() - timedelta(days=keep)))


@router.post("/api/bot/chat")
def save_chat(items: list[ChatIn], db: Session = Depends(get_db), _=Depends(hr_or_device)):
    phones = botapi._phones()
    for it in items[:500]:
        _add(db, phones, it)
    _purge(db)
    db.commit()
    return {"saved": len(items)}


CONTACTS_KEY = "wa_contacts"


class ContactIn(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    name: str = Field("", max_length=100)
    at: float | None = None
    saved: bool | None = None       # saved in the bot phone's contacts
    chatted: bool | None = None     # wrote to the bot at least once


def wa_contacts(db: Session) -> dict[str, dict]:
    """{phone: {"name", "at"}}: numbers saved in the bot phone's contacts, and private chats where the person
    wrote to the bot (read from WhatsApp; the bot posts them: POST /api/bot/contacts)."""
    row = db.get(AppSetting, CONTACTS_KEY)
    return dict(row.value) if row and row.value else {}


@router.post("/api/bot/contacts")
def save_contacts(items: list[ContactIn], replace: bool = False, db: Session = Depends(get_db),
                  _=Depends(hr_or_device)):
    """replace=true: the bot sends its whole list (every 30 minutes), so contacts deleted on the phone go away."""
    known = {} if replace else wa_contacts(db)
    for it in items[:500]:
        phone = _digits(it.phone)
        if not phone:
            continue
        old = known.get(phone) or {}
        known[phone] = {"name": it.name.strip() or old.get("name") or "", "at": max(it.at or 0, old.get("at") or 0),
                        "saved": bool(it.saved) if it.saved is not None else bool(old.get("saved")),
                        "chatted": bool(it.chatted or old.get("chatted"))}
    row = db.get(AppSetting, CONTACTS_KEY)
    if row is None:
        db.add(AppSetting(key=CONTACTS_KEY, value=known))
    else:
        row.value = known
    db.commit()
    return {"saved": len(items[:500]), "total": len(known)}


TOLD_KEY = "wa_told"


class IdentityIn(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    name: str = Field("", max_length=100)
    employee_id: str = Field("", max_length=30)


def told(db: Session) -> dict[str, dict]:
    """{phone: {"name", "employee_id", "at"}}: what people not saved on the bot phone told the bot about
    themselves (it asks them). Kept apart from wa_contacts, which the bot replaces every 30 minutes."""
    row = db.get(AppSetting, TOLD_KEY)
    return dict(row.value) if row and row.value else {}


@router.post("/api/bot/identity")
def save_identity(body: IdentityIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    phone = _digits(body.phone)
    if not phone:
        raise HTTPException(422, "phone required")
    known = told(db)
    old = known.get(phone) or {}
    known[phone] = {"name": body.name.strip() or old.get("name") or "",
                    "employee_id": body.employee_id.strip() or old.get("employee_id") or "",
                    "at": datetime.now().isoformat(timespec="seconds")}
    row = db.get(AppSetting, TOLD_KEY)
    if row is None:
        db.add(AppSetting(key=TOLD_KEY, value=known))
    else:
        row.value = known
    db.commit()
    return known[phone]


@router.get("/api/bot/contacts")
def list_contacts(db: Session = Depends(get_db), _=Depends(current_hr)):
    """The Saved contacts page: every number saved on the bot phone and everyone who chatted with the bot
    (the only people who get reminders), with the name saved on the phone."""
    out = {p: {"phone": p, "name": v.get("name") or "", "at": v.get("at"), "saved": bool(v.get("saved")),
               "chatted": bool(v.get("chatted"))} for p, v in wa_contacts(db).items()}
    for (p,) in db.query(ChatMessage.phone).filter(ChatMessage.direction == "in").distinct():
        if p:
            out.setdefault(p, {"phone": p, "name": "", "at": None, "saved": False, "chatted": False})["chatted"] = True
    for p, v in told(db).items():          # name / employee ID the person sent the bot
        r = out.setdefault(p, {"phone": p, "name": "", "at": None, "saved": False, "chatted": True})
        r["told_name"], r["employee_id"] = v.get("name") or "", v.get("employee_id") or ""
        if not r["name"]:
            r["name"] = r["told_name"]
    return sorted(out.values(), key=lambda r: ((r["name"] or "~").lower(), r["phone"]))


SYNC_KEY = "contacts_sync"


def _sync_state(db: Session) -> dict:
    row = db.get(AppSetting, SYNC_KEY)
    v = dict(row.value) if row and row.value else {}
    return {"requested_at": v.get("requested_at"), "done_at": v.get("done_at"), "note": v.get("note") or ""}


def _save_sync(db: Session, value: dict) -> dict:
    row = db.get(AppSetting, SYNC_KEY)
    if row is None:
        db.add(AppSetting(key=SYNC_KEY, value=value))
    else:
        row.value = value
    db.commit()
    return _sync_state(db)


@router.post("/api/bot/contacts/sync")
def request_contacts_sync(db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR pressed Sync: the bot reads WhatsApp again (saved contacts + who chatted) within ~30 seconds."""
    return _save_sync(db, {"requested_at": datetime.now().isoformat(timespec="seconds"), "done_at": None, "note": ""})


@router.get("/api/bot/contacts/sync")
def contacts_sync_state(db: Session = Depends(get_db), _=Depends(hr_or_device)):
    s = _sync_state(db)
    return {**s, "pending": bool(s["requested_at"] and not s["done_at"])}


class SyncDoneIn(BaseModel):
    note: str = Field("", max_length=300)


@router.post("/api/bot/contacts/sync/done")
def contacts_sync_done(body: SyncDoneIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    s = _sync_state(db)
    return _save_sync(db, {**s, "done_at": datetime.now().isoformat(timespec="seconds"), "note": body.note})


@router.get("/api/bot/chat/senders")
def chat_senders(db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """Every number that wrote to the bot itself (saved its number and messaged it): the chats read from
    WhatsApp at the QR scan, plus the Chats page history. The bot only sends ConnectsPlus reminders to
    these numbers, never to someone who has not written first."""
    rows = db.query(ChatMessage.phone).filter(ChatMessage.direction == "in").distinct()
    chatted = {p for p, v in wa_contacts(db).items() if v.get("chatted")}   # not numbers only saved on the phone
    return {"phones": sorted({p for (p,) in rows if p} | chatted)}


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


@router.delete("/api/chats/{phone}")
def delete_conversation(phone: str, db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR deletes a whole chat from the portal (messages and their photos/videos). Only the portal's copy:
    the chat on the bot's phone stays, and new messages from this number show up again."""
    n = _delete(db, db.query(ChatMessage).filter(ChatMessage.phone == _digits(phone)))
    if not n:
        raise HTTPException(404, "No chat with this number")
    db.commit()
    return {"deleted": n}
