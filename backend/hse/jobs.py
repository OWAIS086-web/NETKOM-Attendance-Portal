"""Background work of the HSE module: checking queued photos one at a time, importing the workers from
user-data/ and the training photos from "train data for PPE/" (with the names written under them in the chat)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

from . import engine, store

log = logging.getLogger("netkom.hse.jobs")
REPO = Path(__file__).resolve().parents[2]
USER_DATA = Path(os.getenv("HSE_USER_DATA", REPO / "user-data"))
TRAIN_DIR = Path(os.getenv("HSE_TRAIN_DIR", REPO / "train data for PPE"))
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
_wake = threading.Event()
_stop = threading.Event()
_jobs = {"workers": {"running": False, "done": 0, "total": 0, "added": 0, "no_face": [], "error": None}}


# ------------------------------------------------------------------ photo queue
def add_photo(data: bytes, source: str, *, msg_id: str | None = None, sender: str = "", caption: str = "",
              names: str = "", group_name: str = "", taken_at: str | None = None, ext: str = ".jpg") -> int | None:
    """Store a photo and queue it for checking. None when this WhatsApp message was already received."""
    if msg_id and store.one("SELECT id FROM photos WHERE msg_id=?", (msg_id,)):
        return None
    digest = hashlib.sha256(data).hexdigest()[:20]
    name = f"{datetime.now():%Y%m%d}-{digest}{ext.lower() if ext.lower() in IMAGE_EXT else '.jpg'}"
    path = store.photo_path(name)
    if not path.exists():
        path.write_bytes(data)
    pid = store.run("INSERT INTO photos(source, file, msg_id, sender, caption, names, group_name, taken_at, "
                    "received_at, status) VALUES(?,?,?,?,?,?,?,?,?, 'queued')",
                    (source, name, msg_id, sender, caption, names or caption, group_name,
                     taken_at or store.now(), store.now()))
    _wake.set()
    return pid


def check_photo(photo_id: int) -> None:
    row = store.one("SELECT * FROM photos WHERE id=?", (photo_id,))
    img = engine.load_image(store.photo_path(row["file"]))
    people = engine.analyze(img)
    store.run("DELETE FROM people WHERE photo_id=?", (photo_id,))
    store.many("INSERT INTO people(photo_id, idx, box, face, worker_id, face_score, helmet, safety_jacket, "
               "blue_shirt, safety_shoes) VALUES(?,?,?,?,?,?,?,?,?,?)",
               [(photo_id, i, json.dumps(p["box"]), json.dumps(p["face"]) if p["face"] else None, p["worker_id"],
                 p["face_score"], *(int(p[k]) for k in store.ITEMS)) for i, p in enumerate(people)])
    store.run("UPDATE photos SET status='done', error=NULL, width=?, height=? WHERE id=?",
              (img.shape[1], img.shape[0], photo_id))


def _loop():
    while not _stop.is_set():
        row = store.one("SELECT id FROM photos WHERE status='queued' ORDER BY source='training', id LIMIT 1")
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


def save_worker(name: str, emp: str, photo: bytes, ext: str, vec, phone: str = "") -> int:
    """Add or update a worker (matched by employee ID) with one face sample."""
    row = store.one("SELECT id FROM workers WHERE employee_id=?", (emp,)) if emp else None
    fname = f"{emp or hashlib.sha256(photo).hexdigest()[:12]}{ext.lower()}"
    (store.WORKER_PHOTOS / fname).write_bytes(photo)
    if row:
        wid = row["id"]
        store.run("UPDATE workers SET name=?, photo=? WHERE id=?", (name, fname, wid))
        store.run("DELETE FROM embeddings WHERE worker_id=?", (wid,))
    else:
        wid = store.run("INSERT INTO workers(name, employee_id, phone, photo, created) VALUES(?,?,?,?,?)",
                        (name, emp or None, phone, fname, store.now()))
    store.run("INSERT INTO embeddings(worker_id, vec) VALUES(?,?)", (wid, vec.astype("float32").tobytes()))
    return wid


def workers_job() -> dict:
    return dict(_jobs["workers"])


# ------------------------------------------------------------------ training photos
_LINE = re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}), (\d{1,2}:\d{2}\s?[AP]M) - ([^:]+): (.*)$")
_ATTACHED = re.compile(r"(IMG-\d{8}-WA\d+\.\w+) \(file attached\)")


def chat_names(chat_file: Path) -> dict[str, dict]:
    """{image file: {"sender", "names", "when"}} from the exported group chat: the names written with or right
    after the photos (same sender, until they post something else)."""
    out: dict[str, dict] = {}
    msgs = []
    for line in chat_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        m = _LINE.match(line)
        if m:
            msgs.append({"when": f"{m.group(1)} {m.group(2)}", "sender": m.group(3).strip(), "text": m.group(4)})
        elif msgs:
            msgs[-1]["text"] += "\n" + line
    pending: list[str] = []
    last_sender = None
    for msg in msgs:
        imgs = _ATTACHED.findall(msg["text"])
        rest = _ATTACHED.sub("", msg["text"]).strip()
        if msg["sender"] != last_sender:
            pending = []
        for img in imgs:
            out[img] = {"sender": msg["sender"], "names": "", "when": msg["when"]}
            pending.append(img)
        if rest and pending and "<Media omitted>" not in rest:
            for img in pending:
                out[img]["names"] = (out[img]["names"] + "\n" + rest).strip()
            if not imgs:
                pending = []
        last_sender = msg["sender"]
    return out


def import_training() -> dict:
    """Queue every photo in the training folder (once)."""
    if not TRAIN_DIR.exists():
        return {"added": 0, "skipped": 0, "error": f"folder not found: {TRAIN_DIR}"}
    chat = next(iter(sorted(TRAIN_DIR.glob("*.txt"))), None)
    info = chat_names(chat) if chat else {}
    added = skipped = 0
    for f in sorted(p for p in TRAIN_DIR.glob("*") if p.suffix.lower() in IMAGE_EXT):
        meta = info.get(f.name, {})
        if add_photo(f.read_bytes(), "training", msg_id=f"train:{f.name}", sender=meta.get("sender", ""),
                     names=meta.get("names", ""), group_name="UAE NETKOM HSE PROGRAM",
                     taken_at=_taken_from_name(f.name), ext=f.suffix) is None:
            skipped += 1
        else:
            added += 1
    return {"added": added, "skipped": skipped}


def _taken_from_name(name: str) -> str | None:
    m = re.search(r"IMG-(\d{4})(\d{2})(\d{2})", name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}T00:00:00" if m else None
