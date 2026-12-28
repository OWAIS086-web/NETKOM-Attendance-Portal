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

from . import engine, jobs, learn, store, wa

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
                "known": sum(1 for p in people if p["worker_id"])}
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
def photos(day: str | None = None, source: str = "live", status: str | None = None, only: str | None = None,
           page: int = 1, _=Depends(current_hr)):
    """source: live (WhatsApp + uploads) | training | all. only: problems (someone not compliant)."""
    where, args = [], []
    if source == "live":
        where.append("source != 'training'")
    elif source == "training":
        where.append("source = 'training'")
    if day:
        where.append("date(taken_at) = ?")
        args.append(day)
    if status:
        where.append("status = ?")
        args.append(status)
    sql = "SELECT * FROM photos" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY taken_at DESC, id DESC"
    rows = store.q(sql, args)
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


# ------------------------------------------------------------------ review (your corrections)
class LabelIn(BaseModel):
    helmet: bool
    safety_jacket: bool
    blue_shirt: bool
    safety_shoes: bool
    worker_id: int | None = None
    not_a_person: bool = False


@router.get("/review")
def review(source: str = "all", todo: bool = True, _=Depends(current_hr)):
    """Photos with people to review (not reviewed yet first)."""
    where = ["ph.status = 'done'"]
    if source == "training":
        where.append("ph.source = 'training'")
    elif source == "live":
        where.append("ph.source != 'training'")
    if todo:
        where.append("EXISTS (SELECT 1 FROM people p WHERE p.photo_id = ph.id AND p.reviewed_at IS NULL)")
    rows = store.q("SELECT ph.* FROM photos ph WHERE " + " AND ".join(where) + " ORDER BY ph.id LIMIT 40")
    workers = _workers()
    left = store.one("SELECT count(*) n FROM people p JOIN photos ph ON ph.id = p.photo_id WHERE ph.status='done' "
                     "AND p.reviewed_at IS NULL")["n"]
    done = store.one("SELECT count(*) n FROM people WHERE reviewed_at IS NOT NULL")["n"]
    return {"items": [_photo(r, workers) for r in rows], "left": left, "reviewed": done}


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
        "JOIN photos ph ON ph.id = p.photo_id WHERE coalesce(l_worker_id, worker_id) IS NOT NULL GROUP BY wid")}
    out = []
    for w in store.q("SELECT * FROM workers ORDER BY name"):
        s = seen.get(w["id"])
        out.append({"id": w["id"], "name": w["name"], "employee_id": w["employee_id"], "phone": w["phone"],
                    "photos": s["n"] if s else 0, "last_seen": s["last"] if s else None})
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


@router.post("/workers")
async def add_worker(name: str = Form(..., max_length=100), employee_id: str = Form("", max_length=30),
                     phone: str = Form("", max_length=20), file: UploadFile = File(...), _=Depends(current_hr)):
    data = await file.read()
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "photo too large or empty")

    def work():
        import cv2
        import numpy as np
        img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise HTTPException(400, "not an image")
        vecs = engine.face_vectors(img)
        if not vecs:
            raise HTTPException(422, "no face found in the photo")
        return jobs.save_worker(name.strip(), employee_id.strip(), data, Path(file.filename or "x.jpg").suffix,
                                vecs[0], phone.strip())
    return {"id": await run_in_threadpool(work)}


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


# ------------------------------------------------------------------ training
@router.get("/training")
def training_status(_=Depends(current_hr)):
    total = store.one("SELECT count(*) n FROM photos WHERE source='training'")["n"]
    by = {r["status"]: r["n"] for r in store.q("SELECT status, count(*) n FROM photos WHERE source='training' "
                                               "GROUP BY status")}
    return {**learn.status(), "folder": str(jobs.TRAIN_DIR), "photos": total, "by_status": by,
            "folder_files": len([p for p in jobs.TRAIN_DIR.glob("*") if p.suffix.lower() in jobs.IMAGE_EXT])
            if jobs.TRAIN_DIR.exists() else 0}


@router.post("/training/import")
def training_import(_=Depends(current_hr)):
    return jobs.import_training()


@router.post("/training/train")
def training_train(_=Depends(current_hr)):
    if not learn.start():
        raise HTTPException(409, "training is already running")
    return {"ok": True}


@router.post("/training/recheck")
def training_recheck(_=Depends(current_hr)):
    """Check every photo again with the newest learned checks (reviews are kept)."""
    store.run("UPDATE photos SET status='queued' WHERE status IN ('done', 'error')")
    jobs._wake.set()
    return {"ok": True}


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
