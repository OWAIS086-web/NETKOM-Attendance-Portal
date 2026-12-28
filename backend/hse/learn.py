"""HSE AI learns from your corrections on the Review page.

For each PPE item, the people you reviewed are examples (your answer = the truth). Training fits one small
classifier per item on the body region (same features as the portal's training, but HSE's own examples and its
own model file). 20% of the examples are held back; a learned check is used only when it beats the detectors on
those, so training can only make HSE better.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime

import numpy as np

from app import training as base
from app.pipeline import ppe

from . import store

log = logging.getLogger("netkom.hse.learn")
MODEL = store.ROOT / "model.npz"
REPORT = store.ROOT / "report.json"
MIN_EXAMPLES = 30
MIN_PER_CLASS = 8
MIN_GAIN = 0.02
_models: dict | None = None
_lock = threading.Lock()
_state = {"running": False, "error": None}


def _load() -> dict:
    global _models
    if _models is None:
        _models = {}
        if MODEL.exists():
            data = np.load(MODEL, allow_pickle=True)
            for item in store.ITEMS:
                if f"{item}_w" in data:
                    _models[item] = {k: data[f"{item}_{k}"] for k in ("mean", "std", "w", "b")}
    return _models


def apply(img, people, results) -> None:
    """Replace a detector answer with the learned one for the items that passed training."""
    models = _load()
    if not models:
        return
    for i, (box, _) in enumerate(people):
        for item, m in models.items():
            x = base.features(ppe, img, box, item)
            if x is not None:
                results[i][item] = bool(base.predict(m, x[None])[0] >= 0.5)


def counts() -> dict:
    out = {}
    for item in store.ITEMS:
        r = store.one(f"SELECT sum(l_{item}=1) y, sum(l_{item}=0) n FROM people WHERE reviewed_at IS NOT NULL "
                      "AND not_a_person=0")
        out[item] = {"yes": r["y"] or 0, "no": r["n"] or 0}
    return out


def status() -> dict:
    report = json.loads(REPORT.read_text(encoding="utf-8")) if REPORT.exists() else None
    return {"running": _state["running"], "error": _state["error"], "examples": counts(), "report": report,
            "min_examples": MIN_EXAMPLES, "min_per_class": MIN_PER_CLASS}


def train() -> dict:
    """Build the learned checks from the reviewed people. Runs in the background (start())."""
    from . import engine
    rows = store.q("SELECT p.*, ph.file FROM people p JOIN photos ph ON ph.id = p.photo_id "
                   "WHERE p.reviewed_at IS NOT NULL AND p.not_a_person = 0 ORDER BY ph.id")
    feats = {k: [] for k in store.ITEMS}
    images = {}
    for r in rows:
        if r["file"] not in images:
            try:
                images = {r["file"]: engine.load_image(store.photo_path(r["file"]))}
            except Exception:   # noqa: BLE001
                continue
        img = images[r["file"]]
        box = json.loads(r["box"])
        for item in store.ITEMS:
            truth = r[f"l_{item}"]
            if truth is None:
                continue
            x = base.features(ppe, img, box, item)
            if x is not None:
                feats[item].append((x, int(truth), int(bool(r[item]))))
    report, keep = {"trained_at": datetime.now().isoformat(timespec="seconds"), "items": {}}, {}
    for item, ex in feats.items():
        y = np.array([e[1] for e in ex])
        info = {"examples": len(ex), "yes": int(y.sum()) if len(ex) else 0, "no": int(len(y) - y.sum()) if len(ex) else 0,
                "used": False}
        if len(ex) >= MIN_EXAMPLES and min(info["yes"], info["no"]) >= MIN_PER_CLASS:
            X, rule = np.stack([e[0] for e in ex]), np.array([e[2] for e in ex])
            learned, current, n_test = base.evaluate_item(X, y, rule)
            info.update(learned_accuracy=round(learned, 3), detector_accuracy=round(current, 3), held_back=n_test)
            if learned >= current + MIN_GAIN:
                keep[item] = base.fit_logistic(X, y)
                info["used"] = True
        else:
            info["note"] = f"needs {MIN_EXAMPLES} reviewed, at least {MIN_PER_CLASS} yes and {MIN_PER_CLASS} no"
        report["items"][item] = info
    arrays = {f"{item}_{k}": np.asarray(v) for item, m in keep.items() for k, v in m.items()}
    if arrays:
        np.savez(MODEL, **arrays)
    else:
        MODEL.unlink(missing_ok=True)
    REPORT.write_text(json.dumps(report, indent=1), encoding="utf-8")
    global _models
    _models = None
    return report


def start() -> bool:
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, error=None)

    def job():
        try:
            train()
        except Exception as exc:   # noqa: BLE001
            log.exception("HSE training failed")
            _state["error"] = str(exc)[:300]
        finally:
            _state["running"] = False
    threading.Thread(target=job, name="hse-train", daemon=True).start()
    return True
