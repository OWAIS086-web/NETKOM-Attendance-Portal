import csv
import hmac
import io
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import cv2

from . import (admin_api, alerts, botapi, chats, connects, liveness, migrations, missing, proofs, rules, training,
               whatsapp_ctl)
from .config import CORS_ORIGINS, DEFAULT_HR_PASSWORD, HR_PASSWORD, HR_USERNAME
from .db import (Attendance, Embedding, GroupPhoto, Person, PersonPhoto, SessionLocal, User,
                 engine, get_db)
from .pipeline import analyze, decode_image, faces, identify, read_image
from .reports import build_report, daily_rows, payroll_xlsx, ppe_report, ppe_xlsx
from .worktime import record_scan
from .security import (authenticate, create_token, current_hr, current_hr_any, hash_password, hr_or_device,
                       verify_password)

from hse import api as hse_api, jobs as hse_jobs, wa as hse_wa  # noqa: E402

log = logging.getLogger("netkom")


@asynccontextmanager
async def lifespan(_):
    migrations.run(engine)
    with SessionLocal() as db:
        if not db.query(User).filter(User.username == HR_USERNAME).first():
            db.add(User(username=HR_USERNAME, password_hash=hash_password(HR_PASSWORD)))
            try:
                db.commit()
            except IntegrityError:  # another worker created it first
                db.rollback()
        hr = db.query(User).filter(User.username == HR_USERNAME).first()
        if hr and verify_password(DEFAULT_HR_PASSWORD, hr.password_hash):
            log.warning("HR account '%s' still uses the default password; it must be changed at first login.",
                        HR_USERNAME)
    whatsapp_ctl.autostart()
    alerts.start_monitor()
    missing.start_recorder()
    hse_jobs.start()          # HSE AI (separate module, own database)
    hse_wa.autostart()
    yield
    hse_wa.shutdown()
    hse_jobs.stop()
    missing.stop_recorder()
    alerts.stop_monitor()
    whatsapp_ctl.shutdown()


app = FastAPI(title="NETKOM Attendance Portal API", lifespan=lifespan)
app.include_router(whatsapp_ctl.router)
app.include_router(admin_api.router)
app.include_router(alerts.router)
app.include_router(training.router)
app.include_router(botapi.router)
app.include_router(chats.router)
app.include_router(missing.router)
app.include_router(hse_api.router)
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
    user = authenticate(db, body.username, body.password)
    # The default password is published in the README: such a token can only set a new password.
    must_change = hmac.compare_digest(body.password.encode(), DEFAULT_HR_PASSWORD.encode())
    return {"token": create_token(user.username, must_change), "username": user.username,
            "must_change_password": must_change}


@app.get("/api/auth/me")
def me(user: User = Depends(current_hr_any)):
    return {"username": user.username}


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


@app.post("/api/auth/password")
def change_password(body: PasswordIn, db: Session = Depends(get_db), user: User = Depends(current_hr_any)):
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is wrong")
    new = body.new_password
    if len(new) < 10 or len(new) > 200:
        raise HTTPException(400, "New password must be 10 to 200 characters")
    if new == DEFAULT_HR_PASSWORD or new == body.current_password:
        raise HTTPException(400, "Choose a new password, different from the current and the default one")
    user.password_hash = hash_password(new)
    db.commit()
    return {"token": create_token(user.username), "username": user.username}


# ---------------------------------------------------------------- people
@app.get("/api/people")
def list_people(db: Session = Depends(get_db), _=Depends(current_hr)):
    rows = (db.query(Person.id, Person.name, Person.employee_code, func.count(Embedding.id), Person.created_at)
            .outerjoin(Embedding, Embedding.person_id == Person.id)
            .group_by(Person.id).order_by(Person.name).all())
    with_photo = {p for (p,) in db.query(PersonPhoto.person_id)}
    return [{"id": i, "name": n, "employee_code": c, "samples": s, "has_photo": i in with_photo,
             "created_at": t.isoformat(timespec="seconds") if t else None}
            for i, n, c, s, t in rows]


class PersonEdit(BaseModel):
    name: str
    employee_code: str | None = None


@app.put("/api/people/{pid}")
def edit_person(pid: int, body: PersonEdit, db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR corrects a person's name or employee code (photos and attendance stay)."""
    person = db.get(Person, pid)
    if not person:
        raise HTTPException(404, "Not found")
    name = body.name.strip()
    if not name or len(name) > 100:
        raise HTTPException(400, "Name is required (max 100 chars)")
    if db.query(Person.id).filter(func.lower(Person.name) == name.lower(), Person.id != pid).first():
        raise HTTPException(409, "Another person already has this name")
    person.name = name
    person.employee_code = (body.employee_code or "").strip()[:50] or None
    db.commit()
    return {"id": person.id, "name": person.name, "employee_code": person.employee_code}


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
                   file: UploadFile = File(...), db: Session = Depends(get_db), _=Depends(current_hr)):
    name = name.strip()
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
        person = Person(name=name, employee_code=employee_code.strip() or None)
        db.add(person)
        db.flush()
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



def _self_register_name(db: Session, phone: str, contact: dict) -> tuple[str, str | None]:
    """(name, ConnectsPlus resourceID): the ConnectsPlus name when the number is on today's lists, else the name
    saved on the bot phone (without the trailing "Netkom"), else the number."""
    data = connects.fetch() if connects.enabled() else None
    key = connects.phone_key(phone)
    for rows in ((data or {}).get("rows") or {}).values():
        for r in rows:
            if key and connects.phone_key(r.get("phone")) == key and r.get("name"):
                rid = r.get("resource_id")
                return r["name"][:100], (str(rid) if rid is not None else None)
    import re as _re
    name = _re.sub(r"\s*netkom\s*$", "", contact.get("name") or "", flags=_re.I).strip()
    return (name or "+" + phone)[:100], None


@app.post("/api/bot/self-register")
async def self_register(phone: str = Form(...), file: UploadFile | None = File(None), check: bool = Form(False),
                        db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """A WhatsApp number saved on the bot phone (Saved contacts) sends a selfie: make a person with that face and
    authorize the number, so the next photos mark attendance. 403 = number not saved on the bot phone,
    409 = already registered, 422 = no face / more than one face. check=true: only say whether it may register."""
    digits = "".join(ch for ch in phone if ch.isdigit())
    key = connects.phone_key(digits)
    contact = next((dict(v, phone=p) for p, v in chats.wa_contacts(db).items()
                    if key and connects.phone_key(p) == key and v.get("saved")), None)
    if contact is None:
        raise HTTPException(403, "This number is not saved on the bot phone")
    if any(connects.phone_key(p) == key for p in whatsapp_ctl._read_map().values()):
        raise HTTPException(409, "This number is already registered")
    if check or file is None:                 # only asking whether this number may register
        return {"allowed": True}
    img = await read_image(file)
    found = await run_in_threadpool(faces.detect, img)
    if not found:
        raise HTTPException(422, "No face found in the image")
    if len(found) > 1:
        raise HTTPException(422, "Multiple faces found; upload a photo with one person")
    vec = await run_in_threadpool(faces.embed, img, found[0])
    name, resource_id = _self_register_name(db, contact["phone"], contact)
    taken = set(whatsapp_ctl._read_map())
    person = next((p for p in db.query(Person).filter(func.lower(Person.name) == name.lower())
                   if p.id not in taken), None)
    if person is None:
        person = Person(name=name, employee_code=resource_id)   # employee code = ConnectsPlus resourceID
        db.add(person)
        db.flush()
    db.add(Embedding(person_id=person.id, vec=vec.tobytes()))
    thumb = face_thumbnail(img, found[0])
    if thumb is not None:
        if person.photo:
            person.photo.jpeg = thumb
        else:
            db.add(PersonPhoto(person_id=person.id, jpeg=thumb))
    db.commit()
    whatsapp_ctl.add_employee(contact["phone"], person.id, person.name)
    log.info("self-registered person %s from WhatsApp", person.id)
    return {"person_id": person.id, "name": person.name}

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
    todays = (db.query(Attendance, Person.name).join(Person, Person.id == Attendance.person_id)
              .filter(Attendance.day == today).order_by(Attendance.check_in.desc()).all())
    compliant = sum(1 for a, _ in todays if a.ppe and all(a.ppe.values()))
    start = today - timedelta(days=6)
    counts = dict(db.query(Attendance.day, func.count(Attendance.id))
                  .filter(Attendance.day >= start).group_by(Attendance.day).all())
    saved = missing.saved_contacts_today(db)
    return {
        "saved_contacts": saved,
        "saved_last_7_days": [{"day": (start + timedelta(days=i)).isoformat(),
                               "count": (saved["daily"] if saved else {}).get((start + timedelta(days=i)).isoformat())}
                              for i in range(7)],
        "today": today.isoformat(), "total_people": total, "present_today": len(todays),
        "absent_today": max(0, total - len(todays)),
        "checked_out_today": sum(1 for a, _ in todays if a.check_out), "ppe_compliant_today": compliant,
        "last_7_days": [{"day": (start + timedelta(days=i)).isoformat(),
                         "count": counts.get(start + timedelta(days=i), 0)} for i in range(7)],
        "recent": [{"person_id": a.person_id, "name": n, "check_in": a.check_in.isoformat(timespec="seconds"),
                    "check_out": a.check_out.isoformat(timespec="seconds") if a.check_out else None,
                    "source": a.source, "ppe": a.ppe} for a, n in todays[:8]],
    }


# ---------------------------------------------------------------- attendance helpers
def attach_attendance(result: dict, db: Session, source: str, *, check_location=False, lat=None, lon=None,
                      liveness: str | None = None, enforce_proof=False, proof: tuple[bytes, bool] | None = None,
                      when: datetime | None = None, checkin_only=False, expect: str | None = None):
    """Record a check-in or check-out for every recognised person in the analysed image.
    A shared location (lat/lon) is stored with the record; it is not checked (sites were removed).
    With enforce_proof (WhatsApp), a photo is refused when the company rule asks for a video.
    Only the required PPE items are stored. proof = (file bytes, is_video) is
    stored once (if the settings keep proofs) and linked to every record it checked in or out.
    when: the time the photo was taken (default now); checkin_only: never a check-out."""
    marked, rejected = [], []
    base = rules.defaults(db)
    stored: list[str | None] = []
    phones: dict[int, str] = {}

    def proof_path():
        if proof is None or not botapi.settings(db)["save_proofs"]:
            return None
        if not stored:
            stored.append(proofs.save(proof[0], proof[1]))
        return stored[0]
    for p in result["people"]:
        if p["person_id"] is None:
            continue
        person = db.get(Person, p["person_id"])
        if person is None:
            continue
        rule = rules.for_person(db, person, base)
        if enforce_proof and rule["proof"] == "video" and liveness not in ("passed", "no_turn"):
            rejected.append({"person_id": person.id, "name": person.name, "ok": False,
                             "reason": "video_required", "site": None})
            continue
        loc = {"lat": lat, "lon": lon} if lat is not None and lon is not None else None
        score = result["faces"][p["face"]]["score"] if p["face"] is not None else None
        rec, action = record_scan(db, person.id, source, score=score, ppe=rules.required_ppe(p["ppe"], rule["ppe_required"]),
                                  location=loc, liveness=liveness,
                                  when=when, allow_checkout=not checkin_only, want=expect)
        if action in ("check_in", "check_out"):
            if not phones:
                phones.update(botapi._phones() or {0: ""})
            connects.push(phones.get(person.id), action)      # keep ConnectsPlus in step (background)
            path = proof_path()
            if path:
                setattr(rec, "proof_in" if action == "check_in" else "proof_out", path)
                db.commit()
        elif action == "already" and expect == "check_in":    # here already, but not on ConnectsPlus: send it
            if not phones:
                phones.update(botapi._phones() or {0: ""})
            connects.push(phones.get(person.id), "check_in")
        info = {"person_id": person.id, "name": person.name, "action": action,
                "newly_marked": action == "check_in", "day": rec.day.isoformat(),
                "check_in": rec.check_in.isoformat(timespec="seconds"),
                "check_out": rec.check_out.isoformat(timespec="seconds") if rec.check_out else None,
                "site": None}
        p["attendance"] = info
        marked.append(info)
    result["attendance"] = marked
    result["rejected"] = rejected
    return result


async def _read_scan(file: UploadFile, turns: int | None):
    """Image, or a short video (for the liveness check). Returns (image, liveness dict | None, bytes)."""
    data = await file.read()
    if liveness.is_video(data):
        if turns is None:
            raise HTTPException(400, "Send liveness_turns with a video")
        res = await run_in_threadpool(liveness.check_video, data, turns)
        facts = {k: v for k, v in res.items() if k not in ("frame", "message")}
        log.info("liveness video (%d turns asked): %s", turns, facts)
        if not res["passed"] and liveness.KEEP_FAILED_DIR:
            liveness.keep_failed(data, turns, facts)
        if res["frame"] is None:
            raise HTTPException(422, f"liveness_failed: {res['reason']}")
        return res.pop("frame"), res, data
    return decode_image(data), None, data


# ---------------------------------------------------------------- detection
@app.post("/api/analyze")
async def analyze_image(mark_attendance: bool = Form(False), file: UploadFile = File(...),
                        db: Session = Depends(get_db), _=Depends(current_hr)):
    """Identify everyone in the image and check PPE. With mark_attendance=true,
    every recognised person is checked in (or out, later in the day)."""
    data = await file.read()
    img = decode_image(data)
    result = await run_in_threadpool(analyze, img, db)
    if mark_attendance:
        attach_attendance(result, db, "image", proof=(data, False))
    return result


@app.post("/api/attendance/mark")
async def attendance_mark(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db),
                          caller: str = Depends(hr_or_device), x_source: str | None = Header(default=None),
                          lat: float | None = Form(None), lon: float | None = Form(None),
                          check_location: bool = Form(False), liveness_turns: int | None = Form(None),
                          enforce_proof: bool = Form(False), checkin_only: bool = Form(False),
                          taken_at: float | None = Form(None), group_name: str | None = Form(None),
                          expect: str | None = Form(None)):
    """Send an image (or a liveness video); every recognised person in it is checked in, or
    checked out if they checked in earlier today.
    Auth: HR bearer token, or X-API-Key header for devices.
    Devices may send X-Source (e.g. a device name or WhatsApp number) to be shown as the
    record's source; otherwise the caller's IP address is stored.
    check_location: accepted for older clients, no longer checked (sites were removed).
    A video needs liveness_turns and must pass the head-turn check.
    enforce_proof=true (WhatsApp): a photo is refused when the company rule asks for a video.
    checkin_only=true: a repeat scan is never a check-out (photos posted in a WhatsApp group).
    taken_at (devices; unix seconds, at most 24 h ago): when the photo was taken.
    group_name (WhatsApp group photos): the photo is also logged for the WhatsApp group page."""
    img, live, data = await _read_scan(file, liveness_turns)
    when = None
    if taken_at is not None and caller == "device":
        t = datetime.fromtimestamp(taken_at)
        if not datetime.now() - timedelta(hours=24) <= t <= datetime.now() + timedelta(minutes=5):
            raise HTTPException(400, "taken_at must be within the last 24 hours")
        when = min(t, datetime.now())
    if live is not None and not live["passed"]:
        raise HTTPException(422, f"liveness_failed: {live['reason']}")
    result = await run_in_threadpool(analyze, img, db)
    if caller != "device":
        source = "image"
    else:
        source = "".join(c for c in (x_source or "") if c.isprintable()).strip()[:20] \
            or (request.client.host if request.client else "") or "device"
    result["liveness"] = live
    out = attach_attendance(result, db, source, check_location=check_location, lat=lat, lon=lon,
                            liveness=("no_turn" if live.get("no_turn") else "passed") if live else "not_checked",
                            enforce_proof=enforce_proof,
                            proof=(data, live is not None), when=when, checkin_only=checkin_only,
                            expect=expect if caller == "device" and expect in ("check_in", "check_out") else None)
    if group_name is not None and caller == "device" and live is None:
        log_group_photo(db, out, data, group_name, when or datetime.now())
    return out


def log_group_photo(db: Session, out: dict, data: bytes, group_name: str, when: datetime) -> None:
    """Keep a record of a WhatsApp group photo: who was recognised and how many faces were not."""
    proof = next((r.proof_in for e in out["attendance"] if e["action"] == "check_in"
                  for r in [db.query(Attendance).filter_by(person_id=e["person_id"], day=date.fromisoformat(e["day"])).first()]
                  if r and r.proof_in), None)
    if proof is None and botapi.settings(db)["save_proofs"]:
        proof = proofs.save(data, False)
    base = rules.defaults(db)
    ppe = {}
    for p in out["people"]:
        person = db.get(Person, p["person_id"]) if p.get("person_id") is not None else None
        if person is not None and p.get("ppe") is not None:   # only the required items
            ppe[person.id] = rules.required_ppe(p["ppe"], rules.for_person(db, person, base)["ppe_required"])
    people = [{"person_id": e["person_id"], "name": e["name"], "action": e["action"], "check_in": e["check_in"],
               "ppe": ppe.get(e["person_id"])} for e in out["attendance"]]
    unknown = sum(1 for f in out["faces"] if f.get("person_id") is None)
    db.add(GroupPhoto(day=when.date(), taken_at=when, group_name=group_name.strip()[:100] or None, proof=proof,
                      faces=len(out["faces"]), unknown=unknown, people=people))
    db.commit()


@app.get("/api/group/day")
def group_day(day: date | None = None, db: Session = Depends(get_db), _=Depends(current_hr)):
    """The WhatsApp group page: photos posted in the watched group(s) on a day, who is present
    from them, and who was not seen."""
    day = day or date.today()
    photos = db.query(GroupPhoto).filter(GroupPhoto.day == day).order_by(GroupPhoto.taken_at).all()
    present: dict[int, dict] = {}
    for ph in photos:
        for p in ph.people or []:
            seen = present.setdefault(p["person_id"], {"person_id": p["person_id"], "name": p["name"],
                                                       "first_seen": ph.taken_at.isoformat(timespec="seconds"),
                                                       "photos": 0, "ppe": p.get("ppe")})
            seen["photos"] += 1
    people = db.query(Person.id, Person.name, Person.employee_code).order_by(Person.name).all()
    not_seen = [{"person_id": i, "name": n, "employee_code": c} for i, n, c in people if i not in present]
    return {
        "day": day.isoformat(),
        "groups": botapi.settings(db)["groups"],
        "photos": [{"id": ph.id, "taken_at": ph.taken_at.isoformat(timespec="seconds"), "group": ph.group_name,
                    "has_photo": proofs.path(ph.proof) is not None, "faces": ph.faces, "unknown": ph.unknown,
                    "people": ph.people or []} for ph in photos],
        "present": sorted(present.values(), key=lambda p: p["first_seen"]),
        "not_seen": not_seen,
        "total_people": len(people),
        "sync": botapi.sync_state(db),
        # every group with photos here (also ones no longer watched), for "Remove group"
        "known_groups": [{"name": g, "photos": n, "watched": g in botapi.settings(db)["groups"]} for g, n in
                         db.query(GroupPhoto.group_name, func.count(GroupPhoto.id)).filter(GroupPhoto.group_name.isnot(None))
                         .group_by(GroupPhoto.group_name).order_by(GroupPhoto.group_name)],
    }


@app.delete("/api/group")
def remove_group(name: str, checkins: bool = False, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Remove a WhatsApp group: stop watching it and delete its photo records from the group page.
    checkins=true also deletes the check-ins its photos made (only those with no check-out since)."""
    from .db import AppSetting
    row = db.get(AppSetting, botapi.KEY)
    if row and row.value and name in (row.value.get("groups") or []):
        row.value = {**row.value, "groups": [g for g in row.value["groups"] if g != name]}
    photos = db.query(GroupPhoto).filter(GroupPhoto.group_name == name).all()
    removed = 0
    if checkins:
        for ph in photos:
            for e in ph.people or []:
                if e.get("action") != "check_in":
                    continue
                rec = db.query(Attendance).filter_by(person_id=e["person_id"], day=ph.day).first()
                if rec and rec.check_out is None and (rec.source or "").startswith("WA group") \
                        and rec.check_in.isoformat(timespec="seconds") == (e.get("check_in") or "")[:19]:
                    db.delete(rec)
                    removed += 1
    for ph in photos:
        db.delete(ph)
    db.commit()
    return {"photos": len(photos), "checkins": removed, "groups": botapi.settings(db)["groups"]}


@app.get("/api/group/photos/{photo_id}")
def group_photo(photo_id: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    ph = db.get(GroupPhoto, photo_id)
    f = proofs.path(ph.proof) if ph else None
    if f is None:
        raise HTTPException(404, "Photo not stored")
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.delete("/api/group/photos/{photo_id}")
def group_photo_delete(photo_id: int, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Delete one group photo record and its stored picture (check-ins it made stay; delete those in Attendance)."""
    ph = db.get(GroupPhoto, photo_id)
    if ph is None:
        raise HTTPException(404, "Not found")
    f = proofs.path(ph.proof)
    db.delete(ph)
    db.commit()
    if f is not None and not db.query(GroupPhoto.id).filter(GroupPhoto.proof == ph.proof).first():
        f.unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/attendance/verify")
async def attendance_verify(file: UploadFile = File(...), db: Session = Depends(get_db),
                            caller: str = Depends(hr_or_device), lat: float | None = Form(None),
                            lon: float | None = Form(None), check_location: bool = Form(False),
                            liveness_turns: int | None = Form(None)):
    """Who is in the image, recording nothing. Lets integrations (e.g. the WhatsApp bot) check
    the sender before calling mark. Faces only (no PPE check, which mark does), so it is fast.
    Adds "liveness" (video only), "group_photos", and per recognised face "location" and "rules"."""
    img, live, _ = await _read_scan(file, liveness_turns)
    result = await run_in_threadpool(identify, img, db)
    result["liveness"] = live
    base = rules.defaults(db)
    result["group_photos"] = bool(base["group_photos"])
    for f in result["faces"]:
        if f["person_id"] is not None:
            person = db.get(Person, f["person_id"])
            f["location"] = {"ok": True, "reason": None, "site_id": None, "site": None, "distance_m": None} \
                if person else None
            f["rules"] = rules.for_person(db, person, base) if person else None
    return result


@app.get("/api/attendance/rules/{person_id}")
def attendance_rules(person_id: int, db: Session = Depends(get_db), _=Depends(hr_or_device)):
    """What this person must send (photo or video) and wear. Used by the WhatsApp bot."""
    person = db.get(Person, person_id)
    if person is None:
        raise HTTPException(404, "Person not found")
    return rules.for_person(db, person)


class ManualIn(BaseModel):
    person_id: int
    day: date | None = None
    check_in: str | None = None    # "HH:MM"; default now
    check_out: str | None = None   # "HH:MM"; may be past midnight for night shifts


def _hhmm(value: str, day: date, after: datetime | None = None) -> datetime:
    try:
        t = datetime.strptime(value, "%H:%M").time()
    except ValueError:
        raise HTTPException(400, "Times must be HH:MM")
    dt = datetime.combine(day, t)
    return dt + timedelta(days=1) if after and dt <= after else dt


@app.post("/api/attendance/manual")
def attendance_manual(body: ManualIn, db: Session = Depends(get_db), _=Depends(current_hr)):
    """HR adds or corrects a day: check-in and/or check-out time."""
    if not db.get(Person, body.person_id):
        raise HTTPException(404, "Person not found")
    day = body.day or date.today()
    rec = db.query(Attendance).filter_by(person_id=body.person_id, day=day).first()
    created = rec is None
    if created:
        when = _hhmm(body.check_in, day) if body.check_in else datetime.combine(day, datetime.now().time())
        rec = Attendance(person_id=body.person_id, day=day, check_in=when, source="manual")
        db.add(rec)
    elif body.check_in:
        rec.check_in, rec.source = _hhmm(body.check_in, day), "manual"
    if body.check_out:
        rec.check_out = _hhmm(body.check_out, day, after=rec.check_in)
        rec.check_out_source = "manual"
    db.commit()
    return {"person_id": body.person_id, "day": day.isoformat(), "newly_marked": created,
            "check_in": rec.check_in.isoformat(timespec="seconds"),
            "check_out": rec.check_out.isoformat(timespec="seconds") if rec.check_out else None}


@app.get("/api/attendance/proof/{rec_id}/{which}")
def attendance_proof(rec_id: int, which: str, db: Session = Depends(get_db), _=Depends(current_hr)):
    """The photo or video a check-in (which=in) or check-out (which=out) was made from."""
    rec = db.get(Attendance, rec_id)
    if rec is None or which not in ("in", "out"):
        raise HTTPException(404, "Not found")
    f = proofs.path(rec.proof_in if which == "in" else rec.proof_out)
    if f is None:
        raise HTTPException(404, "No photo or video stored for this record")
    return FileResponse(f, media_type=proofs.media_type(f), headers={"Cache-Control": "private, max-age=3600"})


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


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _download(data: bytes, media: str, name: str):
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/attendance/report")
def attendance_report(start: date, end: date, person_ids: str | None = Query(None),
                      db: Session = Depends(get_db), _=Depends(current_hr)):
    """Attendance and hours worked for one or many people over any date range."""
    return build_report(db, start, end, _parse_ids(person_ids))


@app.get("/api/attendance/export.csv")
def attendance_csv(start: date, end: date, person_ids: str | None = Query(None),
                   db: Session = Depends(get_db), _=Depends(current_hr)):
    rep = build_report(db, start, end, _parse_ids(person_ids))
    buf = io.StringIO()
    csv.writer(buf).writerows(daily_rows(rep))
    return _download(buf.getvalue().encode("utf-8-sig"), "text/csv", f"attendance_{start}_{end}.csv")


@app.get("/api/attendance/export.xlsx")
def attendance_xlsx(start: date, end: date, person_ids: str | None = Query(None),
                    db: Session = Depends(get_db), _=Depends(current_hr)):
    """Payroll workbook: summary per employee, daily log, and PPE misses."""
    rep = build_report(db, start, end, _parse_ids(person_ids))
    data = payroll_xlsx(rep, ppe_report(db, start, end))
    return _download(data, XLSX, f"payroll_{start}_{end}.xlsx")


@app.get("/api/reports/ppe")
def ppe_summary(start: date, end: date, db: Session = Depends(get_db),
                _=Depends(current_hr)):
    return ppe_report(db, start, end)


class PpeEdit(BaseModel):
    ok: bool = True       # HR checked the photo: everything required was worn (a wrong detection)


def _ppe_record(db: Session, person_id: int, day: date) -> Attendance:
    rec = db.query(Attendance).filter_by(person_id=person_id, day=day).first()
    if rec is None or not rec.ppe:
        raise HTTPException(404, "No PPE check for this person on this day")
    return rec


@app.put("/api/reports/ppe/{person_id}/{day}")
def ppe_edit(person_id: int, day: date, body: PpeEdit, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Correct a PPE result: mark every checked item as worn (the check-in itself is not changed)."""
    rec = _ppe_record(db, person_id, day)
    if body.ok:
        rec.ppe = {k: True for k in rec.ppe}
    db.commit()
    return {"ok": True, "ppe": rec.ppe}


@app.delete("/api/reports/ppe/{person_id}/{day}")
def ppe_delete(person_id: int, day: date, db: Session = Depends(get_db), _=Depends(current_hr)):
    """Remove a day's PPE result from the report (the check-in itself stays in Attendance)."""
    rec = _ppe_record(db, person_id, day)
    rec.ppe = None
    db.commit()
    return {"ok": True}


@app.get("/api/reports/ppe.xlsx")
def ppe_download(start: date, end: date, db: Session = Depends(get_db),
                 _=Depends(current_hr)):
    return _download(ppe_xlsx(ppe_report(db, start, end)), XLSX, f"ppe_{start}_{end}.xlsx")


# ---------------------------------------------------------------- built portal (frontend/dist)
# When the Vue app has been built (npm run build), the API serves it too, so one process on one
# port is the whole portal (used by run_server.bat, the always-on mode). Docker uses nginx instead.
_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if (_DIST / "index.html").is_file():
    @app.get("/{path:path}", include_in_schema=False)
    def portal(path: str):
        if path.startswith("api/") or path == "api":
            raise HTTPException(404, "Not Found")
        f = (_DIST / path).resolve()
        if path and f.is_file() and _DIST in f.parents:
            return FileResponse(f)
        return FileResponse(_DIST / "index.html", headers={"Cache-Control": "no-cache"})
