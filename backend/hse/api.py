"""HSE AI API (/api/hse/...): its own pages, its own data. HR login for the pages; the HSE watcher sends photos
with the device key (X-API-Key)."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.security import current_hr, hr_or_device

from . import engine, jobs, store, wa

router = APIRouter(prefix="/api/hse", tags=["hse"])
MAX_BYTES = 15 * 1024 * 1024


def _workers() -> dict[int, dict]:
    return {r["id"]: dict(r) for r in store.q("SELECT id, name, employee_id, phone, photo FROM workers")}


def _person(r, workers) -> dict:
    wid = r["l_worker_id"] if r["l_worker_id"] is not None else r["worker_id"]
    w = workers.get(wid) if wid else None
    ppe = {k: bool(r[f"l_{k}"] if r[f"l_{k}"] is not None else r[k]) for k in store.ITEMS}
    return {"id": r["id"], "box": json.loads(r["box"]), "face": json.loads(r["face"]) if r["face"] else None,
            "worker_id": wid, "name": w["name"] if w else None, "employee_id": w["employee_id"] if w else None,
            "face_score": r["face_score"], "ppe": ppe, "detected": {k: bool(r[k]) for k in store.ITEMS},
            "reviewed": r["reviewed_at"] is not None, "not_a_person": bool(r["not_a_person"]),
            "compliant": all(ppe.values()), "missing": [store.ITEM_NAMES[k] for k, v in ppe.items() if not v]}


def _photo(row, workers, with_people=True) -> dict:
    out = {k: row[k] for k in ("id", "source", "sender", "caption", "names", "group_name", "taken_at",
                               "received_at", "status", "error", "width", "height")}
    if with_people:
        people = [_person(r, workers) for r in store.q("SELECT * FROM people WHERE photo_id=? ORDER BY idx",
                                                       (row["id"],))]
        out["people"] = [p for p in people if not p["not_a_person"]]
        out["compliant"] = bool(out["people"]) and all(p["compliant"] for p in out["people"])
    return out


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard")
def dashboard(day: str | None = None, _=Depends(current_hr)):
    d = date.fromisoformat(day) if day else date.today()
    workers = _workers()

    def stats(start: date, end: date) -> dict:
        rows = store.q("SELECT p.* FROM people p JOIN photos ph ON ph.id = p.photo_id WHERE ph.status='done' "
                       "AND ph.source != 'training' AND p.not_a_person = 0 AND date(ph.taken_at) BETWEEN ? AND ?",
                       (start.isoformat(), end.isoformat()))
        people = [_person(r, workers) for r in rows]
        missing = {store.ITEM_NAMES[k]: sum(1 for p in people if not p["ppe"][k]) for k in store.ITEMS}
        ok = sum(1 for p in people if p["compliant"])
        photos = store.one("SELECT count(*) n FROM photos WHERE source != 'training' AND date(taken_at) BETWEEN ? "
                           "AND ?", (start.isoformat(), end.isoformat()))["n"]
        return {"photos": photos, "people": len(people), "compliant": ok, "not_compliant": len(people) - ok,
                "rate": round(100 * ok / len(people)) if people else None, "missing": missing,
                "known": sum(1 for p in people if p["worker_id"]),
                "present": len({p["worker_id"] for p in people if p["worker_id"]})}
    week = []
    for i in range(6, -1, -1):
        day_i = d - timedelta(days=i)
        s = stats(day_i, day_i)
        week.append({"day": day_i.isoformat(), "people": s["people"], "compliant": s["compliant"], "rate": s["rate"]})
    offenders = []
    rows = store.q("SELECT p.*, ph.taken_at FROM people p JOIN photos ph ON ph.id = p.photo_id WHERE "
                   "ph.status='done' AND ph.source != 'training' AND p.not_a_person = 0 AND date(ph.taken_at) = ? "
                   "ORDER BY ph.taken_at DESC", (d.isoformat(),))
    for r in rows:
        p = _person(r, workers)
        if not p["compliant"]:
            offenders.append({**p, "photo_id": r["photo_id"], "taken_at": r["taken_at"]})
    return {"day": d.isoformat(), "today": stats(d, d), "week": week, "not_compliant": offenders[:50],
            "queue": jobs.queue_counts(), "workers": len(workers), "whatsapp": wa.status()["state"]}


# ------------------------------------------------------------------ photos
@router.get("/photos")
def photos(day: str | None = None, status: str | None = None, only: str | None = None, worker: int | None = None,
           page: int = 1, _=Depends(current_hr)):
    """Photos from the HSE group (and saved test photos), newest first. only=problems: someone is missing gear."""
    where, args = ["source != 'training'"], []
    if day:
        where.append("date(taken_at) = ?")
        args.append(day)
    if status:
        where.append("status = ?")
        args.append(status)
    if worker:
        where.append("id IN (SELECT photo_id FROM people WHERE coalesce(l_worker_id, worker_id) = ?)")
        args.append(worker)
    rows = store.q("SELECT * FROM photos WHERE " + " AND ".join(where) + " ORDER BY taken_at DESC, id DESC", args)
    workers = _workers()
    items = [_photo(r, workers) for r in rows]
    if only == "problems":
        items = [p for p in items if p["status"] == "done" and not p["compliant"]]
    per = 24
    return {"total": len(items), "page": page, "per_page": per, "items": items[(page - 1) * per: page * per]}


@router.get("/photos/{photo_id}")
def photo(photo_id: int, _=Depends(current_hr)):
    row = store.one("SELECT * FROM photos WHERE id=?", (photo_id,))
    if not row:
        raise HTTPException(404, "photo not found")
    return _photo(row, _workers())


@router.get("/photos/{photo_id}/image")
def photo_image(photo_id: int, _=Depends(current_hr)):
    row = store.one("SELECT file FROM photos WHERE id=?", (photo_id,))
    if not row or not store.photo_path(row["file"]).exists():
        raise HTTPException(404, "photo not found")
    return FileResponse(store.photo_path(row["file"]))


@router.post("/photos/{photo_id}/recheck")
def recheck(photo_id: int, _=Depends(current_hr)):
    if not store.one("SELECT id FROM photos WHERE id=?", (photo_id,)):
        raise HTTPException(404, "photo not found")
    store.run("UPDATE photos SET status='queued' WHERE id=?", (photo_id,))
    jobs._wake.set()
    return {"ok": True}


@router.delete("/photos/{photo_id}")
def delete_photo(photo_id: int, _=Depends(current_hr)):
    row = store.one("SELECT file FROM photos WHERE id=?", (photo_id,))
    if not row:
        raise HTTPException(404, "photo not found")
    store.run("DELETE FROM people WHERE photo_id=?", (photo_id,))
    store.run("DELETE FROM photos WHERE id=?", (photo_id,))
    if not store.one("SELECT id FROM photos WHERE file=?", (row["file"],)):
        store.photo_path(row["file"]).unlink(missing_ok=True)
    return {"ok": True}


@router.post("/upload")
async def upload(file: UploadFile = File(...), caption: str = Form(""), _=Depends(current_hr)):
    """Check a photo by hand (same as one sent in the HSE group)."""
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "photo too large or empty")
    pid = jobs.add_photo(data, "upload", caption=caption, ext=Path(file.filename or "x.jpg").suffix)
    return {"id": pid}


@router.post("/ingest")
async def ingest(file: UploadFile = File(...), msg_id: str = Form(...), sender: str = Form(""),
                 caption: str = Form(""), group_name: str = Form(""), taken_at: float | None = Form(None),
                 who=Depends(hr_or_device)):
    """A photo from the HSE WhatsApp group (sent by hse_watcher with the device key)."""
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "photo too large or empty")
    when = datetime.fromtimestamp(taken_at).isoformat(timespec="seconds") if taken_at else None
    pid = jobs.add_photo(data, "whatsapp", msg_id=msg_id, sender=sender, caption=caption, group_name=group_name,
                         taken_at=when, ext=Path(file.filename or "x.jpg").suffix)
    return {"id": pid, "duplicate": pid is None}


class NamesIn(BaseModel):
    sender: str = Field("", max_length=60)
    text: str = Field(..., max_length=2000)
    at: float | None = None


@router.post("/ingest/names")
def ingest_names(body: NamesIn, _=Depends(hr_or_device)):
    """Names written in the group right after photos (same sender, within 10 minutes): kept with those photos."""
    since = (datetime.fromtimestamp(body.at) if body.at else datetime.now()) - timedelta(minutes=10)
    rows = store.q("SELECT id, names FROM photos WHERE source='whatsapp' AND sender=? AND received_at >= ?",
                   (body.sender, since.isoformat(timespec="seconds")))
    for r in rows:
        store.run("UPDATE photos SET names=? WHERE id=?", (((r["names"] or "") + "\n" + body.text).strip(), r["id"]))
    return {"updated": len(rows)}


# ------------------------------------------------------------------ correcting a result
class LabelIn(BaseModel):
    helmet: bool
    safety_jacket: bool
    blue_shirt: bool
    safety_shoes: bool
    worker_id: int | None = None
    not_a_person: bool = False


@router.put("/people/{person_id}")
def label(person_id: int, body: LabelIn, _=Depends(current_hr)):
    if not store.one("SELECT id FROM people WHERE id=?", (person_id,)):
        raise HTTPException(404, "person not found")
    if body.worker_id is not None and body.worker_id > 0 and not store.one("SELECT id FROM workers WHERE id=?",
                                                                            (body.worker_id,)):
        raise HTTPException(422, "unknown worker")
    store.run("UPDATE people SET l_helmet=?, l_safety_jacket=?, l_blue_shirt=?, l_safety_shoes=?, l_worker_id=?, "
              "not_a_person=?, reviewed_at=? WHERE id=?",
              (int(body.helmet), int(body.safety_jacket), int(body.blue_shirt), int(body.safety_shoes),
               body.worker_id if body.worker_id and body.worker_id > 0 else None, int(body.not_a_person),
               store.now(), person_id))
    return {"ok": True}


# ------------------------------------------------------------------ workers (faces from user-data)
@router.get("/workers")
def workers(_=Depends(current_hr)):
    seen = {r["wid"]: r for r in store.q(
        "SELECT coalesce(l_worker_id, worker_id) wid, count(*) n, max(ph.taken_at) last FROM people p "
        "JOIN photos ph ON ph.id = p.photo_id WHERE coalesce(l_worker_id, worker_id) IS NOT NULL "
        "AND ph.source != 'training' GROUP BY wid")}
    samples = {r["worker_id"]: r["n"] for r in store.q("SELECT worker_id, count(*) n FROM embeddings GROUP BY worker_id")}
    out = []
    for w in store.q("SELECT * FROM workers ORDER BY name"):
        s = seen.get(w["id"])
        out.append({"id": w["id"], "name": w["name"], "employee_id": w["employee_id"], "phone": w["phone"],
                    "samples": samples.get(w["id"], 0), "photos": s["n"] if s else 0,
                    "last_seen": s["last"] if s else None})
    return {"items": out, "job": jobs.workers_job(), "user_data": str(jobs.USER_DATA),
            "user_data_files": len([p for p in jobs.USER_DATA.glob("*") if p.suffix.lower() in jobs.IMAGE_EXT])
            if jobs.USER_DATA.exists() else 0}


@router.get("/workers/{worker_id}/photo")
def worker_photo(worker_id: int, _=Depends(current_hr)):
    row = store.one("SELECT photo FROM workers WHERE id=?", (worker_id,))
    path = store.WORKER_PHOTOS / (row["photo"] or "") if row else None
    if not path or not path.is_file():
        raise HTTPException(404, "photo not found")
    return FileResponse(path)


@router.post("/workers/import")
def import_workers(_=Depends(current_hr)):
    if not jobs.import_workers():
        raise HTTPException(409, "an import is already running")
    return jobs.workers_job()


def _one_face(data: bytes):
    """(face vector, the photo, its face box). One clear face, or a clear message why not."""
    import cv2
    import numpy as np
    raw = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if raw is None:
        raise HTTPException(400, "Not a valid image")
    img = engine.fit(raw)
    found = engine.faces.detect(img)
    if not found:
        raise HTTPException(422, "No face found. Use a clear, front-facing photo.")
    if len(found) > 1:
        raise HTTPException(422, f"{len(found)} faces found. Use a photo of one person only.")
    return engine.faces.embed(img, found[0]), img, found[0]


def _gear_of(img, face) -> dict | None:
    """The gear check of the registered worker's photo (shown on the Register page). None if no body is found."""
    fx, fy, fw, fh = [float(v) for v in face[:4]]
    best = None
    for p in engine.analyze(img):
        f = p["face"]
        if f and abs(f[0] - fx) < fw * 0.5 and abs(f[1] - fy) < fh * 0.5:
            best = p
            break
    if best is None:
        return None
    return {"box": best["box"], "ppe": {k: best[k] for k in store.ITEMS}}


@router.post("/workers")
async def add_worker(name: str = Form(..., min_length=2, max_length=100), employee_id: str = Form("", max_length=30),
                     phone: str = Form("", max_length=20), worker_id: int | None = Form(None),
                     file: UploadFile = File(...), _=Depends(current_hr)):
    """Register a worker's face. The same employee ID (or worker_id) adds another face sample to that worker.
    Also returns where the face is and the gear check of the photo, for the Register page's animation."""
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "Photo too large or empty")
    vec, img, face = await run_in_threadpool(_one_face, data)
    existing = (store.one("SELECT id FROM workers WHERE id=?", (worker_id,)) if worker_id else
                store.one("SELECT id FROM workers WHERE employee_id=?", (employee_id.strip(),)) if employee_id.strip() else None)
    wid = jobs.save_worker(name.strip(), employee_id.strip(), data, Path(file.filename or "x.jpg").suffix, vec,
                           phone.strip(), add_sample=existing is not None, worker_id=existing["id"] if existing else None)
    samples = store.one("SELECT count(*) n FROM embeddings WHERE worker_id=?", (wid,))["n"]
    try:
        gear = await run_in_threadpool(_gear_of, img, face)
    except Exception:   # noqa: BLE001  the worker is registered; the gear check is only shown
        gear = None
    fx, fy, fw, fh = [float(v) for v in face[:4]]
    return {"id": wid, "name": name.strip(), "samples": samples, "new": existing is None,
            "width": img.shape[1], "height": img.shape[0], "face": [fx, fy, fx + fw, fy + fh], "gear": gear}


class WorkerIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    employee_id: str = Field("", max_length=30)
    phone: str = Field("", max_length=20)


@router.put("/workers/{worker_id}")
def edit_worker(worker_id: int, body: WorkerIn, _=Depends(current_hr)):
    if not store.one("SELECT id FROM workers WHERE id=?", (worker_id,)):
        raise HTTPException(404, "worker not found")
    emp = body.employee_id.strip() or None
    if emp and store.one("SELECT id FROM workers WHERE employee_id=? AND id != ?", (emp, worker_id)):
        raise HTTPException(409, "Another worker has this employee ID")
    store.run("UPDATE workers SET name=?, employee_id=?, phone=? WHERE id=?",
              (body.name.strip(), emp, body.phone.strip(), worker_id))
    return {"ok": True}


@router.delete("/workers/{worker_id}")
def delete_worker(worker_id: int, _=Depends(current_hr)):
    row = store.one("SELECT photo FROM workers WHERE id=?", (worker_id,))
    if not row:
        raise HTTPException(404, "worker not found")
    store.run("DELETE FROM embeddings WHERE worker_id=?", (worker_id,))
    store.run("DELETE FROM workers WHERE id=?", (worker_id,))
    store.run("UPDATE people SET worker_id=NULL WHERE worker_id=?", (worker_id,))
    store.run("UPDATE people SET l_worker_id=NULL WHERE l_worker_id=?", (worker_id,))
    return {"ok": True}


# ------------------------------------------------------------------ present (who was on site, with gear)
def presence_rows(start: date, end: date) -> list[dict]:
    """One row per recognised worker per day, from the group photos: first / last seen, and the gear in their latest
    photo of the day (a worker is 'ok' when that photo shows all four items)."""
    workers = _workers()
    rows = store.q("SELECT p.*, ph.taken_at, ph.id photo FROM people p JOIN photos ph ON ph.id = p.photo_id "
                   "WHERE ph.status = 'done' AND ph.source != 'training' AND p.not_a_person = 0 "
                   "AND coalesce(p.l_worker_id, p.worker_id) IS NOT NULL AND date(ph.taken_at) BETWEEN ? AND ? "
                   "ORDER BY ph.taken_at, ph.id", (start.isoformat(), end.isoformat()))
    days: dict[tuple, dict] = {}
    for r in rows:
        p = _person(r, workers)
        if not p["worker_id"] or p["worker_id"] not in workers:
            continue
        key = (r["taken_at"][:10], p["worker_id"])
        d = days.setdefault(key, {"day": key[0], "worker_id": p["worker_id"], "name": p["name"],
                                  "employee_id": p["employee_id"], "first_seen": r["taken_at"], "photos": 0})
        d.update(last_seen=r["taken_at"], photo_id=r["photo"], ppe=p["ppe"], missing=p["missing"],
                 compliant=p["compliant"])
        d["photos"] += 1
    return sorted(days.values(), key=lambda d: (d["day"], d["name"] or ""))


@router.get("/presence")
def presence(day: str | None = None, _=Depends(current_hr)):
    d = date.fromisoformat(day) if day else date.today()
    present = presence_rows(d, d)
    seen = {p["worker_id"] for p in present}
    absent = [{"worker_id": w["id"], "name": w["name"], "employee_id": w["employee_id"]}
              for w in store.q("SELECT id, name, employee_id FROM workers ORDER BY name") if w["id"] not in seen]
    unknown = store.one("SELECT count(*) n FROM people p JOIN photos ph ON ph.id = p.photo_id WHERE ph.status='done' "
                        "AND ph.source != 'training' AND p.not_a_person = 0 AND p.face IS NOT NULL "
                        "AND coalesce(p.l_worker_id, p.worker_id) IS NULL AND date(ph.taken_at) = ?",
                        (d.isoformat(),))["n"]
    return {"day": d.isoformat(), "present": present, "absent": absent, "unknown_faces": unknown,
            "summary": {"present": len(present), "compliant": sum(1 for p in present if p["compliant"]),
                        "absent": len(absent), "workers": len(present) + len(absent)}}


@router.get("/presence.csv")
def presence_csv(start: date, end: date, _=Depends(current_hr)):
    import csv
    import io
    from fastapi.responses import Response
    if (end - start).days > 366 or end < start:
        raise HTTPException(422, "Choose a range of at most one year")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Day", "Worker", "Employee ID", "First seen", "Last seen", "Photos",
                *[store.ITEM_NAMES[k] for k in store.ITEMS], "All gear", "Missing"])
    for r in presence_rows(start, end):
        w.writerow([r["day"], r["name"], r["employee_id"] or "", r["first_seen"][11:16], r["last_seen"][11:16],
                    r["photos"], *["Yes" if r["ppe"][k] else "No" for k in store.ITEMS],
                    "Yes" if r["compliant"] else "No", ", ".join(r["missing"])])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="hse-present-{start}-{end}.csv"'})


# ------------------------------------------------------------------ scorecard (5 points a day)
SCORE_MAX_DAYS = 366


def scorecard(start: date, end: date) -> dict:
    """Every registered worker, every site day (a day with at least one group photo): 1 point for being present
    plus 1 for each of the 4 gear items in their latest photo that day, out of 5. Absent on a site day = 0."""
    if end < start or (end - start).days >= SCORE_MAX_DAYS:
        raise HTTPException(422, "Choose a range of at most one year")
    site_days = [r["d"] for r in store.q(
        "SELECT DISTINCT date(taken_at) d FROM photos WHERE status='done' AND source != 'training' "
        "AND date(taken_at) BETWEEN ? AND ? ORDER BY d", (start.isoformat(), end.isoformat()))]
    seen = {(r["worker_id"], r["day"]): r for r in presence_rows(start, end)}
    out = []
    for w in store.q("SELECT id, name, employee_id FROM workers ORDER BY name"):
        days, items = {}, {k: 0 for k in store.ITEMS}
        for d in site_days:
            r = seen.get((w["id"], d))
            if r:
                for k in store.ITEMS:
                    items[k] += bool(r["ppe"][k])
                days[d] = {"present": True, "ppe": r["ppe"], "score": 1 + sum(bool(r["ppe"][k]) for k in store.ITEMS),
                           "photo_id": r["photo_id"], "missing": r["missing"]}
            else:
                days[d] = {"present": False, "score": 0}
        present = sum(1 for v in days.values() if v["present"])
        total, best = sum(v["score"] for v in days.values()), 5 * len(site_days)
        out.append({"worker_id": w["id"], "name": w["name"], "employee_id": w["employee_id"], "days": days,
                    "present_days": present, "full_days": sum(1 for v in days.values() if v["score"] == 5),
                    "items": items, "points": total, "max": best,
                    "percent": round(100 * total / best) if best else None,
                    "avg": round(total / len(site_days), 1) if site_days else None})
    return {"start": start.isoformat(), "end": end.isoformat(), "site_days": site_days, "workers": out}


def _range(days: int, end: str | None):
    e = date.fromisoformat(end) if end else date.today()
    return e - timedelta(days=max(1, min(days, SCORE_MAX_DAYS)) - 1), e


@router.get("/scorecard")
def scorecard_view(days: int = 90, end: str | None = None, _=Depends(current_hr)):
    return scorecard(*_range(days, end))


def monthly(months: int) -> dict:
    """Each worker's score per calendar month, from the daily 5/5 marks: the points of every site day in the month
    added up, out of 5 x the month's site days (absent site days count 0). The current month is so far."""
    months = max(1, min(months, 12))
    today = date.today()
    y, m = today.year, today.month - (months - 1)
    while m < 1:
        y, m = y - 1, m + 12
    sc = scorecard(date(y, m, 1), today)
    keys = []
    for i in range(months):
        mm, yy = (m + i - 1) % 12 + 1, y + (m + i - 1) // 12
        keys.append(f"{yy:04d}-{mm:02d}")
    days_in = {k: [d for d in sc["site_days"] if d.startswith(k)] for k in keys}

    def stats(day_scores: list[tuple[int, bool]], n_days: int) -> dict:
        pts = sum(sc_ for sc_, _ in day_scores)
        return {"points": pts, "max": 5 * n_days, "site_days": n_days,
                "present_days": sum(1 for _, p in day_scores if p), "full_days": sum(1 for sc_, _ in day_scores if sc_ == 5),
                "percent": round(100 * pts / (5 * n_days)) if n_days else None,
                "avg": round(pts / n_days, 1) if n_days else None}

    workers, team = [], {k: [0, 0] for k in keys}
    for w in sc["workers"]:
        per = {}
        for k in keys:
            ds = [(w["days"][d]["score"], w["days"][d]["present"]) for d in days_in[k]]
            per[k] = stats(ds, len(days_in[k]))
            team[k][0] += per[k]["points"]
            team[k][1] += per[k]["max"]
        workers.append({"worker_id": w["worker_id"], "name": w["name"], "employee_id": w["employee_id"],
                        "months": per, "points": w["points"], "max": w["max"], "percent": w["percent"], "avg": w["avg"]})
    return {"months": [{"month": k, "site_days": len(days_in[k]),
                        "team_percent": round(100 * team[k][0] / team[k][1]) if team[k][1] else None} for k in keys],
            "start": sc["start"], "end": sc["end"], "workers": workers}


@router.get("/scorecard/monthly")
def scorecard_monthly(months: int = 6, _=Depends(current_hr)):
    return monthly(months)


@router.get("/scorecard/monthly.csv")
def scorecard_monthly_csv(months: int = 6, _=Depends(current_hr)):
    import csv
    import io
    from fastapi.responses import Response
    mo = monthly(months)
    buf = io.StringIO()
    w = csv.writer(buf)
    keys = [m["month"] for m in mo["months"]]
    w.writerow(["Worker", "Employee ID", "Overall %", "Overall avg (of 5)", *[f"{k} %" for k in keys],
                *[f"{k} points" for k in keys]])
    for r in mo["workers"]:
        w.writerow([r["name"], r["employee_id"] or "", "" if r["percent"] is None else r["percent"],
                    "" if r["avg"] is None else r["avg"],
                    *["" if r["months"][k]["percent"] is None else r["months"][k]["percent"] for k in keys],
                    *[f'{r["months"][k]["points"]}/{r["months"][k]["max"]}' for k in keys]])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="hse-monthly-{keys[0]}-{keys[-1]}.csv"'})


@router.get("/scorecard.csv")
def scorecard_csv(days: int = 90, end: str | None = None, _=Depends(current_hr)):
    import csv
    import io
    from fastapi.responses import Response
    sc = scorecard(*_range(days, end))
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Worker", "Employee ID", "Score %", "Average (of 5)", "Points", "Out of", "Site days", "Present days",
                "Full 5/5 days", *[f"{store.ITEM_NAMES[k]} days" for k in store.ITEMS], *sc["site_days"]])
    for r in sc["workers"]:
        w.writerow([r["name"], r["employee_id"] or "", r["percent"] if r["percent"] is not None else "",
                    r["avg"] if r["avg"] is not None else "", r["points"], r["max"], len(sc["site_days"]),
                    r["present_days"], r["full_days"], *[r["items"][k] for k in store.ITEMS],
                    *[r["days"][d]["score"] for d in sc["site_days"]]])
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="hse-scorecard-{sc["start"]}-{sc["end"]}.csv"'})


# ------------------------------------------------------------------ test a photo
@router.post("/test")
async def test_photo(file: UploadFile = File(...), save: bool = Form(False), _=Depends(current_hr)):
    """Check a photo now and show the result (like a group photo). save=true also keeps it with the group photos,
    so the workers in it are marked present."""
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "Photo too large or empty")

    def work():
        if save:
            pid = jobs.add_photo(data, "upload", ext=Path(file.filename or "x.jpg").suffix, status="checking")
            jobs.check_photo(pid)
            return _photo(store.one("SELECT * FROM photos WHERE id=?", (pid,)), _workers())
        import cv2
        import numpy as np
        raw = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if raw is None:
            raise HTTPException(400, "Not a valid image")
        img = engine.fit(raw)
        workers = _workers()
        people = []
        for i, p in enumerate(engine.analyze(img)):
            w = workers.get(p["worker_id"]) if p["worker_id"] else None
            ppe = {k: p[k] for k in store.ITEMS}
            people.append({"id": -(i + 1), "box": p["box"], "face": p["face"], "worker_id": p["worker_id"],
                           "name": w["name"] if w else None, "employee_id": w["employee_id"] if w else None,
                           "face_score": p["face_score"], "ppe": ppe, "compliant": all(ppe.values()),
                           "missing": [store.ITEM_NAMES[k] for k, v in ppe.items() if not v]})
        return {"id": None, "status": "done", "width": img.shape[1], "height": img.shape[0], "people": people,
                "compliant": bool(people) and all(p["compliant"] for p in people)}
    return await run_in_threadpool(work)


# ------------------------------------------------------------------ HSE WhatsApp
@router.get("/whatsapp")
def wa_status(_=Depends(current_hr)):
    return wa.status()


def _wa(fn):
    try:
        fn()
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    return wa.status()


@router.post("/whatsapp/start")
def wa_start(_=Depends(current_hr)):
    return _wa(wa.start)


@router.post("/whatsapp/stop")
def wa_stop(_=Depends(current_hr)):
    return _wa(wa.stop)


@router.post("/whatsapp/sync")
def wa_sync(_=Depends(current_hr)):
    """Fetch older photos: ask the phone, once more, for the group's photos of the last 90 days."""
    return _wa(wa.request_sync)


@router.post("/whatsapp/unlink")
def wa_unlink(_=Depends(current_hr)):
    return _wa(wa.unlink)


class PowerIn(BaseModel):
    enabled: bool


@router.put("/whatsapp/enabled")
def wa_enabled(body: PowerIn, _=Depends(current_hr)):
    return _wa(lambda: wa.set_enabled(body.enabled))


class GroupIn(BaseModel):
    group: str = Field(..., min_length=1, max_length=120)


@router.put("/whatsapp/group")
def wa_group(body: GroupIn, _=Depends(current_hr)):
    store.set_setting("group", body.group.strip())
    if wa.running():                      # the watcher reads the group name when it starts
        wa.stop()
        wa.start()
    return wa.status()
