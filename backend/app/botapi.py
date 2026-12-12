"""What the WhatsApp bot needs beyond photos: its settings, reminders, leave requests.

* Settings (HR, Sites & settings > WhatsApp bot): reminder times, the WhatsApp group(s) whose
  photos are recorded silently, and how long proof photos/videos are kept.
* Outbox: messages the bot sends first. Each minute the bot asks GET /api/bot/outbox; due
  check-in / check-out reminders and leave decisions are created here (once each, thanks to a
  unique key) and the bot reports back what it sent.
  - Check-in reminder: at the person's time (own, or the company default), on a work day that is
    not a holiday or approved leave, if they have not checked in yet.
  - Check-out reminder: at the person's check-out time, if they checked in and have not checked out.
  A reminder is only sent within window_min minutes of its time (so a bot that was offline does
  not send yesterday's reminders).
* Employees can set their own reminder times and ask for leave from the chat; leave asked for
  on WhatsApp is "pending" until HR approves it.
"""
import re
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import rules
from .db import LEAVE_KINDS, AppSetting, Attendance, BotMessage, Leave, Person, get_db
from .security import current_hr, hr_or_device
from .worktime import MIN_CHECKOUT_GAP_MIN, Calendar, ShiftRule, work_day

KEY = "whatsapp_bot"
DEFAULTS = {
    "reminders": True,
    "check_in": "08:00",
    "check_out": "17:00",
    "window_min": 180,
    "contact_days": 30,            # remind only people who wrote to the bot in the last N days
    "groups": ["UAE NETKOM HSE PROGRAM"],
    "group_attendance": True,
    "save_proofs": True,
    "keep_days": 90,
}
NOTICE_MAX_AGE = timedelta(days=3)
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

router = APIRouter(prefix="/api/bot", tags=["whatsapp bot"])


def settings(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    return {**DEFAULTS, **(row.value if row and row.value else {})}


def parse_hhmm(value: str | None) -> time | None:
    m = _HHMM.match((value or "").strip())
    return time(int(m.group(1)), int(m.group(2))) if m else None


def clean_time(value: str | None) -> str | None:
    """'HH:MM' (normalised), 'off', or None (= company default)."""
    if value is None or str(value).strip().lower() in ("", "default"):
        return None
    if str(value).strip().lower() == "off":
        return "off"
    t = parse_hhmm(value)
    if t is None:
        raise HTTPException(400, f"Time must be HH:MM, 'off' or empty: {value!r}")
    return t.strftime("%H:%M")


# ------------------------------------------------------------------ settings
class SettingsIn(BaseModel):
    reminders: bool = True
    check_in: str = "08:00"
    check_out: str = "17:00"
    window_min: int = Field(180, ge=15, le=720)
    contact_days: int = Field(30, ge=0, le=365)
    groups: list[str] = Field(default_factory=list, max_length=10)
    group_attendance: bool = True
    save_proofs: bool = True
    keep_days: int = Field(90, ge=1, le=3650)

    @field_validator("check_in", "check_out")
    @classmethod
    def hhmm(cls, v):
        t = parse_hhmm(v)
        if t is None:
            raise ValueError("time must be HH:MM")
        return t.strftime("%H:%M")

    @field_validator("groups")
    @classmethod
    def names(cls, v):
        return [g.strip()[:100] for g in v if g.strip()]


@router.get("/settings")
def get_settings(db: Session = Depends(get_db), _=Depends(hr_or_device)):
    return settings(db)


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=body.model_dump()))
    else:
        row.value = body.model_dump()
    db.commit()
    return settings(db)


# ------------------------------------------------------------------ outbox
def _phones() -> dict[int, str]:
    from .whatsapp_ctl import _read_map
    try:
        return _read_map()
    except (OSError, ValueError, KeyError):
        return {}


def _queue(db: Session, key: str, person_id: int, text: str) -> None:
    if db.query(BotMessage.id).filter(BotMessage.key == key).first():
        return
    db.add(BotMessage(key=key, person_id=person_id, text=text))
    try:
        db.commit()
    except IntegrityError:   # another request queued it first
        db.rollback()


def _what(db: Session, person: Person, base: dict) -> str:
    return "video selfie" if rules.for_person(db, person, base)["proof"] == "video" else "photo"


def queue_reminders(db: Session, now: datetime | None = None) -> None:
    """Create the reminders that are due now (each once)."""
    cfg = settings(db)
    if not cfg["reminders"]:
        return
    now = now or datetime.now()
    window = timedelta(minutes=int(cfg["window_min"]))
    phones = _phones()
    if not phones:
        return
    cal = Calendar(db, now.date() - timedelta(days=1), now.date())
    base = rules.defaults(db)
    for person in db.query(Person).filter(Person.id.in_(list(phones))):
        rule = ShiftRule.of(cal.shift_of(person))
        day = work_day(now, rule)
        if day in cal.holidays or cal.leave_on(person.id, day) or (rule is not None and not rule.is_workday(day)):
            continue
        rec = db.query(Attendance).filter_by(person_id=person.id, day=day).first()
        first = person.name.split()[0] if person.name else "there"
        t_in = None if person.remind_in == "off" else parse_hhmm(person.remind_in or cfg["check_in"])
        if t_in and rec is None:
            at = datetime.combine(day, t_in)
            if at <= now < at + window:
                _queue(db, f"in:{person.id}:{day}", person.id,
                       f"⏰ Good morning {first}! You have not checked in yet today.\n"
                       f"Please send your *{_what(db, person, base)}* now to mark your attendance.\n\n"
                       "_Reply *remind off* to stop reminders, or *remind 07:30 17:00* to change the times._")
        t_out = None if person.remind_out == "off" else parse_hhmm(person.remind_out or cfg["check_out"])
        if t_out and rec is not None and rec.check_out is None:
            at = datetime.combine(day, t_out)
            if rule is not None and rule.overnight and t_out < rule.start:
                at += timedelta(days=1)
            if at <= now < at + window and now - rec.check_in >= timedelta(minutes=MIN_CHECKOUT_GAP_MIN):
                _queue(db, f"out:{person.id}:{day}", person.id,
                       f"⏰ {first}, don't forget to *check out*: send your {_what(db, person, base)} again "
                       "before you leave.")


def leave_decided(db: Session, lv: Leave) -> None:
    person = db.get(Person, lv.person_id)
    first = person.name.split()[0] if person and person.name else "there"
    when = lv.start.strftime("%d %b") + ("" if lv.end == lv.start else f" – {lv.end.strftime('%d %b')}")
    text = (f"✅ {first}, your {lv.kind} leave for {when} was *approved*." if lv.status == "approved" else
            f"❌ {first}, your {lv.kind} leave request for {when} was *not approved*. Please contact HR.")
    _queue(db, f"leave:{lv.id}:{lv.status}", lv.person_id, text)


@router.get("/outbox")
def outbox(db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """Messages for the bot to send now: [{id, person_id, phone, text}]."""
    queue_reminders(db)
    cfg = settings(db)
    now = datetime.now()
    phones = _phones()
    out = []
    for m in db.query(BotMessage).filter(BotMessage.sent_at.is_(None)).order_by(BotMessage.id):
        reminder = m.key.startswith(("in:", "out:"))
        too_old = now - m.created_at > (timedelta(minutes=int(cfg["window_min"])) if reminder else NOTICE_MAX_AGE)
        if too_old or m.person_id not in phones:
            m.sent_at, m.result = now, "expired"
            continue
        out.append({"id": m.id, "person_id": m.person_id, "phone": phones[m.person_id], "text": m.text})
    db.commit()
    sync = sync_state(db)
    return {"messages": out, "contact_days": cfg["contact_days"],
            "sync_request": sync["requested_at"] if sync["requested_at"] and not sync["done_at"] else None}


# ------------------------------------------------------------------ "Sync today" on the group page
SYNC_KEY = "group_sync"


def sync_state(db: Session) -> dict:
    row = db.get(AppSetting, SYNC_KEY)
    return {"requested_at": None, "done_at": None, "note": None, **(row.value if row and row.value else {})}


def _save_sync(db: Session, value: dict) -> dict:
    row = db.get(AppSetting, SYNC_KEY)
    if row is None:
        db.add(AppSetting(key=SYNC_KEY, value=value))
    else:
        row.value = value
    db.commit()
    return sync_state(db)


@router.post("/group-sync")
def request_group_sync(db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR asks the bot to fetch today's photos from the watched group(s) again (e.g. posted while
    the bot was off). The bot picks the request up within a minute; nothing is sent to the group."""
    return _save_sync(db, {"requested_at": datetime.now().isoformat(timespec="seconds"), "done_at": None, "note": None})


class SyncDoneIn(BaseModel):
    requested_at: str
    note: str = Field("", max_length=300)


@router.post("/group-sync/done")
def group_sync_done(body: SyncDoneIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    cur = sync_state(db)
    if cur["requested_at"] != body.requested_at:
        return cur          # an older request; a newer one is waiting
    return _save_sync(db, {**cur, "done_at": datetime.now().isoformat(timespec="seconds"), "note": body.note or None})


class SentItem(BaseModel):
    id: int
    result: str = Field("sent", pattern="^(sent|skipped|failed)$")


@router.post("/outbox/sent")
def outbox_sent(items: list[SentItem], db: Session = Depends(get_db), _=Depends(hr_or_device)):
    now = datetime.now()
    for it in items:
        m = db.get(BotMessage, it.id)
        if m and m.sent_at is None and it.result != "failed":
            m.sent_at, m.result = now, it.result
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ from the chat
class ReminderIn(BaseModel):
    check_in: str | None = None
    check_out: str | None = None


def _person(db: Session, pid: int) -> Person:
    person = db.get(Person, pid)
    if person is None:
        raise HTTPException(404, "Person not found")
    return person


@router.put("/reminders/{person_id}")
def set_reminders(person_id: int, body: ReminderIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """Own reminder times: 'HH:MM', 'off', or empty for the company default."""
    person = _person(db, person_id)
    person.remind_in, person.remind_out = clean_time(body.check_in), clean_time(body.check_out)
    db.commit()
    cfg = settings(db)
    return {"check_in": person.remind_in or cfg["check_in"], "check_out": person.remind_out or cfg["check_out"],
            "own": [person.remind_in, person.remind_out], "enabled": cfg["reminders"]}


@router.get("/reminders/{person_id}")
def get_reminders(person_id: int, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    person = _person(db, person_id)
    cfg = settings(db)
    return {"check_in": person.remind_in or cfg["check_in"], "check_out": person.remind_out or cfg["check_out"],
            "own": [person.remind_in, person.remind_out], "enabled": cfg["reminders"]}


class LeaveRequestIn(BaseModel):
    person_id: int
    start: date
    end: date
    kind: str = "annual"
    note: str | None = Field(None, max_length=200)

    @field_validator("kind")
    @classmethod
    def known(cls, kind):
        return kind if kind in LEAVE_KINDS else "other"


@router.post("/leave")
def request_leave(body: LeaveRequestIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """A leave request from WhatsApp: stored as pending until HR approves it."""
    from .admin_api import add_leave, leave_json
    person = _person(db, body.person_id)
    if body.start < date.today() - timedelta(days=7):
        raise HTTPException(400, "Leave can be requested at most 7 days back")
    lv = add_leave(db, person, body.start, body.end, body.kind, body.note, status="pending", source="whatsapp")
    return leave_json(lv, {person.id: person.name})
