"""Background work of the HSE module: checking queued photos one at a time and importing the workers from
user-data/."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from datetime import datetime
from pathlib import Path

from . import engine, store

log = logging.getLogger("netkom.hse.jobs")
REPO = Path(__file__).resolve().parents[2]
USER_DATA = Path(os.getenv("HSE_USER_DATA", REPO / "user-data"))
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
_wake = threading.Event()
_stop = threading.Event()
_jobs = {"workers": {"running": False, "done": 0, "total": 0, "added": 0, "no_face": [], "error": None}}


# ------------------------------------------------------------------ photo queue
def add_photo(data: bytes, source: str, *, msg_id: str | None = None, sender: str = "", caption: str = "",
              names: str = "", group_name: str = "", taken_at: str | None = None, ext: str = ".jpg",
              status: str = "queued") -> int | None:
    """Store a photo and queue it for checking (status "checking": the caller checks it now). None when this
    WhatsApp message was already received."""
    if msg_id and store.one("SELECT id FROM photos WHERE msg_id=?", (msg_id,)):
        return None
    digest = hashlib.sha256(data).hexdigest()[:20]
    name = f"{datetime.now():%Y%m%d}-{digest}{ext.lower() if ext.lower() in IMAGE_EXT else '.jpg'}"
    path = store.photo_path(name)
    if not path.exists():
        path.write_bytes(data)
    pid = store.run("INSERT INTO photos(source, file, msg_id, sender, caption, names, group_name, taken_at, "
                    "received_at, status) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (source, name, msg_id, sender, caption, names or caption, group_name,
                     taken_at or store.now(), store.now(), status))
    if status == "queued":
        _wake.set()
    return pid


def check_photo(photo_id: int) -> None:
    row = store.one("SELECT * FROM photos WHERE id=?", (photo_id,))
    img = engine.load_image(store.photo_path(row["file"]))
    people = engine.analyze(img)
    # Checking again must keep HR's reviews: a reviewed worker keeps their row (and answers) when the new check
    # finds them again (same place in the photo); only the detector's answers are updated.
    old = [r for r in store.q("SELECT * FROM people WHERE photo_id=? AND reviewed_at IS NOT NULL", (photo_id,))]
    keep: dict[int, int] = {}           # new person index -> reviewed row id
    for i, p in sorted(enumerate(people), key=lambda ip: -_area(ip[1]["box"])):
        best = max((r for r in old if r["id"] not in keep.values()),
                   key=lambda r: _iou(p["box"], json.loads(r["box"])), default=None)
        if best is not None and _iou(p["box"], json.loads(best["box"])) >= 0.5:
            keep[i] = best["id"]
    store.run("DELETE FROM people WHERE photo_id=? AND reviewed_at IS NULL", (photo_id,))
    for i, p in enumerate(people):
        vals = (i, json.dumps(p["box"]), json.dumps(p["face"]) if p["face"] else None, p["worker_id"], p["face_score"],
                *(int(p[k]) for k in store.ITEMS))
        if i in keep:
            store.run("UPDATE people SET idx=?, box=?, face=?, worker_id=?, face_score=?, helmet=?, safety_jacket=?, "
                      "blue_shirt=?, safety_shoes=? WHERE id=?", (*vals, keep[i]))
        else:
            store.run("INSERT INTO people(photo_id, idx, box, face, worker_id, face_score, helmet, safety_jacket, "
                      "blue_shirt, safety_shoes) VALUES(?,?,?,?,?,?,?,?,?,?)", (photo_id, *vals))
    # a reviewed worker the new check no longer finds stays too (at the end), so no review is ever lost
    for n, r in enumerate(r for r in old if r["id"] not in keep.values()):
        store.run("UPDATE people SET idx=? WHERE id=?", (len(people) + n, r["id"]))
    store.run("UPDATE photos SET status='done', error=NULL, width=?, height=? WHERE id=?",
              (img.shape[1], img.shape[0], photo_id))


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _iou(a, b) -> float:
    iw = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = iw * ih
    return inter / max(1e-9, _area(a) + _area(b) - inter)


def _loop():
    while not _stop.is_set():
        row = store.one("SELECT id FROM photos WHERE status='queued' ORDER BY id LIMIT 1")
        if row is None:
            _wake.wait(30)
            _wake.clear()
            continue
        try:
            check_photo(row["id"])
        except Exception as exc:   # noqa: BLE001
            log.exception("HSE photo %s failed", row["id"])
            store.run("UPDATE photos SET status='error', error=? WHERE id=?", (str(exc)[:300], row["id"]))


def start() -> None:
    if os.getenv("HSE_WORKER", "true").lower() != "true":
        return
    store.run("UPDATE photos SET status='queued' WHERE status='checking'")
    threading.Thread(target=_loop, name="hse-photos", daemon=True).start()


def stop() -> None:
    _stop.set()
    _wake.set()


def queue_counts() -> dict:
    out = {"queued": 0, "done": 0, "error": 0}
    for r in store.q("SELECT status, count(*) n FROM photos GROUP BY status"):
        out[r["status"]] = r["n"]
    return out


# ------------------------------------------------------------------ workers from user-data/
def import_workers() -> bool:
    job = _jobs["workers"]
    if job["running"]:
        return False
    files = sorted(p for p in USER_DATA.glob("*") if p.suffix.lower() in IMAGE_EXT) if USER_DATA.exists() else []
    job.update(running=True, done=0, total=len(files), added=0, no_face=[], error=None)

    def work():
        try:
            for f in files:
                name, emp = engine.parse_user_file(f)
                try:
                    img = engine.load_image(f)
                    vecs = engine.face_vectors(img)
                    if not vecs:
                        job["no_face"].append(f.name)
                        continue
                    save_worker(name, emp, f.read_bytes(), f.suffix, vecs[0])
                    job["added"] += 1
                except Exception:   # noqa: BLE001
                    job["no_face"].append(f.name)
                finally:
                    job["done"] += 1
        except Exception as exc:   # noqa: BLE001
            job["error"] = str(exc)[:300]
        finally:
            job["running"] = False
    threading.Thread(target=work, name="hse-workers", daemon=True).start()
    return True


def save_worker(name: str, emp: str, photo: bytes, ext: str, vec, phone: str = "", *, add_sample: bool = False,
                worker_id: int | None = None) -> int:
    """Add or update a worker (matched by worker_id, else employee ID). add_sample keeps their other face samples
    (more photos = more reliable recognition); otherwise this photo replaces them."""
    row = (store.one("SELECT id FROM workers WHERE id=?", (worker_id,)) if worker_id else
           store.one("SELECT id FROM workers WHERE employee_id=?", (emp,)) if emp else None)
    fname = f"{emp or hashlib.sha256(photo).hexdigest()[:12]}{ext.lower()}"
    (store.WORKER_PHOTOS / fname).write_bytes(photo)
    if row:
        wid = row["id"]
        store.run("UPDATE workers SET name=?, photo=?, employee_id=coalesce(nullif(?, ''), employee_id), "
                  "phone=coalesce(nullif(?, ''), phone) WHERE id=?", (name, fname, emp, phone, wid))
        if not add_sample:
            store.run("DELETE FROM embeddings WHERE worker_id=?", (wid,))
    else:
        wid = store.run("INSERT INTO workers(name, employee_id, phone, photo, created) VALUES(?,?,?,?,?)",
                        (name, emp or None, phone, fname, store.now()))
    store.run("INSERT INTO embeddings(worker_id, vec) VALUES(?,?)", (wid, vec.astype("float32").tobytes()))
    return wid


def workers_job() -> dict:
    return dict(_jobs["workers"])
