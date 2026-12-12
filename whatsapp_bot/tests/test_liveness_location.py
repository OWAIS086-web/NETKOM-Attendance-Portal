"""Video liveness challenge, site location, check-out replies and reply throttling."""
import dataclasses
import time

import httpx
import pytest
from neonize.events import MessageEv

from bot.api_client import AttendanceApi
from bot.config import Config
from bot.employees import EmployeeDirectory
from bot.handler import AttendanceHandler, IncomingLocation
from bot.state import StateStore
from bot.wa_adapter import to_incoming, to_incoming_location
from tests.conftest import JPEG, PHONE, PID, make_msg

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 300


class Backend:
    def __init__(self):
        self.calls, self.forms = [], []
        self.liveness_error = None
        self.location = None          # per-face "location" result from /verify
        self.action = "check_in"
        self.rejected = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if "/api/attendance/rules/" in request.url.path:
            return httpx.Response(404)   # no rules endpoint: the bot falls back to REQUIRE_LIVENESS
        self.calls.append(request.url.path)
        self.forms.append(request.content)
        if self.liveness_error:
            return httpx.Response(422, json={"detail": f"liveness_failed: {self.liveness_error}"})
        if request.url.path.endswith("/verify"):
            return httpx.Response(200, json={"faces": [{"person_id": PID, "known": True, "score": .9,
                                                        "location": self.location}], "people": []})
        entry = {"person_id": PID, "name": "Ali", "action": self.action, "newly_marked": self.action == "check_in",
                 "check_in": "2025-01-02T08:30:00", "check_out": "2025-01-02T17:05:00", "site": "Tower A"}
        return httpx.Response(200, json={"attendance": [] if self.rejected else [entry], "rejected": self.rejected,
                                         "people": [{"person_id": PID, "ppe": {"helmet": True}}]})


@pytest.fixture
def be():
    return Backend()


@pytest.fixture
def live(cfg, be):
    cfg = dataclasses.replace(cfg, require_liveness=True, max_replies_per_minute=100)
    client = httpx.Client(base_url=cfg.api_base_url, transport=httpx.MockTransport(be))
    api = AttendanceApi(cfg.api_base_url, "k", retries=0, client=client)
    h = AttendanceHandler(cfg, EmployeeDirectory.from_csv(cfg.employees_file), api, StateStore(cfg.state_db),
                          choose_turns=lambda: 3)
    h.replies = []
    return h


def video(h, data=MP4, **kw):
    return make_msg(h, data=data, is_video=True, duration_s=5, **kw)


def location(h, lat=24.86, lon=67.0, **kw):
    d = dict(msg_id=f"loc{time.time_ns()}", sender_phone=PHONE, lat=lat, lon=lon, timestamp=time.time(),
             is_group=False, from_me=False, is_forwarded=False, is_place=False, reply=h.replies.append)
    d.update(kw)
    return IncomingLocation(**d)


def test_photo_asks_for_video_with_random_turns(live, be):
    assert live.handle(make_msg(live, data=JPEG)) == "liveness_required"
    assert "LEFT ➜ RIGHT ➜ LEFT" in live.replies[0]
    assert be.calls == []


def test_video_needs_a_current_challenge(live, be):
    assert live.handle(video(live)) == "no_challenge"
    assert be.calls == [] and "LEFT ➜ RIGHT ➜ LEFT" in live.replies[0]
    assert live.handle(video(live, data=MP4 + b"1")) == "marked"
    assert b'name="liveness_turns"\r\n\r\n3' in be.forms[0]
    assert b'name="check_location"\r\n\r\ntrue' in be.forms[0]
    assert "checked in" in live.replies[-1] and "Tower A" in live.replies[-1]
    assert live.state.challenge(PHONE, 600) is None       # used up


def test_liveness_failure_gives_reason_and_new_challenge(live, be):
    live.state.set_challenge(PHONE, 3)
    be.liveness_error = "no_head_turn"
    assert live.handle(video(live)) == "liveness_failed"
    assert "head turning" in live.replies[0] and "LEFT ➜ RIGHT ➜ LEFT" in live.replies[0]
    assert "/api/attendance/mark" not in be.calls


def test_location_required_keeps_video_until_location_arrives(live, be):
    live.state.set_challenge(PHONE, 3)
    be.location = {"ok": False, "reason": "location_required", "site": "Tower A"}
    assert live.handle(video(live)) == "location_required"
    assert "current location" in live.replies[-1]
    be.location = {"ok": True, "site": "Tower A", "distance_m": 40}
    assert live.handle_location(location(live)) == "marked"
    assert b'name="lat"\r\n\r\n24.86' in be.forms[-1] and be.calls[-1] == "/api/attendance/mark"


def test_outside_site_is_refused_with_distance(live, be):
    live.state.set_challenge(PHONE, 3)
    be.location = {"ok": False, "reason": "outside_site", "site": "Tower A", "distance_m": 2300}
    live.state.set_location(PHONE, 1.0, 1.0)
    assert live.handle(video(live)) == "outside_site"
    assert "2300 m from Tower A" in live.replies[-1]
    assert "/api/attendance/mark" not in be.calls


def test_forwarded_or_chosen_place_location_rejected(live):
    assert live.handle_location(location(live, is_forwarded=True)) == "forwarded"
    assert live.handle_location(location(live, is_place=True)) == "place"
    assert live.state.location(PHONE, 600) is None
    assert live.handle_location(location(live)) == "location_saved"
    assert live.state.location(PHONE, 600) == (24.86, 67.0)


def test_check_out_reply_shows_time_at_work(live, be):
    live.state.set_challenge(PHONE, 3)
    be.action = "check_out"
    assert live.handle(video(live)) == "checked_out"
    assert "checked out at 17:05" in live.replies[-1] and "8 h 35 min" in live.replies[-1]


def test_replies_are_throttled(cfg, be):
    slept = []
    h = AttendanceHandler(dataclasses.replace(cfg, max_replies_per_minute=2), EmployeeDirectory.from_csv(
        cfg.employees_file), AttendanceApi("http://x", "k", client=httpx.Client(transport=httpx.MockTransport(be))),
        StateStore(cfg.state_db), sleep=slept.append)
    h.replies = []
    for i in range(3):
        h._say(make_msg(h), f"r{i}")
    assert len(h.replies) == 3 and len(slept) == 1 and 0 < slept[0] <= 30


def test_safe_defaults(monkeypatch, tmp_path):
    for k, v in {"ATTENDANCE_API_URL": "http://localhost:8000", "DEVICE_API_KEY": "k",
                 "EMPLOYEES_FILE": "e.csv", "BOT_DATA_DIR": str(tmp_path)}.items():
        monkeypatch.setenv(k, v)
    for k in ("MAX_IMAGES_PER_HOUR", "REPLY_TO_UNAUTHORIZED", "REQUIRE_LIVENESS", "MAX_REPLIES_PER_MINUTE"):
        monkeypatch.delenv(k, raising=False)
    c = Config.from_env(tmp_path / "none.env")
    assert (c.max_images_per_hour, c.reply_to_unauthorized, c.require_liveness, c.max_replies_per_minute) == \
        (10, False, True, 20)


def test_adapter_reads_video_and_location():
    from tests.test_adapter import client, event
    ev = event(image=False)
    ev.Message.videoMessage.mediaKey = b"k"
    ev.Message.videoMessage.seconds = 6
    m = to_incoming(client(), ev)
    assert m.is_video and m.duration_s == 6
    ev = event(image=False)
    ev.Message.locationMessage.degreesLatitude = 24.5
    ev.Message.locationMessage.degreesLongitude = 67.1
    loc = to_incoming_location(client(), ev)
    assert (loc.lat, loc.lon, loc.is_place) == (24.5, 67.1, False)
    ev.Message.locationMessage.name = "Some cafe"
    assert to_incoming_location(client(), ev).is_place
    assert to_incoming_location(client(), event()) is None


def test_every_liveness_reason_has_its_own_reply():
    import re
    from pathlib import Path
    from bot.handler import _LIVENESS_REPLIES
    src = Path(__file__).resolve().parents[2] / "backend" / "app" / "liveness.py"
    if not src.exists():
        pytest.skip("backend not next to the bot")
    block = re.search(r"REASONS = \{(.*?)\n\}", src.read_text(encoding="utf-8"), re.S).group(1)
    reasons = set(re.findall(r'"([a-z_]+)":', block))
    assert reasons - set(_LIVENESS_REPLIES) == set()
