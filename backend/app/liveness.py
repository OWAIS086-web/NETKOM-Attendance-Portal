"""Liveness from a short selfie video: the person turns their head side to side, as many
times as the bot asked (a random 2, 3 or 4), and the face stays the same person.

Head turn is measured as depth, not as a 2D shape. The two eyes and two mouth corners lie
roughly on one plane and the nose sticks out of it. Between the reference (most frontal)
frame and every other frame, the exact plane-to-plane mapping (a homography) is fitted on
those four points and used to predict where the nose would be if it were on that plane:
  * a photo, a screen or a printout is flat, so the prediction is right whatever way it is
    tilted, rotated, moved or zoomed: no turn is ever seen;
  * a real head turning makes the nose move off the prediction (parallax), by about
    0.3-0.4 x sin(angle) eye-distances: ~0.15-0.2 at 30 degrees, more at 45.
That parallax counts the turns. Landmarks alone are not proof of depth, though: the landmark
model was trained on real faces and "imagines" a 3D nose on a steeply tilted photo. So depth
is also checked on the pixels themselves: ~300 texture points on the face are tracked
through the video; after removing the best single-plane motion, the texture around the nose
must move differently from the texture at the edge of the face, in step with the head turns.
A flat picture moves as one plane, so it gives ~0; a real head does not.

Tested (scratch scripts, not in the repo) on employee photos made into videos: still,
moved, zoomed, spun, and tilted up to 60 degrees in 3D like a held-up printout, versus
the same photos wrapped on a 3D head shape and turned. Real phone videos must still be tried:
run `python -m app.liveness video.mp4 <turns>` on a few and adjust the LIVENESS_* settings.

The number of turns is counted, not their direction, because some phones mirror front-camera
videos and others do not.

Limits (said plainly): a video recording of the real person turning their head the same
number of times can pass; the random turn count and the bot's message age limit make that
much harder, not impossible. A 3D mask would also pass.
"""
import os
import tempfile
from pathlib import Path

import cv2
import numpy as np

YAW_TURN = float(os.getenv("LIVENESS_YAW", "0.12"))        # nose parallax, in eye-distances
YAW_CENTRE = float(os.getenv("LIVENESS_YAW_CENTRE", "0.06"))
DEPTH_MIN = float(os.getenv("LIVENESS_DEPTH", "0.06"))     # nose texture off the face plane, eye-distances
DEPTH_AGREEMENT = float(os.getenv("LIVENESS_DEPTH_AGREEMENT", "0.5"))   # correlation with the landmark turns
MAX_VIDEO_BYTES = int(os.getenv("MAX_VIDEO_MB", "20")) * 1024 * 1024
MAX_SECONDS = float(os.getenv("MAX_VIDEO_SECONDS", "20"))
TRACK_FPS = 16                # frames kept (small) for texture tracking
DETECT_EVERY = 2              # face landmarks on every 2nd kept frame (~8 per second)
SMALL_SIDE = 640
MIN_FACE_FRACTION = 0.7       # face found in at least this share of checked frames
SAME_PERSON = 0.40            # SFace cosine between near-frontal frames
# A head turns left/right; it hardly rolls like a clock hand. Fast roll = a picture being spun
# (which also defeats texture tracking), so it is refused before the depth check.
# Measured on smoothed angles over half-second windows: the eye landmarks jitter by several
# degrees from frame to frame while a real head is turned (glasses, motion blur), but a spun
# picture keeps rotating.
ROLL_WINDOW_S = 0.5
EXACT_TURNS = os.getenv("LIVENESS_EXACT_TURNS", "false").lower() in ("1", "true", "yes")
# Without a head turn the photo check has nothing to measure. By default such a video is still
# accepted (one face, same person, not a rotating picture) and marked "no_turn" so HR can look
# at the saved video; if the head moved a fair amount the photo check still runs.
# LIVENESS_REQUIRE_TURN=true refuses videos without a turn instead.
REQUIRE_TURN = os.getenv("LIVENESS_REQUIRE_TURN", "false").lower() in ("1", "true", "yes")
MAX_ROLL_SPEED = float(os.getenv("LIVENESS_MAX_ROLL_SPEED", "90"))   # degrees per second
MAX_ROLL_RANGE = float(os.getenv("LIVENESS_MAX_ROLL_RANGE", "40"))   # degrees
# Off by default (the videos show employees' faces). Set e.g. LIVENESS_KEEP_FAILED=data/liveness_failed
# to keep refused videos for checking the thresholds with `python -m app.liveness <file> <turns>`.
KEEP_FAILED_DIR = os.getenv("LIVENESS_KEEP_FAILED", "")
ROTATIONS = (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE)

REASONS = {
    "unreadable": "The video could not be read.",
    "too_long": "The video is too long.",
    "no_face": "No face was found in the video.",
    "multiple_faces": "More than one face is in the video.",
    "face_lost": "The face was not visible for most of the video.",
    "no_head_turn": "No head turn was seen.",
    "wrong_turns": "The number of head turns did not match.",
    "different_person": "The face changed during the video.",
    "flat_image": "It looks like a photo or a screen, not a live face.",
    "low_detail": "The video is too dark or blurry.",
    "unsteady": "The picture was rotating. Hold the phone upright and turn only your head.",
}


def is_video(data: bytes) -> bool:
    """MP4 / MOV / 3GP (ftyp box) or WebM / MKV."""
    return data[4:8] == b"ftyp" or data[:4] == b"\x1aE\xdf\xa3"


# ------------------------------------------------------------------ geometry
def yaw_of(face) -> float:
    """Simple 2D head-turn ratio along the eye line (used only to pick the frontal frame)."""
    r, left, nose = landmarks(face)[0], landmarks(face)[1], landmarks(face)[2]
    axis = left - r
    eyes = max(1.0, float(np.linalg.norm(axis)))
    return float(np.dot(nose - (r + left) / 2, axis / eyes)) / eyes


def landmarks(face) -> np.ndarray:
    """right eye, left eye, nose, right mouth corner, left mouth corner (YuNet order)."""
    return np.float32(face[4:14]).reshape(5, 2)


PLANE = [0, 1, 3, 4]   # eyes and mouth corners


def parallax(ref: np.ndarray, cur: np.ndarray) -> float:
    """How far the nose is off the face plane in `cur`, relative to `ref` (signed, along
    the eye line, in eye-distances)."""
    try:
        H = cv2.getPerspectiveTransform(ref[PLANE], cur[PLANE])
    except cv2.error:
        return 0.0
    pred = cv2.perspectiveTransform(ref[2].reshape(1, 1, 2), H)[0, 0]
    axis = cur[1] - cur[0]
    eyes = max(1.0, float(np.linalg.norm(axis)))
    return float(np.dot(cur[2] - pred, axis / eyes)) / eyes


def roll_of(face) -> float:
    """Angle of the eye line, in degrees."""
    r, left = landmarks(face)[0], landmarks(face)[1]
    return float(np.degrees(np.arctan2(left[1] - r[1], left[0] - r[0])))


def roll_motion(rolls_deg, times) -> tuple[float, float]:
    """(sustained roll speed in deg/s, roll range in deg) from per-frame eye-line angles."""
    r = np.degrees(np.unwrap(np.radians(np.asarray(rolls_deg, float))))
    t = np.asarray(times, float)
    if len(r) < 2:
        return 0.0, 0.0
    k = 2   # median of 5 neighbours removes single-frame landmark jumps
    padded = np.pad(r, k, mode="edge")
    r = np.array([np.median(padded[i:i + 2 * k + 1]) for i in range(len(r))])
    speed = 0.0
    for i in range(len(r)):
        j = int(np.searchsorted(t, t[i] + ROLL_WINDOW_S))
        if j < len(r):
            speed = max(speed, abs(r[j] - r[i]) / max(t[j] - t[i], 1e-3))
    if speed == 0.0 and t[-1] > t[0]:   # video shorter than one window
        speed = abs(r[-1] - r[0]) / (t[-1] - t[0])
    return float(speed), float(r.max() - r.min())


def count_turns(yaws: list[float], turn=YAW_TURN, centre=YAW_CENTRE, base: float | None = None) -> int:
    """Alternating side-to-side turns. The centre is `base` (default: the median pose); a side
    counts once the value is `turn` away from it, and the next side must be the opposite one
    (hysteresis keeps small wobbles from counting)."""
    if not yaws:
        return 0
    base = float(np.median(yaws)) if base is None else base
    sides, current = [], 0
    for y in yaws:
        d = y - base
        if abs(d) >= turn:
            s = 1 if d > 0 else -1
            if s != current:
                current = s
                if not sides or sides[-1] != s:
                    sides.append(s)
        elif abs(d) <= centre:
            current = 0
    return len(sides)


def _track_points(grays, start, stop, step, pts):
    """Lucas-Kanade from frame `start` towards `stop`, keeping only points that track back to
    where they came from. Returns {frame index: (kept ids, positions)}."""
    lk = dict(winSize=(21, 21), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
    ids = np.arange(len(pts))
    cur = pts.reshape(-1, 1, 2).astype(np.float32)
    out = {}
    for k in range(start + step, stop, step):
        nxt, st, _ = cv2.calcOpticalFlowPyrLK(grays[k - step], grays[k], cur, None, **lk)
        back, st2, _ = cv2.calcOpticalFlowPyrLK(grays[k], grays[k - step], nxt, None, **lk)
        good = (st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm((back - cur).reshape(-1, 2), axis=1) < 0.7)
        ids, cur = ids[good], nxt[good]
        if len(ids) < 12:
            break
        out[k] = (ids, cur.reshape(-1, 2))
    return out


def texture_parallax(grays, ref_i: int, ref_face, frame_ids, eye_axis) -> dict[int, float] | None:
    """Per frame: how much the texture around the nose moves differently from the texture at
    the edge of the face, after removing the best single-plane motion (eye-distances, signed
    along the eye line). A flat picture gives ~0 (it is one plane); a real head gives a value
    that follows the head turn. None if the face has too little texture to track."""
    x, y, w, h = [float(v) for v in ref_face[:4]]
    pts_ref = landmarks(ref_face)
    eye_dist = max(1.0, float(np.linalg.norm(pts_ref[1] - pts_ref[0])))
    mask = np.zeros(grays[ref_i].shape, np.uint8)
    cv2.ellipse(mask, (int(x + w / 2), int(y + h * 0.55)), (int(w * 0.42), int(h * 0.45)), 0, 0, 360, 255, -1)
    pts = cv2.goodFeaturesToTrack(grays[ref_i], 300, 0.003, 3, mask=mask)
    if pts is None or len(pts) < 30:
        return None
    pts = pts.reshape(-1, 2)
    r = np.linalg.norm(pts - pts_ref[2], axis=1) / eye_dist
    inner_all, outer_all = r < 0.5, r > 0.85
    if inner_all.sum() < 5 or outer_all.sum() < 8:
        return None
    tracks = {**_track_points(grays, ref_i, len(grays), 1, pts), **_track_points(grays, ref_i, -1, -1, pts)}
    out = {}
    for k in frame_ids:
        if k == ref_i:
            out[k] = 0.0
            continue
        if k not in tracks:
            continue
        ids, cur = tracks[k]
        inner, outer = inner_all[ids], outer_all[ids]
        if inner.sum() < 4 or outer.sum() < 6:
            continue
        src = pts[ids].astype(np.float32)
        H, _ = cv2.findHomography(src, cur.astype(np.float32), cv2.LMEDS)
        if H is None:
            continue
        res = cur - cv2.perspectiveTransform(src.reshape(-1, 1, 2), H).reshape(-1, 2)
        along = res @ eye_axis[k]
        out[k] = float(np.median(along[inner]) - np.median(along[outer])) / eye_dist
    return out



# ------------------------------------------------------------------ video
def _small(img, side=SMALL_SIDE):
    h, w = img.shape[:2]
    s = side / max(h, w)
    return cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else img


def _frames(path: str):
    """(small frames at ~TRACK_FPS, their indexes in the video). ValueError: unreadable / too_long."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise ValueError("unreadable")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if not (1 <= fps <= 240):
        fps = 30.0
    total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    if total and total / fps > MAX_SECONDS:
        cap.release()
        raise ValueError("too_long")
    step = max(1, round(fps / TRACK_FPS))
    out, index, i = [], [], 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if i % step == 0:
            out.append(_small(frame))
            index.append(i)
            if len(out) > MAX_SECONDS * TRACK_FPS + 8:
                cap.release()
                raise ValueError("too_long")
        i += 1
    cap.release()
    if not out:
        raise ValueError("unreadable")
    return out, index


def _frame_at(path: str, index: int):
    """The full-size frame number `index` (for face recognition and PPE)."""
    cap = cv2.VideoCapture(path)
    frame, i = None, 0
    while i <= index:
        ok, f = cap.read()
        if not ok:
            break
        frame, i = f, i + 1
    cap.release()
    return frame


def keep_failed(data: bytes, turns: int, facts: dict) -> None:
    import json
    import time as _time
    from pathlib import Path
    folder = Path(KEEP_FAILED_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / f"{_time.strftime('%Y%m%d-%H%M%S')}-{turns}turns-{facts.get('reason')}"
    stem.with_suffix(".mp4").write_bytes(data)
    stem.with_suffix(".json").write_text(json.dumps(facts, default=str), encoding="utf-8")


def _fail(reason, **extra):
    return {"passed": False, "reason": reason, "message": REASONS[reason], "frame": None, **extra}


def _iou(a, b):
    iw = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = iw * ih
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def analyse_frames(frames, turns_expected: int, faces, fps: float = TRACK_FPS) -> dict:
    """Core check on small decoded frames; `faces` is the FaceService (detect / embed).
    On success "ref" is the index (into frames) of the most frontal frame and "rotation"
    the rotation that makes the video upright."""
    # Phone videos may come sideways: use the rotation in which faces are found.
    probe = frames[:: max(1, len(frames) // 6)][:6]
    best_rot, best_hits = None, -1
    for rot in ROTATIONS:
        hits = sum(1 for f in probe if faces.detect(f if rot is None else cv2.rotate(f, rot)))
        if hits > best_hits:
            best_rot, best_hits = rot, hits
        if hits == len(probe):
            break
    if best_rot is not None:
        frames = [cv2.rotate(f, best_rot) for f in frames]

    checked = list(range(0, len(frames), DETECT_EVERY))
    track, prev_box = [], None   # (frame index, face row, 2D yaw)
    for i in checked:
        found = sorted(faces.detect(frames[i]), key=lambda f: -float(f[2] * f[3]))
        if not found:
            continue
        if len(found) > 1 and found[1][2] * found[1][3] >= 0.35 * found[0][2] * found[0][3]:
            return _fail("multiple_faces", frames=len(frames))
        f = found[0]
        box = [float(f[0]), float(f[1]), float(f[0] + f[2]), float(f[1] + f[3])]
        if prev_box is not None and _iou(box, prev_box) < 0.1:
            return _fail("different_person", frames=len(frames))  # the face jumped: a cut or a swap
        prev_box = box
        track.append((i, f, yaw_of(f)))
    if not track:
        return _fail("no_face", frames=len(frames))
    if len(track) < MIN_FACE_FRACTION * len(checked):
        return _fail("face_lost", frames=len(frames))

    times = np.array([i for i, _, _ in track], float) / fps
    speed, roll_range = roll_motion([roll_of(f) for _, f, _ in track], times)
    if speed > MAX_ROLL_SPEED or roll_range > MAX_ROLL_RANGE:
        return _fail("unsteady", frames=len(frames), roll_speed=round(speed), roll_range=round(roll_range))

    # Reference: the most frontal frame by the 2D measure; nose parallax per frame from it
    # (so the reference itself is 0, the centre for counting turns).
    raw = [t[2] for t in track]
    mid = (max(raw) + min(raw)) / 2   # middle of the turn range (the median leans to one side
    ref_i, ref_f, _ = min(track, key=lambda t: abs(t[2] - mid))   # with an odd number of turns)
    ref_pts = landmarks(ref_f)
    series = [(i, f, parallax(ref_pts, landmarks(f))) for i, f, _ in track]
    values = [v for _, _, v in series]
    base = 0.0
    seen = count_turns(values, base=base)
    info = {"turns_seen": seen, "turns_expected": turns_expected, "frames": len(frames),
            "yaw_range": round(max(values) - min(values), 3)}

    # Same person throughout: compare near-frontal frames with the reference.
    ref_vec = faces.embed(frames[ref_i], ref_f)
    near = [t for t in sorted(series, key=lambda t: abs(t[2] - base)) if t[0] != ref_i
            and abs(t[2] - base) < YAW_CENTRE * 2][:5]
    for i, f, _ in near:
        v = faces.embed(frames[i], f)
        if float(np.dot(ref_vec, v) / (np.linalg.norm(ref_vec) * np.linalg.norm(v) + 1e-9)) < SAME_PERSON:
            return _fail("different_person", **info)
    if seen == 0:
        if REQUIRE_TURN:
            return _fail("no_head_turn", **info)
        if info["yaw_range"] < YAW_TURN:   # too little movement to measure depth: accept, flagged
            return {"passed": True, "reason": None, "message": "Face seen (no head turn)", "frame": None,
                    "ref": ref_i, "rotation": best_rot, "no_turn": True, **info}
        # moved somewhat without a full turn: the depth check below decides (leniently)

    # Depth from the pixels: does the texture around the nose move off the face plane, in step
    # with the landmark measure? (~0 and unrelated for anything flat.)
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    axes = {}
    for i, f, _ in series:
        a = landmarks(f)[1] - landmarks(f)[0]
        axes[i] = a / max(1e-6, float(np.linalg.norm(a)))
    tp = texture_parallax(grays, ref_i, ref_f, [i for i, _, _ in series], axes)
    no_turn = {"passed": True, "reason": None, "message": "Face seen (no head turn)", "frame": None,
               "ref": ref_i, "rotation": best_rot, "no_turn": True}
    if not tp or len(tp) < 5:
        return {**no_turn, **info} if seen == 0 else _fail("low_detail", **info)
    lm = np.array([v for i, _, v in series if i in tp])
    tx = np.array([tp[i] for i, _, _ in series if i in tp])
    corr = float(np.corrcoef(lm, tx)[0, 1]) if lm.std() > 1e-6 and tx.std() > 1e-6 else 0.0
    info["depth"] = round(float(np.percentile(np.abs(tx), 90)), 3)
    info["depth_agreement"] = round(corr, 2)
    if seen == 0:
        # Small movement only: the depth reading is weak, so refuse only a clearly flat picture.
        if info["depth"] < DEPTH_MIN * 0.5 and corr < 0.9:
            return _fail("flat_image", **info)
        return {**no_turn, **info}
    if info["depth"] < DEPTH_MIN or corr < DEPTH_AGREEMENT:
        return _fail("flat_image", **info)
    # By default any real head turn is enough (people rarely count turns exactly); the live-face
    # depth check above is what refuses photos. LIVENESS_EXACT_TURNS=true asks for the exact count.
    if EXACT_TURNS and seen != turns_expected:
        return _fail("wrong_turns", **info)
    return {"passed": True, "reason": None, "message": "Live person", "frame": None, "ref": ref_i,
            "rotation": best_rot, "no_turn": False, **info}


def check_video(data: bytes, turns_expected: int) -> dict:
    """{"passed", "reason", "message", "frame" (full-size frontal frame, or None), "turns_seen", ...}"""
    from .config import MAX_SIDE
    from .pipeline import faces   # the shared, already loaded face models
    if len(data) > MAX_VIDEO_BYTES:
        return _fail("too_long")
    if not 1 <= turns_expected <= 6:
        raise ValueError("turns_expected must be 1-6")
    fd, name = tempfile.mkstemp(suffix=".mp4", prefix="live_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            frames, index = _frames(name)
        except ValueError as exc:
            return _fail(str(exc))
        cap = cv2.VideoCapture(name)
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        cap.release()
        step = index[1] - index[0] if len(index) > 1 else 1
        res = analyse_frames(frames, turns_expected, faces, fps=(fps if 1 <= fps <= 240 else 30.0) / step)
        del frames
        if res["passed"]:
            full = _frame_at(name, index[res.pop("ref")])
            rot = res.pop("rotation")
            if full is None:
                return _fail("unreadable")
            if rot is not None:
                full = cv2.rotate(full, rot)
            h, w = full.shape[:2]
            s = MAX_SIDE / max(h, w)
            res["frame"] = cv2.resize(full, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else full
        return res
    finally:
        Path(name).unlink(missing_ok=True)


if __name__ == "__main__":   # python -m app.liveness video.mp4 3   (try your own phone videos)
    import json
    import sys
    r = check_video(Path(sys.argv[1]).read_bytes(), int(sys.argv[2]) if len(sys.argv) > 2 else 2)
    r.pop("frame", None)
    print(json.dumps(r, indent=2))
