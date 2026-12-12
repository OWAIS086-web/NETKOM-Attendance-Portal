"""Check-in / check-out and working-time rules (late, early leave, overtime, day status).

Pure functions on plain values where possible, so the rules are easy to test and explain:

* The first scan of a work day is the check-in. A later scan, at least MIN_CHECKOUT_GAP_MIN
  after the check-in, is the check-out; every later scan moves the check-out (last one wins).
* A night shift (end <= start, e.g. 20:00-06:00) belongs to the day it started: a scan in the
  morning after it is that shift's check-out, not a new day's check-in.
* Late = check-in after shift start + grace minutes (counted from the shift start).
* Overtime = time worked beyond the shift length, if at least overtime_after_min. On a day
  off or a holiday, all time worked is overtime.
"""
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .db import Attendance, Holiday, Leave, Person, Shift, Site

MIN_CHECKOUT_GAP_MIN = int(os.getenv("MIN_CHECKOUT_GAP_MIN", "60"))


@dataclass
class ShiftRule:
    start: time
    end: time
    grace_min: int = 10
    overtime_after_min: int = 30
    workdays: str = "012345"
    name: str = ""

    @property
    def overnight(self) -> bool:
        return self.end <= self.start

    def bounds(self, day: date) -> tuple[datetime, datetime]:
        s = datetime.combine(day, self.start)
        e = datetime.combine(day, self.end)
        return s, e + timedelta(days=1) if self.overnight else e

    def length_min(self) -> int:
        s, e = self.bounds(date(2000, 1, 3))
        return int((e - s).total_seconds() // 60)

    def is_workday(self, day: date) -> bool:
        return str(day.weekday()) in self.workdays

    @classmethod
    def of(cls, shift: Shift | None) -> "ShiftRule | None":
        if shift is None:
            return None
        return cls(shift.start, shift.end, shift.grace_min, shift.overtime_after_min, shift.workdays, shift.name)


def work_day(now: datetime, rule: ShiftRule | None) -> date:
    """The day a scan belongs to. For a night shift, scans before the middle of the off-period
    belong to the shift that started the previous evening."""
    if rule is None or not rule.overnight:
        return now.date()
    end_min = rule.end.hour * 60 + rule.end.minute
    start_min = rule.start.hour * 60 + rule.start.minute
    middle = (end_min + start_min) / 2
    t = now.hour * 60 + now.minute
    return now.date() - timedelta(days=1) if t < middle else now.date()


def metrics(day: date, check_in: datetime, check_out: datetime | None, rule: ShiftRule | None,
            workday: bool) -> dict:
    """Minutes worked, late, early leave and overtime for one attendance record."""
    worked = int((check_out - check_in).total_seconds() // 60) if check_out else None
    out = {"worked_min": worked, "late_min": 0, "early_leave_min": 0, "overtime_min": 0}
    if rule is None:
        return out
    start, end = rule.bounds(day)
    if workday:
        late = int((check_in - start).total_seconds() // 60)
        out["late_min"] = late if late > rule.grace_min else 0
        if check_out and check_out < end:
            out["early_leave_min"] = int((end - check_out).total_seconds() // 60)
    if worked is not None:
        extra = worked if not workday else worked - rule.length_min()
        out["overtime_min"] = extra if extra >= rule.overtime_after_min else 0
    return out


# ------------------------------------------------------------------ lookups
class Calendar:
    """Shifts, sites, holidays and leave for a date range, loaded once for a report."""

    def __init__(self, db: Session, start: date, end: date):
        self.shifts = {s.id: s for s in db.query(Shift)}
        self.sites = {s.id: s for s in db.query(Site)}
        self.default = next((s for s in self.shifts.values() if s.is_default), None)
        self.holidays = {h.day: h.name for h in db.query(Holiday).filter(Holiday.day >= start, Holiday.day <= end)}
        self.leaves: dict[int, list[Leave]] = {}
        for lv in db.query(Leave).filter(Leave.start <= end, Leave.end >= start, Leave.status == "approved"):
            self.leaves.setdefault(lv.person_id, []).append(lv)

    def shift_of(self, person: Person) -> Shift | None:
        if person.shift_id in self.shifts:
            return self.shifts[person.shift_id]
        site = self.sites.get(person.site_id)
        if site and site.shift_id in self.shifts:
            return self.shifts[site.shift_id]
        return self.default

    def leave_on(self, person_id: int, day: date) -> Leave | None:
        return next((lv for lv in self.leaves.get(person_id, []) if lv.start <= day <= lv.end), None)

    def status(self, person_id: int, rule: ShiftRule | None, day: date, present: bool) -> str:
        """present | holiday | leave:<kind> | off | absent"""
        if present:
            return "present"
        if day in self.holidays:
            return "holiday"
        lv = self.leave_on(person_id, day)
        if lv:
            return f"leave:{lv.kind}"
        if rule is not None and not rule.is_workday(day):
            return "off"
        return "absent"


def rule_for(db: Session, person: Person) -> ShiftRule | None:
    today = date.today()
    return ShiftRule.of(Calendar(db, today, today).shift_of(person))


# ------------------------------------------------------------------ scans
def record_scan(db: Session, person_id: int, source: str, *, when: datetime | None = None, score=None,
                ppe=None, site_id: int | None = None, location: dict | None = None,
                liveness: str | None = None, allow_checkout: bool = True) -> tuple[Attendance, str]:
    """Check-in or check-out. Returns (record, action) with action one of
    check_in | check_out | already (a repeat scan too soon after check-in, or any repeat scan
    when allow_checkout is False, e.g. photos from a WhatsApp group)."""
    now = when or datetime.now()
    person = db.get(Person, person_id)
    day = work_day(now, rule_for(db, person) if person else None)
    rec = db.query(Attendance).filter_by(person_id=person_id, day=day).first()
    if rec is None:
        rec = Attendance(person_id=person_id, day=day, check_in=now, source=source, score=score, ppe=ppe,
                         site_id=site_id, location={"in": location} if location else None, liveness=liveness)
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
