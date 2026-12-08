import csv
import io
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import CORS_ORIGINS, HR_PASSWORD, HR_USERNAME
import cv2
from fastapi.responses import Response

from .db import (WORK_LOCATIONS, Attendance, Base, Embedding, Person, PersonPhoto, SessionLocal, User,
                 engine, get_db, migrate)
from .pipeline import analyze, faces, read_image
from . import whatsapp_ctl
from .security import create_token, current_hr, hash_password, hr_or_device, verify_password


@asynccontextmanager
async def lifespan(_):
    Base.metadata.create_all(engine)
    migrate()
    with SessionLocal() as db:
        if not db.query(User).filter(User.username == HR_USERNAME).first():
            db.add(User(username=HR_USERNAME, password_hash=hash_password(HR_PASSWORD)))
            try:
                db.commit()
            except IntegrityError:  # another worker created it first
                db.rollback()
    whatsapp_ctl.autostart()
    yield
    whatsapp_ctl.stop_bot()


app = FastAPI(title="NETKOM Attendance Portal API", lifespan=lifespan)
app.include_router(whatsapp_ctl.router)
from . import bulk_register  # noqa: E402  (registered before /api/register for clarity)
app.include_router(bulk_register.router)
app.add_middleware(CORSMiddleware, allow_origins=CORS_ORIGINS, allow_methods=["*"],
                   allow_headers=["*"])


@app.get("/api/health")
def health():
    return {"ok": True}


# ---------------------------------------------------------------- auth
class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == body.username).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "Wrong username or password")
    return {"token": create_token(user.username), "username": user.username}


@app.get("/api/auth/me")
def me(user: User = Depends(current_hr)):
    return {"username": user.username}


# ---------------------------------------------------------------- people
@app.get("/api/people")
def list_people(db: Session = Depends(get_db), _=Depends(current_hr)):
    rows = (db.query(Person.id, Person.name, Person.employee_code, func.count(Embedding.id), Person.created_at,
                     Person.work_location)
            .outerjoin(Embedding, Embedding.person_id == Person.id)
            .group_by(Person.id).order_by(Person.name).all())
    with_photo = {p for (p,) in db.query(PersonPhoto.person_id)}
    return [{"id": i, "name": n, "employee_code": c, "samples": s, "has_photo": i in with_photo,
             "created_at": t.isoformat(timespec="seconds") if t else None, "work_location": loc}
            for i, n, c, s, t, loc in rows]


def _location(value: str | None) -> str:
    v = (value or "outside").strip().lower()
    if v not in WORK_LOCATIONS:
        raise HTTPException(400, "work_location must be 'inside' (office) or 'outside' (site)")
    return v


class PersonPatch(BaseModel):
    work_location: str


class LocationBulk(BaseModel):
    person_ids: list[int]
    work_location: str


@app.put("/api/people/work_location")
def set_locations(body: LocationBulk, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Set office/site for many people at once (e.g. everyone currently shown in the list)."""
    loc = _location(body.work_location)
    n = db.query(Person).filter(Person.id.in_(body.person_ids)).update(
        {Person.work_location: loc}, synchronize_session=False) if body.person_ids else 0
    db.commit()
    return {"updated": n, "work_location": loc}


@app.patch("/api/people/{pid}")
def update_person(pid: int, body: PersonPatch, db: Session = Depends(get_db), _=Depends(current_hr)):
    person = db.get(Person, pid)
    if not person:
        raise HTTPException(404, "Not found")
    person.work_location = _location(body.work_location)
    db.commit()
    return {"id": pid, "work_location": person.work_location}


@app.delete("/api/people/{pid}")
def delete_person(pid: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    person = db.get(Person, pid)
    if not person:
        raise HTTPException(404, "Not found")
    db.delete(person)
    db.commit()
    return {"ok": True}


@app.post("/api/register")
async def register(name: str = Form(...), employee_code: str = Form(""), person_id: int | None = Form(None),
                   work_location: str | None = Form(None),
                   file: UploadFile = File(...), db: Session = Depends(get_db), _=Depends(current_hr)):
    name = name.strip()
    location = _location(work_location) if work_location else None
    if not name or len(name) > 100:
        raise HTTPException(400, "Name is required (max 100 chars)")
    img = await read_image(file)
    found = await run_in_threadpool(faces.detect, img)
    if not found:
        raise HTTPException(422, "No face found in the image")
    if len(found) > 1:
        raise HTTPException(422, "Multiple faces found; upload a photo with one person")
    vec = await run_in_threadpool(faces.embed, img, found[0])

    person = db.get(Person, person_id) if person_id else (
        db.query(Person).filter(func.lower(Person.name) == name.lower()).first())
    if person is None:
        person = Person(name=name, employee_code=employee_code.strip() or None,
                        work_location=location or "outside")
        db.add(person)
        db.flush()
    elif location:
        person.work_location = location
    db.add(Embedding(person_id=person.id, vec=vec.tobytes()))
    thumb = face_thumbnail(img, found[0])
    if thumb is not None:
        if person.photo:
            person.photo.jpeg = thumb
        else:
            db.add(PersonPhoto(person_id=person.id, jpeg=thumb))
    db.commit()
    samples = db.query(func.count(Embedding.id)).filter(Embedding.person_id == person.id).scalar()
    return {"id": person.id, "name": person.name, "samples": samples,
            "face": [float(v) for v in found[0][:4]], "landmarks": [float(v) for v in found[0][4:14]]}


def face_thumbnail(img, face, size=192):
    x, y, w, h = [int(v) for v in face[:4]]
    m = int(max(w, h) * 0.35)
    H, W = img.shape[:2]
    crop = img[max(0, y - m): min(H, y + h + m), max(0, x - m): min(W, x + w + m)]
    if crop.size == 0:
        return None
    side = max(crop.shape[:2])
    crop = cv2.resize(crop, (int(crop.shape[1] * size / side), int(crop.shape[0] * size / side)))
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else None


@app.get("/api/people/{pid}/photo")
def person_photo(pid: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    photo = db.get(PersonPhoto, pid)
    if not photo:
        raise HTTPException(404, "No photo")
    return Response(photo.jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


# ---------------------------------------------------------------- dashboard
@app.get("/api/dashboard")
def dashboard(db: Session = Depends(get_db), _=Depends(current_hr)):
    today = date.today()
    total = db.query(func.count(Person.id)).scalar()
    todays = (db.query(Attendance, Person.name, Person.work_location).join(Person, Person.id == Attendance.person_id)
              .filter(Attendance.day == today).order_by(Attendance.check_in.desc()).all())
    # PPE compliance only counts site workers; office workers do not need PPE.
    site = [a for a, _, loc in todays if loc != "inside"]
    compliant = sum(1 for a in site if a.ppe and all(a.ppe.values()))
    start = today - timedelta(days=6)
    counts = dict(db.query(Attendance.day, func.count(Attendance.id))
                  .filter(Attendance.day >= start).group_by(Attendance.day).all())
    return {
        "today": today.isoformat(), "total_people": total, "present_today": len(todays),
        "absent_today": max(0, total - len(todays)), "ppe_compliant_today": compliant,
        "site_present_today": len(site), "office_present_today": len(todays) - len(site),
        "last_7_days": [{"day": (start + timedelta(days=i)).isoformat(),
                         "count": counts.get(start + timedelta(days=i), 0)} for i in range(7)],
        "recent": [{"person_id": a.person_id, "name": n, "check_in": a.check_in.isoformat(timespec="seconds"),
                    "source": a.source, "ppe": a.ppe, "work_location": loc} for a, n, loc in todays[:8]],
    }


# ---------------------------------------------------------------- attendance helpers
def mark_present(db: Session, person_id: int, source: str, score=None, ppe=None, day: date | None = None,
                 when: datetime | None = None):
    """Idempotent: one record per person per day. Returns (record, created)."""
    now = when or datetime.now()
    day = day or now.date()
    rec = db.query(Attendance).filter_by(person_id=person_id, day=day).first()
    if rec:
        return rec, False
    rec = Attendance(person_id=person_id, day=day, check_in=now, source=source, score=score, ppe=ppe)
    db.add(rec)
    try:
        db.commit()
    except IntegrityError:  # concurrent request won the race
        db.rollback()
        return db.query(Attendance).filter_by(person_id=person_id, day=day).one(), False
    return rec, True


def attach_attendance(result: dict, db: Session, source: str):
    marked = []
    for p in result["people"]:
        if p["person_id"] is None:
            continue
        rec, created = mark_present(db, p["person_id"], source, ppe=p["ppe"],
                                    score=result["faces"][p["face"]]["score"] if p["face"] is not None else None)
        info = {"person_id": p["person_id"], "name": p["name"], "newly_marked": created,
                "check_in": rec.check_in.isoformat(timespec="seconds")}
        p["attendance"] = info
        marked.append(info)
    result["attendance"] = marked
    return result


# ---------------------------------------------------------------- detection
@app.post("/api/analyze")
async def analyze_image(mark_attendance: bool = Form(False), file: UploadFile = File(...),
                        db: Session = Depends(get_db), _=Depends(current_hr)):
    """Identify everyone in the image and check PPE. With mark_attendance=true,
    every recognised person is marked present for today."""
    img = await read_image(file)
    result = await run_in_threadpool(analyze, img, db)
    if mark_attendance:
        attach_attendance(result, db, "image")
    return result


@app.post("/api/attendance/mark")
async def attendance_mark(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db),
                          caller: str = Depends(hr_or_device), x_source: str | None = Header(default=None)):
    """Send an image; every recognised person in it is marked present today.
    Auth: HR bearer token, or X-API-Key header for devices.
    Devices may send X-Source (e.g. a device name or WhatsApp number) to be shown as the
    record's source; otherwise the caller's IP address is stored."""
    img = await read_image(file)
    result = await run_in_threadpool(analyze, img, db)
    if caller != "device":
        source = "image"
    else:
        source = "".join(c for c in (x_source or "") if c.isprintable()).strip()[:20] \
            or (request.client.host if request.client else "") or "device"
    return attach_attendance(result, db, source)


@app.post("/api/attendance/verify")
async def attendance_verify(file: UploadFile = File(...), db: Session = Depends(get_db),
                            caller: str = Depends(hr_or_device)):
    """Same recognition as /api/attendance/mark but records nothing. Lets integrations
    (e.g. the WhatsApp bot) check who is in the image before calling mark."""
    img = await read_image(file)
    return await run_in_threadpool(analyze, img, db)


class ManualIn(BaseModel):
    person_id: int
    day: date | None = None


@app.post("/api/attendance/manual")
def attendance_manual(body: ManualIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    if not db.get(Person, body.person_id):
        raise HTTPException(404, "Person not found")
    day = body.day or date.today()
    rec, created = mark_present(db, body.person_id, "manual", day=day,
                                when=datetime.combine(day, datetime.now().time()))
    return {"person_id": body.person_id, "day": day.isoformat(), "newly_marked": created}


@app.delete("/api/attendance/{person_id}/{day}")
def attendance_delete(person_id: int, day: date, db: Session = Depends(get_db), _=Depends(current_hr)):
    db.query(Attendance).filter_by(person_id=person_id, day=day).delete()
    db.commit()
    return {"ok": True}


# ---------------------------------------------------------------- reports
def _parse_ids(person_ids: str | None):
    if not person_ids:
        return None
    try:
        return [int(x) for x in person_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "person_ids must be comma separated numbers")


def _report(db: Session, start: date, end: date, ids):
    if end < start:
        raise HTTPException(400, "end is before start")
    if (end - start).days > 731:
        raise HTTPException(400, "Range too long (max 2 years)")
    q = db.query(Person).order_by(Person.name)
    if ids is not None:
        q = q.filter(Person.id.in_(ids))
    people = q.all()
    recs = db.query(Attendance).filter(Attendance.day >= start, Attendance.day <= end)
    if ids is not None:
        recs = recs.filter(Attendance.person_id.in_(ids))
    by_person = {}
    for r in recs.order_by(Attendance.day):
        by_person.setdefault(r.person_id, []).append(r)
    days = max(0, (min(end, date.today()) - start).days + 1)
    out = []
    for p in people:
        rs = by_person.get(p.id, [])
        out.append({"id": p.id, "name": p.name, "employee_code": p.employee_code,
                    "present": len(rs), "days": days,
                    "percent": round(100 * len(rs) / days, 1) if days else 0.0,
                    "records": [{"day": r.day.isoformat(), "check_in": r.check_in.isoformat(timespec="seconds"),
                                 "source": r.source, "ppe": r.ppe} for r in rs],
                    "work_location": p.work_location})
    return {"start": start.isoformat(), "end": end.isoformat(), "days": days, "people": out}


@app.get("/api/attendance/report")
def attendance_report(start: date, end: date, person_ids: str | None = Query(None),
                      db: Session = Depends(get_db), _=Depends(current_hr)):
    """Attendance for one or many people over any date range (week/month/year = pick the range)."""
    return _report(db, start, end, _parse_ids(person_ids))


@app.get("/api/attendance/export.csv")
def attendance_csv(start: date, end: date, person_ids: str | None = Query(None),
                   db: Session = Depends(get_db), _=Depends(current_hr)):
    rep = _report(db, start, end, _parse_ids(person_ids))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["person_id", "name", "employee_code", "day", "check_in", "source",
                "helmet", "safety_shoes", "safety_jacket", "blue_shirt", "work_location"])
    for p in rep["people"]:
        for r in p["records"]:
            ppe = r["ppe"] or {}
            w.writerow([p["id"], p["name"], p["employee_code"] or "", r["day"], r["check_in"], r["source"],
                        *[ppe.get(k, "") for k in ("helmet", "safety_shoes", "safety_jacket", "blue_shirt")],
                        "office" if p["work_location"] == "inside" else "site"])
    buf.seek(0)
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="attendance_{start}_{end}.csv"'})

