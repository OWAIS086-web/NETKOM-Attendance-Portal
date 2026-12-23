"""Check-in / check-out.

* The first scan of a day is the check-in. A later scan, at least MIN_CHECKOUT_GAP_MIN after
  the check-in, is the check-out; every later scan moves the check-out (last one wins).
* Hours worked = check-out minus check-in. (Shifts, late/overtime, holidays and leave were
  removed.)
"""
import os
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import Attendance

MIN_CHECKOUT_GAP_MIN = int(os.getenv("MIN_CHECKOUT_GAP_MIN", "60"))
WANT_CHECKOUT_GAP_MIN = 2      # ConnectsPlus says checked in: a check-out, unless it is a repeat within 2 minutes


def worked_min(check_in: datetime, check_out: datetime | None) -> int | None:
    return int((check_out - check_in).total_seconds() // 60) if check_out else None


# ------------------------------------------------------------------ scans
def record_scan(db: Session, person_id: int, source: str, *, when: datetime | None = None, score=None,
                ppe=None, location: dict | None = None,
                liveness: str | None = None, allow_checkout: bool = True,
                want: str | None = None) -> tuple[Attendance, str]:
    """Check-in or check-out. Returns (record, action) with action one of
    check_in | check_out | already (a repeat scan too soon after check-in, or any repeat scan
    when allow_checkout is False, e.g. photos from a WhatsApp group).
    want (from the WhatsApp bot, which asked ConnectsPlus first): "check_out" = they are checked in there, so this
    is a check-out whatever the gap (a record is made if they checked in on the app only); "check_in" = they are
    not checked in there, so never a check-out."""
    now = when or datetime.now()
    day = now.date()
    rec = db.query(Attendance).filter_by(person_id=person_id, day=day).first()
    if want == "check_out" and allow_checkout:
        if rec is not None and now - rec.check_in < timedelta(minutes=WANT_CHECKOUT_GAP_MIN):
            return rec, "already"         # the same selfie sent twice in a row
        if rec is None:                   # checked in on the app only: the day starts and ends here
            rec = Attendance(person_id=person_id, day=day, check_in=now, source=source, score=score, ppe=ppe,
                             location={"in": location} if location else None, liveness=liveness)
            db.add(rec)
        rec.check_out = now
        rec.check_out_source = source
        if location:
            rec.location = {**(rec.location or {}), "out": location}
        db.commit()
        return rec, "check_out"
    if want == "check_in" and rec is not None:
        return rec, "already"
    if rec is None:
        rec = Attendance(person_id=person_id, day=day, check_in=now, source=source, score=score, ppe=ppe,
                         location={"in": location} if location else None, liveness=liveness)
        db.add(rec)
        try:
            db.commit()
            return rec, "check_in"
        except IntegrityError:  # a concurrent request checked in first
            db.rollback()
            rec = db.query(Attendance).filter_by(person_id=person_id, day=day).one()
    if not allow_checkout or now - rec.check_in < timedelta(minutes=MIN_CHECKOUT_GAP_MIN):
        return rec, "already"
    rec.check_out = now
    rec.check_out_source = source
    if location:
        rec.location = {**(rec.location or {}), "out": location}
    db.commit()
    return rec, "check_out"
