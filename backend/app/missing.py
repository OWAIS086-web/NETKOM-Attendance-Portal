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
    return {"date": data.get("date") or today, "total": len(people), "present": present, "absent": absent,
            "pending_checkout": sum(1 for p in present if p["checked_out"] is False), "daily": daily}
