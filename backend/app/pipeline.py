"""Image -> list of people with identity and PPE, correct for several people per image."""
import cv2
import numpy as np
from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from . import rules
from .config import MAX_IMAGE_BYTES, MAX_SIDE
from .db import Person
from .face_service import FaceService
from .ppe_service import PPEService

faces = FaceService()
ppe = PPEService()


async def read_image(file: UploadFile):
    return decode_image(await file.read())


def decode_image(data: bytes):
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "Image too large")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(400, "Not a valid image")
    h, w = img.shape[:2]
    scale = MAX_SIDE / max(h, w)
    if scale < 1:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return img


def _body_from_face(f, W, H):
    x, y, w, h = [float(v) for v in f[:4]]
    cx = x + w / 2
    box = [max(0, cx - 1.7 * w), max(0, y - 0.5 * h), min(W - 1, cx + 1.7 * w), min(H - 1, y + 7.5 * h)]
    mask = np.zeros((H, W), np.uint8)
    mask[int(box[1]):int(box[3]), int(box[0]):int(box[2])] = 1
    return box, mask


def _overlap_of(a, b):
    """Fraction of box a covered by box b."""
    iw = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
    return iw * ih / area


def _drop_duplicates(people, face_of):
    """The person detector sometimes splits one person into several partial boxes.
    Drop a faceless box that is mostly inside a person who has a face (>=40%), or
    inside a higher-confidence faceless box (>=60%). Boxes with a face are always kept."""
    people = list(people)
    keep = []
    for pi, (box, mask) in enumerate(people):
        if pi in face_of:
            keep.append(pi)
            continue
        owner = max(face_of, key=lambda q: _overlap_of(box, people[q][0]), default=None)
        if owner is not None and _overlap_of(box, people[owner][0]) >= 0.4:
            ob, om = people[owner]   # same person: merge the extra part into it
            people[owner] = ([min(ob[0], box[0]), ob[1], max(ob[2], box[2]), max(ob[3], box[3])], om | mask)
            continue
        if not any(_overlap_of(box, people[q][0]) >= 0.6 for q in keep if q not in face_of):
            keep.append(pi)
    new_index = {old: new for new, old in enumerate(keep)}
    return [people[i] for i in keep], {new_index[p]: f for p, f in face_of.items()}


def identify(img, db: Session) -> dict:
    """Faces only (who is in the image), without the PPE check: about 0.3 s instead of ~7 s.
    Same "faces" entries as analyze(), "people" left empty."""
    H, W = img.shape[:2]
    found = faces.detect(img)
    ids = faces.identify_many(db, [faces.embed(img, f) for f in found])
    out = []
    for fi, f in enumerate(found):
        pid, name, score = ids[fi]
        out.append({"face": [float(f[0]), float(f[1]), float(f[0] + f[2]), float(f[1] + f[3])],
                    "person_id": pid, "name": name or "Unknown", "known": pid is not None,
                    "score": round(score, 3), "person": None})
    return {"width": W, "height": H, "faces": out, "people": []}


def analyze(img, db: Session):
    H, W = img.shape[:2]
    found = faces.detect(img)
    ids = faces.identify_many(db, [faces.embed(img, f) for f in found])

    people = ppe.persons(img)                        # [(box, mask)], highest confidence first
    # One-to-one face <-> body matching. The face must be near the top of the body box;
    # it may sit slightly above it, because dark clothes / seated poses often give a
    # body box that starts at the shoulders.
    pairs = []
    for fi, f in enumerate(found):
        fx, fy, fw, fh = [float(v) for v in f[:4]]
        fcx, fcy = fx + fw / 2, fy + fh / 2
        for pi, (box, _) in enumerate(people):
            bw, bh = box[2] - box[0], box[3] - box[1]
            if box[0] - 0.25 * fw <= fcx <= box[2] + 0.25 * fw and box[1] - 1.2 * fh <= fcy <= box[1] + 0.5 * bh:
                cost = (abs(fcx - (box[0] + box[2]) / 2) / max(bw, 1)
                        + abs(fy + fh - box[1]) / max(bh, 1) * 0.5 + 0.05 * pi)
                pairs.append((cost, fi, pi))
    face_of, body_of = {}, {}
    for _, fi, pi in sorted(pairs):
        if pi not in face_of and fi not in body_of:
            face_of[pi], body_of[fi] = fi, pi
    # Grow each matched body box so it includes its head.
    for pi, fi in face_of.items():
        fx, fy, fw, fh = [float(v) for v in found[fi][:4]]
        box, mask = people[pi]
        people[pi] = ([min(box[0], fx), max(0.0, min(box[1], fy - 0.25 * fh)),
                       max(box[2], fx + fw), box[3]], mask)
    people, face_of = _drop_duplicates(people, face_of)
    body_of = {fi: pi for pi, fi in face_of.items()}
    estimated = set()
    for fi, f in enumerate(found):              # face without a detected body: estimate one
        if fi not in body_of:
            people.append(_body_from_face(f, W, H))
            pi = len(people) - 1
            face_of[pi], body_of[fi] = fi, pi
            estimated.add(pi)

    face_heights = {pi: float(found[fi][3]) for pi, fi in face_of.items()}
    base = rules.defaults(db)
    # Gear is checked only when an item is required (never for attendance now: HSE AI checks gear), which also
    # saves the ~7 s gear check on every attendance photo.
    checks = (ppe.analyze(img, people, face_heights) if rules.PPE_IN_ATTENDANCE and base["ppe_required"]
              else [{} for _ in people])
    out_people, out_faces = [], []
    for fi, f in enumerate(found):
        pid, name, score = ids[fi]
        out_faces.append({"face": [float(f[0]), float(f[1]), float(f[0] + f[2]), float(f[1] + f[3])],
                          "person_id": pid, "name": name or "Unknown", "known": pid is not None,
                          "score": round(score, 3), "person": body_of[fi]})
    for pi, (box, _) in enumerate(people):
        fi = face_of.get(pi)
        pid, name = (ids[fi][0], ids[fi][1]) if fi is not None else (None, None)
        rule = rules.for_person(db, db.get(Person, pid) if pid is not None else None, base)
        required = rule["ppe_required"]
        out_people.append({"box": box, "ppe": checks[pi], "person_id": pid,
                           "name": name or ("Unknown" if fi is not None else None),
                           "known": pid is not None, "face": fi,
                           "estimated": pi in estimated, "ppe_required": required,
                           "compliant": all(checks[pi].get(k) for k in required)})
    return {"width": W, "height": H, "faces": out_faces, "people": out_people}
