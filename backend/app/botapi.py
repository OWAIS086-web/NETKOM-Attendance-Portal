"""What the WhatsApp bot needs beyond photos: settings, reminders, leave and login requests.

* Settings (HR, WhatsApp page): reminder times, the WhatsApp group(s) whose
  photos are recorded silently, and how long proof photos/videos are kept.
* Outbox: messages the bot sends first. Each minute the bot asks GET /api/bot/outbox; due
  check-in / check-out reminders are created here (once each, thanks to a
  unique key) and the bot reports back what it sent.
  - Missed check-in reminders: at three or four times a day (reminder_times, e.g. 08:00 09:00
    10:00 11:00) the bot reminds everyone whose check-in is still missing. They stop as soon as
    a check-in is recorded (a reminder queued but not yet sent is dropped), and nobody with
    leave asked for or approved that day is reminded. A person's own time replaces the rounds
    before it; "off" stops them.
  - Check-out reminder: at the person's check-out time, if they checked in and have not checked out.
  A reminder is only sent within window_min minutes of its time (so a bot that was offline does
  not send yesterday's reminders).
  - ConnectsPlus (connects.py): nobody ConnectsPlus lists as checked in today ("pending checkout",
    matched by phone) gets a check-in reminder, and a queued one is dropped once it does; they get the
    check-out reminder (check out on the app) instead. Someone in neither ConnectsPlus list (not on
    ConnectsPlus, another phone number, or already checked out) is reminded from this portal's records. If ConnectsPlus cannot be
    reached, the reminders work from this portal's own records as before.
* Employees can set their own reminder times from the chat, ask for leave (pending until HR
  decides) and report a forgotten login (HelpRequest, approved by the HR Manager first). HR
  decides on the WhatsApp page; the employee is told on WhatsApp.
"""
import re
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import connects, rules
from .db import AppSetting, Attendance, BotMessage, GuestRequest, HelpRequest, Leave, Person, get_db
from .security import current_hr, hr_or_device
from .worktime import MIN_CHECKOUT_GAP_MIN

KEY = "whatsapp_bot"
DEFAULTS = {
    "reminders": True,
    "reminder_times": ["09:00", "10:00", "11:00"],   # check-in rounds: the first asks to check in, later ones say it is missing
    "hr_contact": "",              # shared with people not on the employee list who ask how to reach HR
    "bot_name": "Rehnuma",         # the bot's name in its greetings and its WhatsApp profile name
    "app_name": "Connect",         # Netkom's attendance app employees check in on first (the bot is the backup)
    "check_out": "17:00",
    "work_days": [0, 1, 2, 3, 4, 5],   # reminders only on these days (Monday = 0): Monday to Saturday, Sunday off
    "window_min": 180,
    "contact_days": 30,            # remind only people who wrote to the bot in the last N days
    "app_reminders": True,         # the bot also reminds everyone ConnectsPlus lists as not checked in
    "app_reminder_rounds": 1,      # ... at the first N reminder_times (they never wrote to the bot: ban risk)
    "groups": [],                  # WhatsApp group attendance is off in Rehnuma (group photos are HSE AI's)
    "group_attendance": False,
    "save_proofs": True,
    "keep_days": 90,
}
NOTICE_MAX_AGE = timedelta(days=3)
# Attendance from WhatsApp group photos is removed from Rehnuma: the HSE group belongs to HSE AI, which has its
# own WhatsApp link. Rehnuma's bot gets no group to watch from these settings, so it reads no group at all.
GROUPS_IN_ATTENDANCE = False
_HHMM = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

router = APIRouter(prefix="/api/bot", tags=["whatsapp bot"])


def settings(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    cfg = {**DEFAULTS, **(row.value if row and row.value else {})}
    if "reminder_times" not in (row.value if row and row.value else {}) and cfg.get("check_in"):
        # settings saved before the rounds existed: the old single time becomes the first round
        first = cfg["check_in"]
        cfg["reminder_times"] = sorted({first, *[t for t in DEFAULTS["reminder_times"] if t > first]})[:4]
    cfg["check_in"] = cfg["reminder_times"][0]
    if not GROUPS_IN_ATTENDANCE:      # Rehnuma reads no WhatsApp group: the bot ignores every group message
        cfg["groups"], cfg["group_attendance"] = [], False
    return cfg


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
    reminder_times: list[str] = Field(default_factory=lambda: list(DEFAULTS["reminder_times"]),
                                      min_length=1, max_length=4)
    check_out: str = "17:00"
    work_days: list[int] = Field(default_factory=lambda: list(DEFAULTS["work_days"]), min_length=1, max_length=7)
    app_name: str = Field("Connect", min_length=1, max_length=40)
    bot_name: str = Field("Rehnuma", min_length=1, max_length=25)
    hr_contact: str = Field("", max_length=120)
    window_min: int = Field(180, ge=15, le=720)
    contact_days: int = Field(30, ge=0, le=365)
    app_reminders: bool = True
    app_reminder_rounds: int = Field(1, ge=1, le=4)
    groups: list[str] = Field(default_factory=list, max_length=10)
    group_attendance: bool = True
    save_proofs: bool = True
    keep_days: int = Field(90, ge=1, le=3650)

    @field_validator("check_out")
    @classmethod
    def hhmm(cls, v):
        t = parse_hhmm(v)
        if t is None:
            raise ValueError("time must be HH:MM")
        return t.strftime("%H:%M")

    @field_validator("reminder_times")
    @classmethod
    def rounds(cls, v):
        out = set()
        for x in v:
            t = parse_hhmm(x)
            if t is None:
                raise ValueError("reminder times must be HH:MM")
            out.add(t.strftime("%H:%M"))
        return sorted(out)

    @field_validator("work_days")
    @classmethod
    def days(cls, v):
        if any(d not in range(7) for d in v):
            raise ValueError("work days are 0 (Monday) to 6 (Sunday)")
        return sorted(set(v))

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


def rounds_for(person: Person, cfg: dict) -> list[time]:
    """Missed check-in reminder times for a person today: the company rounds, or their own time
    followed by the company rounds after it; [] when they switched reminders off."""
    if person.remind_in == "off":
        return []
    company = sorted(t for t in (parse_hhmm(x) for x in cfg["reminder_times"]) if t)
    own = parse_hhmm(person.remind_in)
    return [own] + [t for t in company if t > own] if own else company


def on_leave(db: Session, person_id: int, day: date) -> Leave | None:
    """Leave asked for (pending) or approved that covers the day."""
    return db.query(Leave).filter(Leave.person_id == person_id, Leave.start <= day, Leave.end >= day,
                                  Leave.status != "rejected").first()


def said_app_checkin(db: Session, person_id: int, day: date) -> bool:
    """The employee told the bot they checked in on the attendance app that day."""
    start = datetime.combine(day, time())
    return db.query(HelpRequest.id).filter(HelpRequest.person_id == person_id, HelpRequest.kind == "app_checkin",
                                           HelpRequest.created_at >= start,
                                           HelpRequest.created_at < start + timedelta(days=1)).first() is not None


def queue_reminders(db: Session, now: datetime | None = None) -> None:
    """Create the reminders that are due now (each once)."""
    cfg = settings(db)
    if not cfg["reminders"]:
        return
    now = now or datetime.now()
    if now.weekday() not in cfg.get("work_days", DEFAULTS["work_days"]):
        return                     # an off day (Sunday): no check-in or check-out reminders
    window = timedelta(minutes=int(cfg["window_min"]))
    phones = _phones()
    if not phones:
        return
    base = rules.defaults(db)
    day = now.date()
    app_data = connects.fetch() if day == date.today() else None    # ConnectsPlus only knows today
    for person in db.query(Person).filter(Person.id.in_(list(phones))):
        rec = db.query(Attendance).filter_by(person_id=person.id, day=day).first()
        first = person.name.split()[0] if person.name else "there"
        times = rounds_for(person, cfg)
        on_app = connects.status(phones[person.id], app_data)
        if (rec is None and times and on_app != connects.PENDING_CHECKOUT and not on_leave(db, person.id, day)
                and not said_app_checkin(db, person.id, day)):
            for i, t in enumerate(times):
                at = datetime.combine(day, t)
                until = datetime.combine(day, times[i + 1]) if i + 1 < len(times) else at + window
                if not at <= now < min(until, at + window):
                    continue
                app = cfg["app_name"]
                if i == 0 and t < time(11, 0):      # a first round from 11:00 on (e.g. 12:00) says "missing"
                    text = (f"⏰ Good morning {first}! Please mark your *check-in* on *{app}* as you start your "
                            "day, so your attendance is marked.")
                else:
                    text = (f"⏰ {first}, your *check-in is missing* for today. Please check in on *{app}* now, "
                            "otherwise today counts as absent.")
                _queue(db, f"in:{person.id}:{day}:{t.strftime('%H%M')}", person.id,
                       text + f"\n\n_Problem with the app or phone? Tell me, and you can check in here with a "
                              f"{_what(db, person, base)}. Already checked in on {app}, or on leave? Just tell me._")
        t_out = None if person.remind_out == "off" else parse_hhmm(person.remind_out or cfg["check_out"])
        if t_out and rec is not None and rec.check_out is None:
            at = datetime.combine(day, t_out)
            if at <= now < at + window and now - rec.check_in >= timedelta(minutes=MIN_CHECKOUT_GAP_MIN):
                _queue(db, f"out:{person.id}:{day}", person.id,
                       f"⏰ {first}, don't forget to *check out*: send your {_what(db, person, base)} again "
                       "before you leave.")
        elif t_out and rec is None and on_app == connects.PENDING_CHECKOUT:     # checked in on ConnectsPlus
            at = datetime.combine(day, t_out)
            if at <= now < at + window:
                _queue(db, f"out:{person.id}:{day}", person.id,
                       f"⏰ {first}, don't forget to *check out* on *{cfg['app_name']}* before you leave.")


def _checked_in_since(db: Session, key: str, phones: dict | None = None, app_data: dict | None = None) -> bool:
    """A queued "in:<person>:<day>:..." reminder whose check-in has been recorded since (here, or on
    ConnectsPlus for today)."""
    parts = key.split(":")
    if parts[0] != "in" or len(parts) < 3:
        return False
    try:
        pid, day = int(parts[1]), date.fromisoformat(parts[2])
    except ValueError:
        return False
    if (db.query(Attendance.id).filter_by(person_id=pid, day=day).first() is not None
            or said_app_checkin(db, pid, day)):
        return True
    app = connects.status((phones or {}).get(pid), app_data) if app_data is not None and day == date.today() else None
    return app == connects.PENDING_CHECKOUT


@router.get("/outbox")
def outbox(db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """Messages for the bot to send now: [{id, person_id, phone, text}]."""
    queue_reminders(db)
    cfg = settings(db)
    now = datetime.now()
    phones = _phones()
    app_data = connects.fetch()
    out = []
    for m in db.query(BotMessage).filter(BotMessage.sent_at.is_(None)).order_by(BotMessage.id):
        reminder = m.key.startswith(("in:", "out:"))
        too_old = now - m.created_at > (timedelta(minutes=int(cfg["window_min"])) if reminder else NOTICE_MAX_AGE)
        if too_old or m.person_id not in phones:
            m.sent_at, m.result = now, "expired"
            continue
        if _checked_in_since(db, m.key, phones, app_data):      # checked in meanwhile: the reminder is not needed
            m.sent_at, m.result = now, "cancelled"
            continue
        out.append({"id": m.id, "person_id": m.person_id, "phone": phones[m.person_id], "text": m.text,
                    "kind": m.key.split(":")[0] if reminder else "notice"})   # in | out: at most once a day
    db.commit()
    for g in db.query(GuestRequest).filter(GuestRequest.reply.isnot(None), GuestRequest.reply_sent_at.is_(None)):
        if g.decided_at and now - g.decided_at > NOTICE_MAX_AGE:
            g.reply_sent_at = now
            continue
        out.append({"id": -g.id, "person_id": None, "phone": g.phone, "text": g.reply, "kind": "notice",
                    "guest": True})                    # not a registered person: HR's answer to their request
    db.commit()
    sync = sync_state(db)
    return {"messages": out, "contact_days": cfg["contact_days"],
            "sync_request": sync["requested_at"] if sync["requested_at"] and not sync["done_at"] else None}


@router.get("/app-status/{person_id}")
def app_status(person_id: int, _=Depends(hr_or_device)):
    """Today's attendance on ConnectsPlus for a person (matched by their WhatsApp phone):
    {"state": not_marked | pending_checkout | not_listed | unknown}."""
    st = connects.status(_phones().get(person_id))
    return {"state": st or "unknown"}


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
        if it.id < 0:                                  # an answer to a request from an unregistered number
            g = db.get(GuestRequest, -it.id)
            if g and g.reply_sent_at is None and it.result != "failed":
                g.reply_sent_at = now
            continue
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
    return _reminder_json(person, cfg)


def _reminder_json(person: Person, cfg: dict) -> dict:
    return {"check_in": person.remind_in or cfg["check_in"], "check_out": person.remind_out or cfg["check_out"],
            "rounds": [t.strftime("%H:%M") for t in rounds_for(person, cfg)],
            "own": [person.remind_in, person.remind_out], "enabled": cfg["reminders"]}


@router.get("/reminders/{person_id}")
def get_reminders(person_id: int, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    return _reminder_json(_person(db, person_id), settings(db))


# ------------------------------------------------------------------ requests from the chat
LEAVE_KINDS = ("annual", "sick", "casual", "unpaid", "other")


class LeaveRequestIn(BaseModel):
    person_id: int
    start: date
    end: date
    kind: str = "other"
    note: str | None = Field(None, max_length=200)

    @field_validator("kind")
    @classmethod
    def known(cls, kind):
        return kind if kind in LEAVE_KINDS else "other"


def leave_json(lv: Leave, name: str | None) -> dict:
    return {"id": lv.id, "person_id": lv.person_id, "name": name, "start": lv.start.isoformat(),
            "end": lv.end.isoformat(), "days": (lv.end - lv.start).days + 1, "kind": lv.kind, "note": lv.note,
            "status": lv.status or "approved"}


@router.post("/leave")
def request_leave(body: LeaveRequestIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """A leave request from WhatsApp: pending until HR approves it on the WhatsApp page."""
    person = _person(db, body.person_id)
    if body.end < body.start:
        raise HTTPException(400, "The leave ends before it starts")
    if body.start < date.today() - timedelta(days=7) or (body.end - body.start).days > 60:
        raise HTTPException(400, "Leave can start at most 7 days back and last at most 60 days")
    overlap = db.query(Leave).filter(Leave.person_id == person.id, Leave.start <= body.end, Leave.end >= body.start,
                                     Leave.status != "rejected").first()
    if overlap:
        raise HTTPException(409, f"You already asked for leave from {overlap.start:%d %b} to {overlap.end:%d %b}")
    lv = Leave(person_id=person.id, start=body.start, end=body.end, kind=body.kind, note=body.note,
               status="pending", source="whatsapp")
    db.add(lv)
    db.commit()
    return leave_json(lv, person.name)


class HelpIn(BaseModel):
    person_id: int
    kind: str = Field("login", pattern=r"^(login|problem|app_checkin)$")
    note: str | None = Field(None, max_length=300)


def help_json(h: HelpRequest, name: str | None) -> dict:
    return {"id": h.id, "person_id": h.person_id, "name": name, "kind": h.kind, "note": h.note, "status": h.status,
            "created_at": h.created_at.isoformat(timespec="seconds"),
            "decided_at": h.decided_at.isoformat(timespec="seconds") if h.decided_at else None}


@router.post("/help")
def request_help(body: HelpIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """From the chat: "login" (forgotten login, waits for the HR Manager's approval), "problem"
    (an attendance problem the bot could not solve, for HR to look at) or "app_checkin" (the
    employee says they checked in on the attendance app: that day's reminders stop; it is noted
    for HR, not recorded as a verified check-in). One open login request per person, one
    app_checkin per day; HR is emailed about login and problem requests when email is set up."""
    person = _person(db, body.person_id)
    if body.kind == "app_checkin":
        if said_app_checkin(db, person.id, date.today()):
            h = (db.query(HelpRequest).filter_by(person_id=person.id, kind="app_checkin")
                 .order_by(HelpRequest.id.desc()).first())
            return {**help_json(h, person.name), "already": True}
        h = HelpRequest(person_id=person.id, kind="app_checkin", note=body.note, status="noted")
        db.add(h)
        db.commit()
        return {**help_json(h, person.name), "already": False}
    open_ = db.query(HelpRequest).filter_by(person_id=person.id, kind=body.kind, status="pending").first()
    if open_ and body.kind == "login":
        return {**help_json(open_, person.name), "already": True}
    h = HelpRequest(person_id=person.id, kind=body.kind, note=body.note)
    db.add(h)
    db.commit()
    from . import alerts
    if alerts.configured():
        login = body.kind == "login"
        what = "says they forgot their login." if login else f"reports an attendance problem: {body.note or ''}"
        try:
            alerts.send_email(f"[NETKOM] {'Login recovery request' if login else 'Attendance problem'}: {person.name}",
                              f"{person.name} ({person.employee_code or 'no code'}) {what}\n"
                              "See it in the portal: WhatsApp page > Requests from WhatsApp.")
        except Exception:   # noqa: BLE001 - the request is stored; the email is only a heads-up
            pass
    return {**help_json(h, person.name), "already": False}


class DecisionIn(BaseModel):
    approve: bool


class GuestIn(BaseModel):
    phone: str = Field(min_length=5, max_length=20)
    name: str = Field("", max_length=100)
    kind: str = Field("problem", pattern=r"^(leave|login|problem|app_checkin|reminder)$")
    note: str | None = Field(None, max_length=300)


def guest_json(g: GuestRequest) -> dict:
    return {"id": g.id, "phone": g.phone, "name": g.name, "kind": g.kind, "note": g.note, "status": g.status,
            "created_at": g.created_at.isoformat(timespec="seconds"),
            "decided_at": g.decided_at.isoformat(timespec="seconds") if g.decided_at else None}


@router.post("/guest-request")
def guest_request(body: GuestIn, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """From the chat, a number that is not a registered person: shown on the Requests page for HR. Asking
    again for the same thing while it is open adds the new message to it (no duplicates)."""
    phone = "".join(c for c in body.phone if c.isdigit())
    g = db.query(GuestRequest).filter_by(phone=phone, kind=body.kind, status="pending").first()
    if g is not None:
        if body.note and body.note not in (g.note or ""):
            g.note = ((g.note + " | ") if g.note else "") + body.note
            g.note = g.note[-300:]
        g.name = body.name or g.name
        db.commit()
        return {**guest_json(g), "already": True}
    g = GuestRequest(phone=phone, name=body.name, kind=body.kind, note=body.note,
                     status="noted" if body.kind == "app_checkin" else "pending")
    db.add(g)
    db.commit()
    return {**guest_json(g), "already": False}


def guest_reply(g: GuestRequest, approve: bool) -> str:
    """What the bot tells them on WhatsApp about HR's decision (the same words employees get)."""
    first = (g.name or "").split()[0] if (g.name or "").strip() else "there"
    if g.kind == "leave":
        when = (g.note or "").split(" (")[0]
        return (f"✅ {first}, your leave for {when} was *approved*." if approve else
                f"❌ {first}, your leave request for {when} was *not approved*. Please contact HR if you have questions.")
    if g.kind == "login":
        return (f"✅ {first}, the HR Manager approved your login recovery. HR will contact you with your login details."
                if approve else f"❌ {first}, your login recovery request was not approved. Please speak to the HR Manager.")
    if g.kind == "reminder":
        return (f"✅ {first}, HR has set up your reminders." if approve else
                f"ℹ️ {first}, HR has looked at your reminder request. Please speak to HR for details.")
    return (f"✅ {first}, HR has looked into your attendance problem and resolved it." if approve else
            f"ℹ️ {first}, HR has looked into your attendance problem. Please speak to HR for details.")


@router.put("/requests/guest/{gid}")
def guest_decide(gid: int, body: DecisionIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR approves / rejects (resolves / closes): the bot tells them on WhatsApp, like an employee."""
    g = db.get(GuestRequest, gid)
    if g is None:
        raise HTTPException(404, "Not found")
    if g.kind == "app_checkin":
        raise HTTPException(400, "Nothing to decide: this is only a note")
    g.status, g.decided_at = ("approved" if body.approve else "rejected"), datetime.now()
    g.reply, g.reply_sent_at = guest_reply(g, body.approve), None
    db.commit()
    return guest_json(g)


@router.get("/requests")
def list_requests(db: Session = Depends(get_db), _=Depends(current_hr)):
    """For HR: leave and login requests from WhatsApp (open ones, and the last 30 days)."""
    since = date.today() - timedelta(days=30)
    names = dict(db.query(Person.id, Person.name))
    leaves = (db.query(Leave).filter(Leave.source == "whatsapp", (Leave.status == "pending") | (Leave.end >= since))
              .order_by(Leave.start.desc()).limit(300))
    helps = (db.query(HelpRequest).filter((HelpRequest.status == "pending") |
                                          (HelpRequest.created_at >= datetime.combine(since, time())))
             .order_by(HelpRequest.created_at.desc()).limit(300))
    guests = (db.query(GuestRequest).filter((GuestRequest.status == "pending") |
                                            (GuestRequest.created_at >= datetime.combine(since, time())))
              .order_by(GuestRequest.created_at.desc()).limit(300))
    return {"leave": [leave_json(lv, names.get(lv.person_id)) for lv in leaves],
            "help": [help_json(h, names.get(h.person_id)) for h in helps],
            "guest": [guest_json(g) for g in guests]}


def _first(db: Session, pid: int) -> str:
    p = db.get(Person, pid)
    return p.name.split()[0] if p and p.name else "there"


@router.put("/requests/leave/{lid}")
def decide_leave(lid: int, body: DecisionIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    lv = db.get(Leave, lid)
    if lv is None:
        raise HTTPException(404, "Not found")
    lv.status = "approved" if body.approve else "rejected"
    db.commit()
    when = lv.start.strftime("%d %b") + ("" if lv.end == lv.start else f" – {lv.end.strftime('%d %b')}")
    first = _first(db, lv.person_id)
    _queue(db, f"leave:{lv.id}:{lv.status}", lv.person_id,
           f"✅ {first}, your leave for {when} was *approved*." if body.approve else
           f"❌ {first}, your leave request for {when} was *not approved*, so the day counts as absent "
           "unless you check in. Please contact HR if you have questions.")
    return leave_json(lv, None)


@router.delete("/requests/{kind}/{rid}")
def delete_request(kind: str, rid: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR deletes a request from the list. A deleted approved leave no longer counts as leave in Attendance.
    The employee is not told."""
    model = {"leave": Leave, "help": HelpRequest, "guest": GuestRequest}.get(kind)
    row = db.get(model, rid) if model else None
    if row is None:
        raise HTTPException(404, "Not found")
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.put("/requests/help/{hid}")
def decide_help(hid: int, body: DecisionIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    h = db.get(HelpRequest, hid)
    if h is None:
        raise HTTPException(404, "Not found")
    if h.kind == "app_checkin":
        raise HTTPException(400, "Nothing to decide: this is only a note")
    h.status, h.decided_at = ("approved" if body.approve else "rejected"), datetime.now()
    db.commit()
    first = _first(db, h.person_id)
    if h.kind == "problem":
        text = (f"✅ {first}, HR has looked into your attendance problem and resolved it." if body.approve else
                f"ℹ️ {first}, HR has looked into your attendance problem. Please speak to HR for details.")
    else:
        text = (f"✅ {first}, the HR Manager approved your login recovery. HR will contact you with your login details."
                if body.approve else
                f"❌ {first}, your login recovery request was not approved. Please speak to the HR Manager.")
    _queue(db, f"help:{h.id}:{h.status}", h.person_id, text)
    return help_json(h, None)
