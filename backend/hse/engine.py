"""Who is in an HSE photo and which PPE each worker wears.

Faces: the same pretrained YuNet + SFace models as the portal, matched against HSE's own workers (hse.db).
PPE: the portal's pretrained detectors (without the portal's learned corrections), with HSE's own blue-shirt collar
check and shoes rule.
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

import cv2
import numpy as np

from app.face_service import COSINE_THRESHOLD
from app.ppe_service import NO_SHOES_STRONG, shoes_ok
from app.pipeline import _body_from_face, _drop_duplicates, faces, ppe

from . import store

MAX_SIDE = 1600
# A blue shirt worn under the vest often shows only at the collar, right under the chin. Share of bright blue
# pixels there that counts as a blue shirt (measured on HR's reviews: 0-1.6% without, 5-67% with).
COLLAR_MIN_BLUE = 0.03


def hse_shoes(shoes: float, no_shoes: float, feet_visible: bool, skin: float) -> bool:
    """Safety shoes, as HR reviews them: the feet must be in the photo (a close-up without feet = "no"), and then
    they count unless the detector is sure there are none. The portal's skin-colour fallback is not used: on sandy
    sites tan / beige safety shoes and the sand look like skin (it wrongly failed 96 of 411 reviewed workers)."""
    if shoes_ok(shoes, no_shoes):
        return True
    return feet_visible and no_shoes < NO_SHOES_STRONG
_cache_lock = threading.Lock()
_cache = {"ver": None, "M": np.zeros((0, 128), np.float32), "ids": np.zeros(0, np.int64)}


def load_image(path: Path):
    img = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("not an image")
    return fit(img)


def fit(img):
    """Same size as stored photos are checked at (the longest side at most MAX_SIDE)."""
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


def collar_blue(img, face) -> float:
    """Share of bright blue just under the face (collar and top of the shirt). Navy and dark shadows don't count."""
    fx, fy, fw, fh = [float(v) for v in face[:4]]
    x1, x2 = int(max(0, fx - 0.25 * fw)), int(min(img.shape[1], fx + 1.25 * fw))
    y1, y2 = int(max(0, fy + 1.05 * fh)), int(min(img.shape[0], fy + 1.9 * fh))
    crop = img[y1:y2, x1:x2]
    if crop.size == 0:
        return 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    H, S, V = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return float(((H >= 85) & (H <= 130) & (S >= 70) & (V >= 80)).mean())


# ------------------------------------------------------------------ one photo
PART_INSIDE = 0.5      # a body without a face that lies this much inside another person's box is part of that person
PART_HEIGHT = 0.55     # ... or shorter than this share of a typical person in the photo: not a whole person


def complete_people(people, face_of, H):
    """Keep only whole people. A body with a face is always kept. A body without a face (someone turned away) is kept
    only when it is about as tall as the people in the photo and not inside someone else's box: a harness tag, a bag,
    an arm or half a body at the edge are not counted as workers."""
    def inside(a, b):           # share of a's area that lies inside b
        ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
        iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        return ix * iy / max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    tall = sorted(people[pi][0][3] - people[pi][0][1] for pi in face_of)
    ref = tall[len(tall) // 2] if tall else 0.45 * H          # a typical person's height in this photo
    keep = []
    for pi, (box, _) in enumerate(people):
        if pi not in face_of:
            if box[3] - box[1] < PART_HEIGHT * ref:
                continue
            if any(inside(box, people[q][0]) >= PART_INSIDE for q in range(len(people)) if q != pi
                   and (q in face_of or (people[q][0][3] - people[q][0][1]) > (box[3] - box[1]))):
                continue
        keep.append(pi)
    new = {old: i for i, old in enumerate(keep)}
    return [people[i] for i in keep], {new[p]: f for p, f in face_of.items()}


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
    people, face_of = complete_people(people, face_of, H)
    body_of = {fi: pi for pi, fi in face_of.items()}
    for fi, f in enumerate(found):
        if fi not in body_of:
            people.append(_body_from_face(f, W, H))
            face_of[len(people) - 1] = fi
    heights = {pi: float(found[fi][3]) for pi, fi in face_of.items()}
    checks = ppe.analyze(img, people, heights, learned=False, decide=hse_shoes)
    for pi, fi in face_of.items():
        if not checks[pi]["blue_shirt"] and collar_blue(img, found[fi]) >= COLLAR_MIN_BLUE:
            checks[pi]["blue_shirt"] = True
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
