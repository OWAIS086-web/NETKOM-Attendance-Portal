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
