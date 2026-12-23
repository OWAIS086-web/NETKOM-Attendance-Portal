import json
import time
from pathlib import Path

import httpx
import pytest

from bot.api_client import AttendanceApi
from bot.config import Config
from bot.employees import EmployeeDirectory
from bot.handler import AttendanceHandler, IncomingImage
from bot.state import StateStore

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200
PHONE = "923001234567"
PID = 7


@pytest.fixture
def cfg(tmp_path):
    (tmp_path / "e.csv").write_text(f"phone,person_id,name\n+{PHONE},{PID},Ali\n923009999999,8,Sara\n")
    return Config(api_base_url="http://localhost:8000", api_key="k", employees_file=tmp_path / "e.csv",
                  data_dir=tmp_path, max_image_bytes=1024 * 1024, max_images_per_hour=3, reply_to_unauthorized=False,
                  require_liveness=False)


class FakeBackend:
    """Mocks /verify and /mark. Records calls so tests can assert nothing is marked wrongly."""
    def __init__(self):
        self.verify_person = PID
        self.faces = 1
        self.extra_unknown = 0
        self.newly = True
        self.calls = []
        self.sources = []
        self.fail_verify = None
        self.mark_entries = None
        self.rules = None          # None: backend has no rules endpoint -> bot uses its config
        self.group_photos = False
        self.rule_calls = 0
        self.settings = {"groups": ["UAE NETKOM HSE PROGRAM"], "group_attendance": True}
        self.outbox = {"messages": [], "contact_days": 30}
        self.sent = []
        self.leaves = []
        self.helps = []
        self.reminder = {"check_in": "08:00", "check_out": "17:00", "own": [None, None], "enabled": True}
        self.mark_fields = []
        self.app_state = None      # None: backend has no app-status endpoint
        self.senders = []          # numbers that wrote to the bot (portal chat history)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/bot/self-register":
            return self._self_register(request)
        if path.startswith("/api/bot/"):
            body = json.loads(request.content) if request.content else None
            if path.startswith("/api/bot/app-status/"):
                return httpx.Response(200, json={"state": self.app_state}) if self.app_state else httpx.Response(404)
            if path == "/api/bot/guest-request":
                self.guests = getattr(self, "guests", []) + [body]
                return httpx.Response(200, json={"id": 1, "already": False})
            if path == "/api/bot/contacts/sync":
                return httpx.Response(200, json={"pending": False})
            if path == "/api/bot/contacts/sync/done":
                self.sync_note = body["note"]
                return httpx.Response(200, json={"ok": True})
            if path == "/api/bot/contacts":
                self.contacts = body
                return httpx.Response(200, json={"saved": len(body)})
            if path == "/api/bot/chat/senders":
                return httpx.Response(200, json={"phones": self.senders})
            if path == "/api/bot/settings":
                return httpx.Response(200, json=self.settings)
            if path == "/api/bot/outbox":
                return httpx.Response(200, json=self.outbox)
            if path == "/api/bot/outbox/sent":
                self.sent.extend(body)
                return httpx.Response(200, json={"ok": True})
            if path == "/api/bot/leave":
                self.leaves.append(body)
                return httpx.Response(200, json={"id": 1, **body, "status": "pending"})
            if path == "/api/bot/help":
                self.helps.append(body)
                same = [h for h in self.helps if h.get("kind") == body.get("kind")]
                return httpx.Response(200, json={"id": len(self.helps), **body, "status": "pending", "already": len(same) > 1})
            if path.startswith("/api/bot/reminders/"):
                if request.method == "PUT":
                    self.reminder = {"check_in": body["check_in"] or "08:00", "check_out": body["check_out"] or "17:00",
                                     "own": [body["check_in"], body["check_out"]], "enabled": True}
                return httpx.Response(200, json=self.reminder)
            return httpx.Response(404)
        if "/api/attendance/rules/" in request.url.path:
            self.rule_calls += 1
            return httpx.Response(200, json=self.rules) if self.rules else httpx.Response(404)
        self.calls.append(request.url.path)
        assert request.headers["x-api-key"] == "k"
        assert b"filename=" in request.content
        if request.url.path.endswith("/verify"):
            if self.fail_verify:
                return httpx.Response(self.fail_verify)
            faces = [{"person_id": self.verify_person, "known": self.verify_person is not None,
                      "name": "x", "score": .9}] * self.faces
            faces += [{"person_id": None, "known": False, "score": .1}] * self.extra_unknown
            return httpx.Response(200, json={"faces": faces, "people": [], "group_photos": self.group_photos})
        self.sources.append(request.headers.get('x-source'))
        self.mark_fields.append(request.content)
        entries = self.mark_entries if self.mark_entries is not None else [
            {"person_id": PID, "name": "Ali", "newly_marked": self.newly, "check_in": "2025-01-02T08:30:00"}]
        return httpx.Response(200, json={"faces": [], "attendance": entries,
                                         "people": [{"person_id": PID, "ppe": {"helmet": False, "blue_shirt": True}}]})


    # Self-registration: register_file = the bot's employees CSV (None: the number is not saved on the bot phone)
    register_file = None
    register_face = True

    def _self_register(self, request: httpx.Request) -> httpx.Response:
        if self.register_file is None:
            return httpx.Response(403, json={"detail": "This number is not saved on the bot phone"})
        if b"check=true" in request.content or b'name="check"' in request.content:
            return httpx.Response(200, json={"allowed": True})
        if not self.register_face:
            return httpx.Response(422, json={"detail": "No face found in the image"})
        self.registered = getattr(self, "registered", 0) + 1
        with open(self.register_file, "a", encoding="utf-8") as f:
            f.write("971500000009,42,Omar Khan\n")
        return httpx.Response(200, json={"person_id": 42, "name": "Omar Khan"})


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def handler(cfg, backend):
    client = httpx.Client(base_url=cfg.api_base_url, headers={"X-API-Key": "k"},
                          transport=httpx.MockTransport(backend))
    api = AttendanceApi(cfg.api_base_url, "k", retries=1, client=client)
    h = AttendanceHandler(cfg, EmployeeDirectory.from_csv(cfg.employees_file), api, StateStore(cfg.state_db))
    h.connects = ApiLists()        # reminders follow the ConnectsPlus lists: these people are "not checked in"
    h.replies = []
    return h


class ApiLists:
    """ConnectsPlus for tests: PHONE and Sara's number are not checked in; nobody is waiting to check out."""
    def __init__(self, not_marked=(PHONE, "923009999999"), pending=()):
        self.not_marked_phones, self.pending_phones = list(not_marked), list(pending)

    def lists(self):
        return ([{"name": "x", "whatsAppNumber": p} for p in self.not_marked_phones],
                [{"name": "x", "whatsAppNumber": p} for p in self.pending_phones])

    def not_marked(self):
        return self.lists()[0]

    def pending_checkout(self):
        return self.lists()[1]

    def everyone(self):
        return self.lists()[0] + self.lists()[1]


_n = 0


def make_msg(handler, data=JPEG, phone=PHONE, **kw):
    global _n
    _n += 1
    d = dict(msg_id=f"m{_n}", sender_phone=phone, timestamp=time.time(), is_group=False, from_me=False,
             is_forwarded=False, declared_size=len(data), caption="I am Sara",
             download=lambda: data, reply=handler.replies.append)
    d.update(kw)
    return IncomingImage(**d)


def temp_files(cfg):
    return list(cfg.temp_dir.glob("*")) if cfg.temp_dir.exists() else []
