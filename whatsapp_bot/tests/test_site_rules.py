"""Per-site rules from the backend: photo vs video, group photos, required PPE, hourly limit."""
import httpx
import pytest

from bot.api_client import AttendanceApi
from bot.employees import EmployeeDirectory
from bot.handler import AttendanceHandler
from bot.state import StateStore
from tests.conftest import JPEG, PID, make_msg

PHOTO_SITE = {"proof": "photo", "ppe_required": ["helmet", "safety_gloves"], "group_photos": True,
              "site": "Tower A", "needs_location": False}
OFFICE = {"proof": "video", "ppe_required": [], "group_photos": True, "site": "Office", "needs_location": False}


class Crew:
    """Backend with a crew photo: the sender (7), Bilal (9) and an office worker Sara (8)."""
    def __init__(self, rules):
        self.rules, self.calls, self.forms = rules, [], []
        self.faces = [{"person_id": PID, "known": True}, {"person_id": 9, "known": True},
                      {"person_id": 8, "known": True}, {"person_id": None, "known": False}]

    def __call__(self, request):
        if "/api/attendance/rules/" in request.url.path:
            return httpx.Response(200, json=self.rules)
        self.calls.append(request.url.path)
        self.forms.append(request.content)
        if request.url.path.endswith("/verify"):
            return httpx.Response(200, json={"faces": self.faces, "people": [], "group_photos": True})
        att = [{"person_id": PID, "name": "Ali", "action": "check_in", "check_in": "2026-12-12T07:01:00"},
               {"person_id": 9, "name": "Bilal", "action": "already", "check_in": "2026-12-12T06:58:00"}]
        return httpx.Response(200, json={
            "attendance": att, "faces": self.faces,
            "rejected": [{"person_id": 8, "name": "Sara", "ok": False, "reason": "video_required"}],
            "people": [{"person_id": PID, "ppe": {"helmet": True, "safety_gloves": False, "safety_glasses": False},
                        "ppe_required": ["helmet", "safety_gloves"]}]})


def make(cfg, be):
    client = httpx.Client(base_url=cfg.api_base_url, transport=httpx.MockTransport(be))
    h = AttendanceHandler(cfg, EmployeeDirectory.from_csv(cfg.employees_file),
                          AttendanceApi(cfg.api_base_url, "k", retries=0, client=client), StateStore(cfg.state_db),
                          choose_turns=lambda: 2)
    h.replies = []
    return h


def test_photo_site_group_photo_lists_everyone(cfg):
    be = Crew(PHOTO_SITE)
    h = make(cfg, be)
    assert h.handle(make_msg(h, data=JPEG)) == "group_marked"
    text = h.replies[-1]
    assert "2 recorded" in text and "✅ Ali: checked in 07:01 (🦺 missing: safety gloves)" in text
    assert "ℹ️ Bilal: already checked in at 06:58" in text
    assert "🎥 Sara: not recorded" in text and "1 face not recognised" in text
    assert "safety glasses" not in text                       # optional item, not required here
    assert b'name="enforce_proof"\r\n\r\ntrue' in be.forms[-1]


def test_office_photo_asks_for_video_without_checking(cfg):
    be = Crew(OFFICE)
    h = make(cfg, be)
    assert h.handle(make_msg(h, data=JPEG)) == "liveness_required"
    assert "LEFT ➜ RIGHT" in h.replies[-1] and be.calls == []


def test_photo_site_video_without_challenge_says_photo_is_enough(cfg):
    h = make(cfg, Crew(PHOTO_SITE))
    msg = make_msg(h, data=b"\x00\x00\x00\x18ftypmp42" + b"0" * 300, is_video=True, duration_s=4)
    assert h.handle(msg) == "video_not_needed" and "photo* is enough" in h.replies[-1]


def test_instructions_follow_the_site(cfg):
    h = make(cfg, Crew(PHOTO_SITE))
    assert h.handle_text(make_text(h, "attendance")) == "prompted"
    assert "crew" in h.replies[-1] and "helmet, safety gloves" in h.replies[-1]
    h2 = make(cfg, Crew(OFFICE))
    h2.handle_text(make_text(h2, "attendance"))
    assert "video selfie" in h2.replies[-1]


def test_refusals_without_a_check_do_not_use_up_the_hourly_limit(cfg):
    be = Crew(OFFICE)
    h = make(cfg, be)                                        # cfg allows 3 checked photos per hour
    for _ in range(6):
        assert h.handle(make_msg(h, data=JPEG + bytes([_]))) == "liveness_required"
    assert "Too many" not in " ".join(h.replies) and "try again" not in " ".join(h.replies)


_t = 0


def make_text(h, text):
    global _t
    _t += 1
    from bot.handler import IncomingText
    from tests.conftest import PHONE
    return IncomingText(msg_id=f"t{_t}", sender_phone=PHONE, text=text, is_group=False, from_me=False,
                        reply=h.replies.append)
