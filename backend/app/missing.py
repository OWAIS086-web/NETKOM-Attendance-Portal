"""Missing attendance (the "Missing" page), straight from ConnectsPlus.

GET /api/attendance/missing ->
  {"date", "not_checked_in": [{"resource_id", "name", "phone"}], "not_checked_out": [...]}

Only ConnectsPlus GET /ResourceAttendance/GetAttendanceReminders is used (see connects.py):
"notMarked" = not checked in today (not present), "pendingCheckout" = checked in but not checked out.
ConnectsPlus only knows today. 503 when it is switched off or cannot be reached.
Each row also says whether the number is saved on the bot phone or wrote to the bot ("bot_contact": the saved
name, "" when there is none, or None when neither): only they get WhatsApp reminders.
"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from . import chats, connects
from .db import ChatMessage, get_db
from .security import current_hr

router = APIRouter(prefix="/api/attendance", tags=["attendance"])


@router.get("/missing")
def get_missing(refresh: bool = False, db: Session = Depends(get_db), _=Depends(current_hr)):
    if not connects.enabled():
        raise HTTPException(503, "ConnectsPlus is switched off (CONNECTS_URL is empty)")
    if refresh:
        connects.forget()
    data = connects.fetch()
    if data is None:
        raise HTTPException(503, "ConnectsPlus could not be reached. Try again in a minute.")
    rows = data.get("rows") or {}
    wrote = {connects.phone_key(p): "" for (p,) in
             db.query(ChatMessage.phone).filter(ChatMessage.direction == "in").distinct() if p}
    wrote.update({connects.phone_key(p): v.get("name") or "" for p, v in chats.wa_contacts(db).items()})
    wrote.pop("", None)

    def tag(r: dict) -> dict:
        return {**r, "bot_contact": wrote.get(connects.phone_key(r.get("phone")))}
    by_name = lambda r: (r.get("name") or "").lower()  # noqa: E731
    return {"date": data.get("date"),
            "not_checked_in": [tag(r) for r in sorted(rows.get("not_marked", []), key=by_name)],
            "not_checked_out": [tag(r) for r in sorted(rows.get("pending_checkout", []), key=by_name)]}


DAILY_KEY = "saved_contacts_daily"   # {"YYYY-MM-DD": present count}: ConnectsPlus only knows today


def saved_contacts_today(db: Session) -> dict | None:
    """Today's attendance of the Saved contacts (everyone who chatted with the bot), from ConnectsPlus.

    In "notMarked" = absent. In "pendingCheckout" = present, not checked out yet. Not in either list = present
    (checked in, or in and out). None when ConnectsPlus is off or cannot be reached."""
    from datetime import date
    from .db import AppSetting
    data = connects.fetch() if connects.enabled() else None
    if data is None:
        return None
    people = [c for c in chats.list_contacts(db) if c.get("chatted")]
    present, absent = [], []
    for c in people:
        key = connects.phone_key(c["phone"])
        row = {"name": c["name"] or c["phone"], "phone": c["phone"]}
        if key and key in data["not_marked"]:
            absent.append(row)
        else:
            present.append({**row, "checked_out": False if key in data["pending_checkout"] else None})
    today = date.today().isoformat()
    setting = db.get(AppSetting, DAILY_KEY)
    daily = dict(setting.value) if setting and setting.value else {}
    if daily.get(today) != len(present):
        daily[today] = len(present)
        daily = dict(sorted(daily.items())[-60:])
        if setting is None:
            db.add(AppSetting(key=DAILY_KEY, value=daily))
        else:
            setting.value = daily
        db.commit()
    _log_day(db, today, present, absent)
    return {"date": data.get("date") or today, "total": len(people), "present": present, "absent": absent,
            "pending_checkout": sum(1 for p in present if p["checked_out"] is False), "daily": daily}


# ------------------------------------------------------------ day-by-day record of the saved contacts
DAY_PREFIX = "saved_contacts_day:"   # AppSetting "saved_contacts_day:YYYY-MM-DD" -> {phone: {"name", "status"}}
_RANK = {"absent": 0, "not_out": 1, "present": 2}


def _log_day(db: Session, day: str, present: list[dict], absent: list[dict]) -> None:
    """Remember each saved contact's status for the day. Once seen present, a person stays present that day."""
    from .db import AppSetting
    row = db.get(AppSetting, DAY_PREFIX + day)
    old = dict(row.value) if row and row.value else {}
    new = dict(old)
    for r in absent:
        new.setdefault(r["phone"], {"name": r["name"], "status": "absent"})
    for r in present:
        st = "not_out" if r["checked_out"] is False else "present"
        prev = old.get(r["phone"], {}).get("status")
        if prev == "present" and st == "not_out":
            st = "present"
        if prev != "present" or st == "present":
            new[r["phone"]] = {"name": r["name"], "status": st}
    if new == old:
        return
    if row is None:
        db.add(AppSetting(key=DAY_PREFIX + day, value=new))
    else:
        row.value = new
    db.commit()


@router.get("/saved-contacts")
def saved_contacts_report(start: str, end: str, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Attendance of the Saved contacts per day, as recorded from ConnectsPlus (recording started 23 Dec 2026).
    Day status: present | not_out (checked in, not checked out) | absent | missing (nothing recorded)."""
    from datetime import date, timedelta
    from .db import AppSetting
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise HTTPException(400, "start and end must be YYYY-MM-DD")
    if (e - s).days > 400 or e < s:
        raise HTTPException(400, "Choose a range of up to 400 days")
    today = date.today()
    if s <= today <= e and connects.enabled():
        saved_contacts_today(db)                       # today's state, fresh
    days = [(s + timedelta(days=i)).isoformat() for i in range((e - s).days + 1)]
    logs = {r.key[len(DAY_PREFIX):]: r.value or {} for r in
            db.query(AppSetting).filter(AppSetting.key.in_([DAY_PREFIX + d for d in days]))}
    people = {c["phone"]: c["name"] or c["phone"] for c in chats.list_contacts(db) if c.get("chatted")}
    for log in logs.values():
        for phone, v in log.items():
            people.setdefault(phone, v.get("name") or phone)
    out = []
    for phone, name in people.items():
        cal = {d: logs[d][phone]["status"] for d in days if d in logs and phone in logs[d]}
        present = sum(1 for v in cal.values() if v != "absent")
        out.append({"phone": phone, "name": name, "calendar": cal, "present": present,
                    "absent": sum(1 for v in cal.values() if v == "absent"), "recorded": len(cal),
                    "percent": round(100 * present / len(cal)) if cal else 0})
    out.sort(key=lambda r: r["name"].lower())
    return {"start": start, "end": end, "recorded_days": sorted(logs), "people": out}


_stop = None


def start_recorder(every_s: int = 600) -> None:
    """Record the saved contacts' ConnectsPlus status every 10 minutes, even when nobody opens the portal."""
    global _stop
    import threading
    from .db import SessionLocal
    if _stop is not None:
        return
    stop = _stop = threading.Event()

    def run():
        wait = 15                                   # first look soon after start-up
        while not stop.wait(wait):
            wait = every_s
            if not connects.enabled():
                continue
            try:
                with SessionLocal() as db:
                    saved_contacts_today(db)
            except Exception as exc:  # never let the recorder kill the app
                import logging
                logging.getLogger(__name__).warning("saved contacts recorder: %s", exc)
    threading.Thread(target=run, name="saved-contacts-recorder", daemon=True).start()


def stop_recorder() -> None:
    global _stop
    if _stop is not None:
        _stop.set()
        _stop = None
