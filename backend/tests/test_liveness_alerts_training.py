import numpy as np

from app import alerts, liveness, training


def face_row(points):
    return np.array([0, 0, 100, 100, *np.array(points, float).ravel(), 0.9], np.float32)


FRONT = [(40, 40), (60, 40), (50, 55), (42, 70), (58, 70)]   # right eye, left eye, nose, mouth corners


def test_parallax_is_zero_for_any_flat_motion():
    ref = liveness.landmarks(face_row(FRONT))
    H = np.array([[0.8, 0.2, 5], [-0.1, 0.9, 3], [0.0008, 0.0004, 1]], np.float32)   # tilt+rotate+move
    pts = np.array([H @ [x, y, 1] for x, y in FRONT])
    flat = pts[:, :2] / pts[:, 2:]
    assert abs(liveness.parallax(ref, liveness.landmarks(face_row(flat)))) < 1e-3


def test_parallax_sees_the_nose_move_off_the_face_plane():
    ref = liveness.landmarks(face_row(FRONT))
    turned = [(41, 40), (58, 40), (55, 55), (43, 70), (57, 70)]   # nose moves more than the plane
    assert liveness.parallax(ref, liveness.landmarks(face_row(turned))) > 0.2


def test_count_turns_alternating_with_hysteresis():
    seq = [0, .2, .05, -.2, 0, .2, 0]
    assert liveness.count_turns(seq, base=0) == 3
    assert liveness.count_turns([0, .2, .1, .2, 0], base=0) == 1          # same side twice = one turn
    assert liveness.count_turns([0, .05, -.05, .08], base=0) == 0         # small wobbles do not count
    assert liveness.is_video(b"\0\0\0\x18ftypmp42") and not liveness.is_video(b"\xff\xd8\xff")


def test_alert_lifecycle(monkeypatch):
    s, send = alerts.decide({}, {"disk_low": "1 GB"}, 1000)
    assert send == [("disk_low", "problem", "1 GB")]
    s, send = alerts.decide(s, {"disk_low": "1 GB"}, 1060)
    assert send == []                                                     # no repeat within 6 h
    s, send = alerts.decide(s, {"disk_low": "1 GB"}, 1000 + alerts.REPEAT_S)
    assert send[0][1] == "reminder"
    s, send = alerts.decide(s, {}, 1000 + alerts.REPEAT_S + 60)
    assert send == [("disk_low", "resolved", "")]


def test_alert_problems():
    base = {"wanted": True, "running": False, "linked": True, "revoked": False, "state": None,
            "state_since": None, "free_gb": 50, "free_pct": 50}
    assert set(alerts.problems(base, 0)) == {"bot_stopped"}
    assert set(alerts.problems({**base, "state": "logged_out"}, 0)) == {"whatsapp_unlinked"}
    assert set(alerts.problems({**base, "running": True, "state": "disconnected", "state_since": 1},
                               alerts.BOT_DISCONNECTED_S + 2)) == {"bot_disconnected"}
    assert set(alerts.problems({**base, "wanted": False, "free_gb": 1}, 0)) == {"disk_low"}


def test_learned_check_only_wins_when_better():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(120, 5))
    y = (X[:, 0] + 0.1 * rng.normal(size=120) > 0).astype(int)
    bad_rule = rng.integers(0, 2, 120)                                    # a coin-flip rule
    learned, current, n = training.evaluate_item(X, y, bad_rule)
    assert learned > 0.85 and learned > current + training.MIN_GAIN and n >= 20
    learned, current, _ = training.evaluate_item(X, y, y.copy())          # a perfect rule
    assert current == 1.0 and learned < current + training.MIN_GAIN      # rule would be kept


def test_roll_jitter_passes_but_a_spun_picture_does_not():
    t = np.arange(0, 5, 1 / 8)                                   # landmarks ~8 times a second
    rng = np.random.default_rng(3)
    jitter = 6 * np.sin(t) + np.where(rng.random(len(t)) < 0.15, rng.normal(0, 14, len(t)), rng.normal(0, 3, len(t)))
    speed, rng_deg = liveness.roll_motion(jitter, t)
    assert speed <= liveness.MAX_ROLL_SPEED and rng_deg <= liveness.MAX_ROLL_RANGE
    old_style = np.max(np.abs(np.diff(jitter)) / np.diff(t))     # the previous frame-to-frame measure
    assert old_style > liveness.MAX_ROLL_SPEED                   # ...which refused this real-looking head
    spun = 120 * t                                               # a picture turned like a clock hand
    assert liveness.roll_motion(spun, t)[0] > liveness.MAX_ROLL_SPEED
    rocked = 30 * np.cos(t * 3)                                  # a picture rocked +-30 degrees
    assert liveness.roll_motion(rocked, t)[1] > liveness.MAX_ROLL_RANGE


class _StillFaces:
    """A face that stays put (landmarks jitter by a pixel), always the same person."""
    def __init__(self):
        self.rng = np.random.default_rng(0)

    def detect(self, img):
        j = self.rng.normal(0, 0.5, 10)
        lm = np.array([140, 150, 180, 150, 160, 175, 145, 195, 175, 195], float) + j
        return [np.array([120, 110, 80, 100, *lm, 0.9], np.float32)]

    def embed(self, img, face):
        return np.ones(8, np.float32)


def test_video_without_a_head_turn_is_accepted_and_marked(monkeypatch):
    frames = [np.full((320, 320, 3), 128, np.uint8) for _ in range(32)]
    res = liveness.analyse_frames(frames, 2, _StillFaces())
    assert res["passed"] and res["no_turn"] and res["turns_seen"] == 0
    monkeypatch.setattr(liveness, "REQUIRE_TURN", True)
    res = liveness.analyse_frames(frames, 2, _StillFaces())
    assert not res["passed"] and res["reason"] == "no_head_turn"
