"""Learn the PPE checks from HR's corrections on real site photos.

1. On the Detect page, HR fixes a wrong PPE result (e.g. "blue shirt: no" -> "yes") and saves
   the correction. The photo and the corrected labels are stored under data/ppe_training.
2. "Train" builds one small classifier per PPE item from those examples. Features: the
   colours of the body part (helmet: head, jacket/shirt: torso, shoes: feet) plus a 576-number
   description of the same crop from the PPE detector the portal already uses (no download).
3. 20% of the examples are held back. The learned check is switched on only if it is right
   more often than the current rule on those held-back examples, so training can only help.

Needs at least MIN_EXAMPLES corrections for an item, with both answers (yes and no) present.
The photos are of real workers: delete them (DELETE /api/training/data) when no longer needed.
"""
import json
import logging
import threading
import time
import uuid
from datetime import datetime

import cv2
import numpy as np
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool

from .config import DATA_DIR
from .security import current_hr

log = logging.getLogger("netkom.training")

ITEMS = ("helmet", "safety_jacket", "blue_shirt", "safety_shoes")
REGIONS = {"helmet": (0.0, 0.25, 0.0), "safety_jacket": (0.15, 0.60, 0.0),
           "blue_shirt": (0.15, 0.55, 0.0), "safety_shoes": (0.75, 1.0, 0.15)}   # top, bottom, widen
MIN_EXAMPLES = 30
MIN_PER_CLASS = 8
MIN_GAIN = 0.02            # learned must beat the rule by this much on held-back examples

ROOT = DATA_DIR / "ppe_training"
IMAGES = ROOT / "images"
LABELS = ROOT / "labels.jsonl"
MODEL = ROOT / "model.npz"
REPORT = ROOT / "report.json"
IMAGES.mkdir(parents=True, exist_ok=True)


# ------------------------------------------------------------------ features
def crop(img, box, item):
    H, W = img.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in box]
    top, bottom, widen = REGIONS[item]
    h, w = y2 - y1, x2 - x1
    c = img[int(max(0, y1 + top * h)):int(min(H, y1 + bottom * h)),
            int(max(0, x1 - widen * w)):int(min(W, x2 + widen * w))]
    return c if c.size and min(c.shape[:2]) >= 8 else None


def colour_hist(c) -> np.ndarray:
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [18, 3, 3], [0, 180, 0, 256, 0, 256]).ravel()
    return hist / max(1.0, hist.sum())


def features(ppe, img, box, item) -> np.ndarray | None:
    """Colour histogram + detector embedding of the item's body region (L2-normalised parts)."""
    c = crop(img, box, item)
    if c is None:
        return None
    with ppe.lock:
        emb = ppe.ppe_model.embed(c, imgsz=160, verbose=False)[0].cpu().numpy().astype(np.float32)
    emb /= np.linalg.norm(emb) + 1e-9
    return np.concatenate([colour_hist(c).astype(np.float32) * 4, emb])


# ------------------------------------------------------------------ classifier
def fit_logistic(X, y, lam=1e-2, iters=400, lr=0.2):
    mean, std = X.mean(0), X.std(0) + 1e-6
    Z = (X - mean) / std
    w, b = np.zeros(Z.shape[1]), 0.0
    m_w, v_w, m_b, v_b = np.zeros_like(w), np.zeros_like(w), 0.0, 0.0
    pos = max(1.0, y.sum())
    neg = max(1.0, len(y) - y.sum())
    sw = np.where(y == 1, len(y) / (2 * pos), len(y) / (2 * neg))   # balance yes / no
    for t in range(1, iters + 1):   # Adam
        p = 1 / (1 + np.exp(-(Z @ w + b)))
        g = sw * (p - y)
        gw, gb = Z.T @ g / len(y) + lam * w, g.mean()
        m_w, v_w = 0.9 * m_w + 0.1 * gw, 0.999 * v_w + 0.001 * gw ** 2
        m_b, v_b = 0.9 * m_b + 0.1 * gb, 0.999 * v_b + 0.001 * gb ** 2
        w -= lr * (m_w / (1 - 0.9 ** t)) / (np.sqrt(v_w / (1 - 0.999 ** t)) + 1e-8)
        b -= lr * (m_b / (1 - 0.9 ** t)) / (np.sqrt(v_b / (1 - 0.999 ** t)) + 1e-8)
    return {"mean": mean, "std": std, "w": w, "b": np.float64(b)}


def predict(model, X) -> np.ndarray:
    return 1 / (1 + np.exp(-(((X - model["mean"]) / model["std"]) @ model["w"] + model["b"])))


def split(y, seed=0, frac=0.2):
    """Stratified train / held-back indexes."""
    rng = np.random.default_rng(seed)
    test = []
    for cls in (0, 1):
        idx = np.flatnonzero(y == cls)
        rng.shuffle(idx)
        test += list(idx[:max(1, int(round(len(idx) * frac)))])
    mask = np.zeros(len(y), bool)
    mask[test] = True
    return np.flatnonzero(~mask), np.flatnonzero(mask)


def evaluate_item(X, y, rule):
    """Held-back accuracy of the learned check vs the current rule. rule: the rule's answers."""
    tr, te = split(y)
    model = fit_logistic(X[tr], y[tr])
    learned = float(((predict(model, X[te]) >= 0.5) == y[te]).mean())
    current = float((rule[te] == y[te]).mean())
    return learned, current, len(te)


# ------------------------------------------------------------------ examples
def examples():
    """[(image file, [person dicts])] from labels.jsonl."""
    if not LABELS.exists():
        return []
    out = []
    for line in LABELS.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
            if (IMAGES / rec["image"]).exists():
                out.append(rec)
        except (ValueError, KeyError):
            continue
    return out


def counts():
    c = {k: {"yes": 0, "no": 0} for k in ITEMS}
    for rec in examples():
        for p in rec["people"]:
            for k in ITEMS:
                if k in p["correct"]:
                    c[k]["yes" if p["correct"][k] else "no"] += 1
    return c


def train() -> dict:
    """Build features for every labelled person, evaluate and save. Returns the report."""
    from .pipeline import ppe
    data = {k: ([], [], []) for k in ITEMS}   # X, y, rule answer
    for rec in examples():
        img = cv2.imread(str(IMAGES / rec["image"]))
        if img is None:
            continue
        for p in rec["people"]:
            for k in ITEMS:
                if k not in p["correct"] or k not in p.get("predicted", {}):
                    continue
                f = features(ppe, img, p["box"], k)
                if f is not None:
                    data[k][0].append(f)
                    data[k][1].append(int(bool(p["correct"][k])))
                    data[k][2].append(int(bool(p["predicted"][k])))
    report = {"trained_at": datetime.now().isoformat(timespec="seconds"), "items": {}}
    arrays = {}
    for k, (X, y, rule) in data.items():
        y_arr = np.array(y)
        info = {"examples": len(y), "yes": int(y_arr.sum()) if len(y) else 0, "active": False}
        info["no"] = info["examples"] - info["yes"]
        if len(y) < MIN_EXAMPLES or min(info["yes"], info["no"]) < MIN_PER_CLASS:
            info["note"] = (f"Needs at least {MIN_EXAMPLES} corrected people with at least {MIN_PER_CLASS} "
                            "'yes' and 'no' each")
            report["items"][k] = info
            continue
        X_arr = np.stack(X)
        learned, current, n_test = evaluate_item(X_arr, y_arr, np.array(rule))
        info.update(learned_accuracy=round(learned, 3), rule_accuracy=round(current, 3), held_back=n_test)
        if learned >= current + MIN_GAIN:
            model = fit_logistic(X_arr, y_arr)   # final model on everything
            for name, v in model.items():
                arrays[f"{k}__{name}"] = v
            info["active"] = True
            info["note"] = "Learned check is on: it beat the current rule on held-back photos"
        else:
            info["note"] = "Current rule kept: the learned check was not better on held-back photos"
        report["items"][k] = info
    tmp = ROOT / "model.tmp.npz"
    np.savez(tmp, **arrays)
    tmp.replace(MODEL)
    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


# ------------------------------------------------------------------ use at analysis time
_cache = {"mtime": None, "models": {}}
_cache_lock = threading.Lock()


def active_models() -> dict:
    try:
        mtime = MODEL.stat().st_mtime
    except OSError:
        return {}
    with _cache_lock:
        if mtime != _cache["mtime"]:
            with np.load(MODEL) as z:
                models = {}
                for key in z.files:
                    item, name = key.split("__")
                    models.setdefault(item, {})[name] = z[key]
            _cache.update(mtime=mtime, models=models)
        return _cache["models"]


def apply(ppe, img, people, results) -> None:
    """Replace rule answers with learned ones for items that have an active model."""
    models = active_models()
    if not models:
        return
    for (box, _), res in zip(people, results):
        for item, model in models.items():
            f = features(ppe, img, box, item)
            if f is not None:
                res[item] = bool(predict(model, f[None])[0] >= 0.5)


# ------------------------------------------------------------------ HR endpoints
_labels_lock = threading.Lock()
router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(current_hr)])
_job = {"running": False, "error": None}


@router.post("/feedback")
async def feedback(file: UploadFile = File(...), labels: str = Form(...)):
    """Save a photo with corrected PPE answers. labels: JSON list of
    {"box": [x1,y1,x2,y2], "predicted": {item: bool}, "correct": {item: bool}}."""
    from .pipeline import read_image
    try:
        people = json.loads(labels)
        assert isinstance(people, list) and people
        clean = []
        for p in people:
            box = [float(v) for v in p["box"]]
            assert len(box) == 4 and box[2] > box[0] and box[3] > box[1]
            clean.append({"box": box,
                          "predicted": {k: bool(v) for k, v in p.get("predicted", {}).items() if k in ITEMS},
                          "correct": {k: bool(v) for k, v in p["correct"].items() if k in ITEMS}})
    except (ValueError, KeyError, TypeError, AssertionError):
        raise HTTPException(400, "labels must be a list of {box, predicted, correct}")
    img = await read_image(file)
    name = f"{uuid.uuid4().hex}.jpg"
    cv2.imwrite(str(IMAGES / name), img, [cv2.IMWRITE_JPEG_QUALITY, 92])
    with _labels_lock, open(LABELS, "a", encoding="utf-8") as f:
        f.write(json.dumps({"image": name, "people": clean, "at": datetime.now().isoformat(timespec="seconds"),
                            "size": [img.shape[1], img.shape[0]]}) + "\n")
    return {"saved": len(clean), "counts": counts()}


@router.get("/status")
def status():
    report = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else None
    return {"photos": len(examples()), "counts": counts(), "min_examples": MIN_EXAMPLES,
            "min_per_class": MIN_PER_CLASS, "training": _job["running"], "error": _job["error"], "report": report}


@router.post("/train")
def start_training():
    if _job["running"]:
        raise HTTPException(409, "Training is already running")
    if not examples():
        raise HTTPException(400, "No corrected photos yet")

    def run():
        t = time.time()
        try:
            train()
            log.info("PPE training finished in %.0f s", time.time() - t)
        except Exception as exc:   # noqa: BLE001 - shown in status
            log.exception("PPE training failed")
            _job["error"] = str(exc)
        finally:
            _job["running"] = False

    _job.update(running=True, error=None)
    threading.Thread(target=run, name="ppe-training", daemon=True).start()
    return {"started": True}


@router.get("/photos")
def photos():
    """Every saved training photo with its corrected answers, newest first."""
    return [{"image": r["image"], "at": r.get("at"), "size": r.get("size"),
             "people": [p["correct"] for p in r["people"]]} for r in reversed(examples())]


def _photo_file(name: str):
    f = (IMAGES / name).resolve()
    if f.parent != IMAGES.resolve() or not f.is_file():
        raise HTTPException(404, "Photo not found")
    return f


@router.get("/photos/{name}")
def photo(name: str):
    from fastapi.responses import FileResponse
    return FileResponse(_photo_file(name), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/photos/{name}")
def delete_photo(name: str):
    """Delete one training photo and its answers (train again to update the learned checks)."""
    f = _photo_file(name)
    with _labels_lock:
        lines = LABELS.read_text(encoding="utf-8").splitlines() if LABELS.exists() else []
        keep = []
        for line in lines:
            try:
                if json.loads(line).get("image") == name:
                    continue
            except ValueError:
                pass
            keep.append(line)
        tmp = LABELS.with_suffix(".tmp")
        tmp.write_text("".join(k + "\n" for k in keep), encoding="utf-8")
        tmp.replace(LABELS)
        f.unlink(missing_ok=True)
    return {"ok": True, "photos": len(examples()), "counts": counts()}


@router.delete("/data")
async def delete_data():
    """Delete every stored training photo, label and learned model (the rules are used again)."""
    def wipe():
        for f in list(IMAGES.glob("*")) + [LABELS, MODEL, REPORT]:
            f.unlink(missing_ok=True)
    await run_in_threadpool(wipe)
    with _cache_lock:
        _cache.update(mtime=None, models={})
    return {"ok": True}
