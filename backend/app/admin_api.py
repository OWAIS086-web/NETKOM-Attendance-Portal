"""HR settings: sites (with geofence), shifts, holidays, leave, and per-person site/shift."""
from datetime import date, time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import rules
from .db import LEAVE_KINDS, Holiday, Leave, Person, Shift, Site, get_db

PpeItem = Literal["helmet", "safety_jacket", "blue_shirt", "safety_shoes", "safety_gloves", "safety_glasses"]
from .security import current_hr

router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(current_hr)])


def _commit(db: Session, what: str):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, f"{what} already exists")


def _get(db: Session, model, oid: int):
    obj = db.get(model, oid)
    if obj is None:
        raise HTTPException(404, "Not found")
    return obj


# ------------------------------------------------------------------ sites
class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    lat: float | None = Field(None, ge=-90, le=90)
    lon: float | None = Field(None, ge=-180, le=180)
    radius_m: int = Field(200, ge=20, le=20000)
    shift_id: int | None = None
    proof: Literal["video", "photo"] | None = None          # None = company default
    ppe_required: list[PpeItem] | None = None                # None = company default, [] = no PPE

    @model_validator(mode="after")
    def both_or_none(self):
        if (self.lon is None) != (self.lat is None):
            raise ValueError("Give both latitude and longitude, or neither")
        return self


def site_json(s: Site):
    return {"id": s.id, "name": s.name, "lat": s.lat, "lon": s.lon, "radius_m": s.radius_m, "shift_id": s.shift_id,
            "proof": s.proof,
            "ppe_required": None if s.ppe_required is None else [k for k in s.ppe_required if k in rules.PPE_ITEMS]}


@router.get("/sites")
def list_sites(db: Session = Depends(get_db)):
    return [site_json(s) for s in db.query(Site).order_by(Site.name)]


@router.post("/sites")
def create_site(body: SiteIn, db: Session = Depends(get_db)):
    if body.shift_id is not None:
        _get(db, Shift, body.shift_id)
    s = Site(**body.model_dump(), )
    s.name = s.name.strip()
    db.add(s)
    _commit(db, "A site with this name")
    return site_json(s)


@router.put("/sites/{sid}")
def update_site(sid: int, body: SiteIn, db: Session = Depends(get_db)):
    s = _get(db, Site, sid)
    if body.shift_id is not None:
        _get(db, Shift, body.shift_id)
    for k, v in body.model_dump().items():
        setattr(s, k, v.strip() if isinstance(v, str) else v)
    _commit(db, "A site with this name")
    return site_json(s)


@router.delete("/sites/{sid}")
def delete_site(sid: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Site, sid))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ shifts
class ShiftIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    start: time
    end: time
    grace_min: int = Field(10, ge=0, le=240)
    overtime_after_min: int = Field(30, ge=0, le=600)
    workdays: str = Field("012345", pattern=r"^[0-6]{0,7}$")
    is_default: bool = False

    @field_validator("end")
    @classmethod
    def not_equal(cls, end, info):
        if info.data.get("start") == end:
            raise ValueError("Start and end must differ")
        return end


def shift_json(s: Shift):
    return {"id": s.id, "name": s.name, "start": s.start.strftime("%H:%M"), "end": s.end.strftime("%H:%M"),
            "grace_min": s.grace_min, "overtime_after_min": s.overtime_after_min,
            "workdays": s.workdays, "is_default": s.is_default}


def _save_shift(db: Session, s: Shift, body: ShiftIn):
    data = body.model_dump()
    data["workdays"] = "".join(sorted(set(data["workdays"])))
    data["name"] = data["name"].strip()
    for k, v in data.items():
        setattr(s, k, v)
    if s.is_default:   # only one default shift
        others = db.query(Shift).filter(Shift.is_default.is_(True))
        if s.id is not None:
            others = others.filter(Shift.id != s.id)
        others.update({"is_default": False}, synchronize_session=False)
    db.add(s)
    _commit(db, "A shift with this name")
    return shift_json(s)


@router.get("/shifts")
def list_shifts(db: Session = Depends(get_db)):
    return [shift_json(s) for s in db.query(Shift).order_by(Shift.name)]


@router.post("/shifts")
def create_shift(body: ShiftIn, db: Session = Depends(get_db)):
    return _save_shift(db, Shift(), body)


@router.put("/shifts/{sid}")
def update_shift(sid: int, body: ShiftIn, db: Session = Depends(get_db)):
    return _save_shift(db, _get(db, Shift, sid), body)


@router.delete("/shifts/{sid}")
def delete_shift(sid: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Shift, sid))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ holidays
class HolidayIn(BaseModel):
    day: date
    name: str = Field(min_length=1, max_length=100)


@router.get("/holidays")
def list_holidays(year: int | None = None, db: Session = Depends(get_db)):
    q = db.query(Holiday).order_by(Holiday.day)
    if year:
        q = q.filter(Holiday.day >= date(year, 1, 1), Holiday.day <= date(year, 12, 31))
    return [{"id": h.id, "day": h.day.isoformat(), "name": h.name} for h in q]


@router.post("/holidays")
def create_holiday(body: HolidayIn, db: Session = Depends(get_db)):
    h = Holiday(day=body.day, name=body.name.strip())
    db.add(h)
    _commit(db, "A holiday on this date")
    return {"id": h.id, "day": h.day.isoformat(), "name": h.name}


@router.delete("/holidays/{hid}")
def delete_holiday(hid: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Holiday, hid))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ leave
class LeaveIn(BaseModel):
    person_id: int
    start: date
    end: date
    kind: str = "annual"
    note: str | None = Field(None, max_length=200)

    @field_validator("kind")
    @classmethod
    def known_kind(cls, kind):
        if kind not in LEAVE_KINDS:
            raise ValueError(f"kind must be one of {', '.join(LEAVE_KINDS)}")
        return kind


def leave_json(lv: Leave, names: dict):
    return {"id": lv.id, "person_id": lv.person_id, "name": names.get(lv.person_id), "start": lv.start.isoformat(),
            "end": lv.end.isoformat(), "kind": lv.kind, "note": lv.note, "days": (lv.end - lv.start).days + 1,
            "status": lv.status or "approved", "source": lv.source}


def add_leave(db: Session, person: Person, start: date, end: date, kind: str, note: str | None,
              status: str = "approved", source: str | None = None) -> Leave:
    """Validate and store leave (HR: approved; WhatsApp: a pending request)."""
    if end < start:
        raise HTTPException(400, "Leave ends before it starts")
    if (end - start).days > 366:
        raise HTTPException(400, "Leave longer than a year")
    overlap = db.query(Leave).filter(Leave.person_id == person.id, Leave.start <= end, Leave.end >= start,
                                     Leave.status != "rejected").first()
    if overlap:
        raise HTTPException(409, f"{person.name} already has leave from {overlap.start} to {overlap.end}")
    lv = Leave(person_id=person.id, start=start, end=end, kind=kind, note=note, status=status, source=source)
    db.add(lv)
    db.commit()
    return lv


@router.get("/leaves")
def list_leaves(start: date | None = None, end: date | None = None, person_id: int | None = None,
                db: Session = Depends(get_db)):
    q = db.query(Leave).order_by(Leave.start.desc())
    if start:
        q = q.filter(Leave.end >= start)
    if end:
        q = q.filter(Leave.start <= end)
    if person_id:
        q = q.filter(Leave.person_id == person_id)
    names = {p.id: p.name for p in db.query(Person.id, Person.name)}
    return [leave_json(lv, names) for lv in q.limit(1000)]


@router.post("/leaves")
def create_leave(body: LeaveIn, db: Session = Depends(get_db)):
    person = _get(db, Person, body.person_id)
    lv = add_leave(db, person, body.start, body.end, body.kind, body.note)
    return leave_json(lv, {person.id: person.name})


class DecisionIn(BaseModel):
    approve: bool


@router.put("/leaves/{lid}/decision")
def decide_leave(lid: int, body: DecisionIn, db: Session = Depends(get_db)):
    """Approve or reject a leave request; the employee is told on WhatsApp if they asked there."""
    from . import botapi
    lv = _get(db, Leave, lid)
    lv.status = "approved" if body.approve else "rejected"
    db.commit()
    if lv.source == "whatsapp":
        botapi.leave_decided(db, lv)
    person = db.get(Person, lv.person_id)
    return leave_json(lv, {lv.person_id: person.name if person else None})


@router.delete("/leaves/{lid}")
def delete_leave(lid: int, db: Session = Depends(get_db)):
    db.delete(_get(db, Leave, lid))
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------------ assign people
class AssignIn(BaseModel):
    person_ids: list[int] = Field(min_length=1, max_length=5000)
    site_id: int | None = None
    shift_id: int | None = None
    set_site: bool = False    # which of the two fields to change
    set_shift: bool = False


@router.post("/people/assign")
def assign_people(body: AssignIn, db: Session = Depends(get_db)):
    """Set the site and/or shift of one or many people (None clears it)."""
    if body.set_site and body.site_id is not None:
        _get(db, Site, body.site_id)
    if body.set_shift and body.shift_id is not None:
        _get(db, Shift, body.shift_id)
    values = {**({"site_id": body.site_id} if body.set_site else {}),
              **({"shift_id": body.shift_id} if body.set_shift else {})}
    if not values:
        raise HTTPException(400, "Nothing to change")
    n = db.query(Person).filter(Person.id.in_(body.person_ids)).update(values, synchronize_session=False)
    db.commit()
    return {"updated": n}


# ---------------------------------------------------------------- company-wide attendance rules
class RulesIn(BaseModel):
    proof: Literal["video", "photo"] = "video"
    ppe_required: list[PpeItem] = list(rules.STANDARD_PPE)
    group_photos: bool = True


@router.get("/settings/attendance")
def get_rules(db: Session = Depends(get_db)):
    return {**rules.defaults(db), "ppe_items": list(rules.PPE_ITEMS)}


@router.put("/settings/attendance")
def put_rules(body: RulesIn, db: Session = Depends(get_db)):
    values = body.model_dump()
    values["ppe_required"] = [k for k in rules.PPE_ITEMS if k in values["ppe_required"]]
    return {**rules.save_defaults(db, values), "ppe_items": list(rules.PPE_ITEMS)}
