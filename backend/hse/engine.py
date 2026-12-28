"""Who is in an HSE photo and which PPE each worker wears.

Faces: the same pretrained YuNet + SFace models as the portal, matched against HSE's own workers (hse.db).
PPE: the portal's pretrained detectors without its learned corrections, then HSE's own learned checks (learn.py).
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

import cv2
import numpy as np

from app.face_service import COSINE_THRESHOLD
from app.pipeline import _body_from_face, _drop_duplicates, faces, ppe

from . import learn, store

MAX_SIDE = 1600
_cache_lock = threading.Lock()
_cache = {"ver": None, "M": np.zeros((0, 128), np.float32), "ids": np.zeros(0, np.int64)}


def load_image(path: Path):
    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not an image")
    h, w = img.shape[:2]
    s = MAX_SIDE / max(h, w)
    if s < 1:
        img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
    return img


# ------------------------------------------------------------------ workers' faces
def face_vectors(img) -> list[np.ndarray]:
    """One embedding per face, biggest face first."""
    found = sorted(faces.detect(img), key=lambda f: -float(f[2]) * float(f[3]))
    return [faces.embed(img, f) for f in found]


def _matrix():
    ver = tuple(store.one("SELECT count(*), max(id), sum(id) FROM embeddings"))
    with _cache_lock:
        if ver != _cache["ver"]:
            rows = store.q("SELECT worker_id, vec FROM embeddings ORDER BY worker_id")
            if rows:
                M = np.stack([np.frombuffer(r["vec"], np.float32) for r in rows])
                M = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)
                ids = np.array([r["worker_id"] for r in rows], np.int64)
            else:
                M, ids = np.zeros((0, 128), np.float32), np.zeros(0, np.int64)
            _cache.update(ver=ver, M=M, ids=ids)
        return _cache["M"], _cache["ids"]


def match(vecs: list[np.ndarray]) -> list[tuple[int | None, float]]:
    """One-to-one: a worker is given to at most one face in the photo (the best one)."""
    M, ids = _matrix()
    if not vecs:
        return []
    if not len(ids):
        return [(None, -1.0)] * len(vecs)
    V = np.stack(vecs)
    V = V / (np.linalg.norm(V, axis=1, keepdims=True) + 1e-9)
    S = V @ M.T
    workers = np.unique(ids)
    best = np.stack([S[:, ids == w].max(axis=1) for w in workers], axis=1)
    out = [(None, float(best[i].max())) for i in range(len(vecs))]
    used_f, used_w = set(), set()
    for score, i, j in sorted(((best[i, j], i, j) for i in range(len(vecs)) for j in range(len(workers))
                               if best[i, j] >= COSINE_THRESHOLD), reverse=True):
        if i in used_f or j in used_w:
            continue
        out[i] = (int(workers[j]), float(score))
        used_f.add(i)
        used_w.add(j)
    return out


_NAME_FILE = re.compile(r"^(?P<name>.+?)[-_ ]+(?P<id>\d{5,})$")


def parse_user_file(path: Path) -> tuple[str, str]:
    """ "Aamir_Shehzad-20023058796914.jpg" -> ("Aamir Shehzad", "20023058796914")."""
    m = _NAME_FILE.match(path.stem)
    if not m:
        return path.stem.replace("_", " ").strip(), ""
    return m.group("name").replace("_", " ").strip(), m.group("id")


# ------------------------------------------------------------------ one photo
def analyze(img) -> list[dict]:
    """[{box, face, worker_id, face_score, helmet, safety_jacket, blue_shirt, safety_shoes}] per worker."""
    H, W = img.shape[:2]
    found = faces.detect(img)
    ids = match([faces.embed(img, f) for f in found])
    people = ppe.persons(img)
    pairs = []
    for fi, f in enumerate(found):          # face <-> body, as on the portal's Detect page
        fx, fy, fw, fh = [float(v) for v in f[:4]]
        fcx, fcy = fx + fw / 2, fy + fh / 2
        for pi, (box, _) in enumerate(people):
            bw, bh = box[2] - box[0], box[3] - box[1]
            if box[0] - 0.25 * fw <= fcx <= box[2] + 0.25 * fw and box[1] - 1.2 * fh <= fcy <= box[1] + 0.5 * bh:
                pairs.append((abs(fcx - (box[0] + box[2]) / 2) / max(bw, 1)
                              + abs(fy + fh - box[1]) / max(bh, 1) * 0.5 + 0.05 * pi, fi, pi))
    face_of, body_of = {}, {}
    for _, fi, pi in sorted(pairs):
        if pi not in face_of and fi not in body_of:
            face_of[pi], body_of[fi] = fi, pi
    for pi, fi in face_of.items():
        fx, fy, fw, fh = [float(v) for v in found[fi][:4]]
        box, mask = people[pi]
        people[pi] = ([min(box[0], fx), max(0.0, min(box[1], fy - 0.25 * fh)), max(box[2], fx + fw), box[3]], mask)
    people, face_of = _drop_duplicates(people, face_of)
    body_of = {fi: pi for pi, fi in face_of.items()}
    for fi, f in enumerate(found):
        if fi not in body_of:
            people.append(_body_from_face(f, W, H))
            face_of[len(people) - 1] = fi
    heights = {pi: float(found[fi][3]) for pi, fi in face_of.items()}
    checks = ppe.analyze(img, people, heights, learned=False)
    learn.apply(img, people, checks)
    out = []
    for pi, (box, _) in enumerate(people):
        fi = face_of.get(pi)
        f = found[fi] if fi is not None else None
        wid, score = ids[fi] if fi is not None else (None, None)
        out.append({"box": [round(float(v), 1) for v in box],
                    "face": None if f is None else [float(f[0]), float(f[1]), float(f[0] + f[2]), float(f[1] + f[3])],
                    "worker_id": wid, "face_score": None if score is None else round(score, 3),
                    **{k: bool(checks[pi].get(k)) for k in store.ITEMS}})
    return out
