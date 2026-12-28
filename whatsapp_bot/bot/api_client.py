"""Client for the attendance backend. Uses X-API-Key; never touches the database."""
from __future__ import annotations

import logging
import time
from pathlib import Path

import httpx

log = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """Backend unreachable or returned an unexpected response."""


class ApiAuthError(ApiError):
    """The API key was rejected (config problem, not the user's fault)."""


class ImageRejected(ApiError):
    """Backend refused the image (4xx other than auth)."""

    def __init__(self, status: int, detail: str):
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class AttendanceApi:
    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0, retries: int = 2,
                 client: httpx.Client | None = None):
        self._client = client or httpx.Client(
            base_url=base_url, headers={"X-API-Key": api_key}, timeout=timeout)
        self._retries = retries

    def _post_image(self, path: str, image: Path, content_type: str, headers: dict | None = None,
                    fields: dict | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                with image.open("rb") as fh:
                    r = self._client.post(path, files={"file": (image.name, fh, content_type)}, headers=headers,
                                          data={k: str(v) for k, v in (fields or {}).items() if v is not None})
            except httpx.TransportError as exc:  # timeouts, connection errors
                last = exc
            else:
                if r.status_code == 401:
                    raise ApiAuthError("API key rejected by backend")
                if r.status_code >= 500:
                    last = ApiError(f"backend HTTP {r.status_code}")
                elif r.status_code >= 400:
                    try:
                        detail = str(r.json().get("detail", ""))
                    except ValueError:
                        detail = r.text[:200]
                    raise ImageRejected(r.status_code, detail)
                else:
                    try:
                        return r.json()
                    except ValueError as exc:
                        raise ApiError("backend returned invalid JSON") from exc
            if attempt < self._retries:
                time.sleep(min(2 ** attempt, 5))
        raise ApiError(f"backend request failed: {last}")

    def verify(self, image: Path, content_type: str, **fields) -> dict:
        """Run recognition (and liveness / location checks) without recording (POST /api/attendance/verify).
        fields: lat, lon, check_location, liveness_turns."""
        return self._post_image("/api/attendance/verify", image, content_type, fields=fields)

    def mark(self, image: Path, content_type: str, source: str | None = None, **fields) -> dict:
        """Check in or out (POST /api/attendance/mark)."""
        headers = {"X-Source": source} if source else None  # shown as "Source" in the portal
        return self._post_image("/api/attendance/mark", image, content_type, headers, fields=fields)

    def _json(self, method: str, path: str, body=None):
        try:
            r = self._client.request(method, path, json=body)
        except httpx.TransportError as exc:
            raise ApiError(f"backend request failed: {exc}") from exc
        if r.status_code == 401:
            raise ApiAuthError("API key rejected by backend")
        if 400 <= r.status_code < 500:
            try:
                detail = str(r.json().get("detail", ""))
            except ValueError:
                detail = r.text[:200]
            raise ImageRejected(r.status_code, detail)
        if r.status_code != 200:
            raise ApiError(f"backend HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as exc:
            raise ApiError("backend returned invalid JSON") from exc

    def rules(self, person_id: int) -> dict:
        """What this employee must send (photo or video) and wear (GET /api/attendance/rules/{id})."""
        return self._json("GET", f"/api/attendance/rules/{int(person_id)}")

    def settings(self) -> dict:
        """Bot settings from the portal: reminders, watched groups (GET /api/bot/settings)."""
        return self._json("GET", "/api/bot/settings")

    def outbox(self) -> dict:
        """Reminders / notices to send now: {"messages": [{id, person_id, phone, text}], "contact_days"}."""
        return self._json("GET", "/api/bot/outbox")

    def outbox_sent(self, items: list[dict]) -> None:
        self._json("POST", "/api/bot/outbox/sent", items)

    def group_sync_done(self, requested_at: str, note: str) -> None:
        self._json("POST", "/api/bot/group-sync/done", {"requested_at": requested_at, "note": note[:300]})

    def reminders(self, person_id: int) -> dict:
        return self._json("GET", f"/api/bot/reminders/{int(person_id)}")

    def set_reminders(self, person_id: int, check_in: str | None, check_out: str | None) -> dict:
        return self._json("PUT", f"/api/bot/reminders/{int(person_id)}", {"check_in": check_in, "check_out": check_out})

    def request_leave(self, person_id: int, start: str, end: str, kind: str, note: str | None) -> dict:
        return self._json("POST", "/api/bot/leave", {"person_id": int(person_id), "start": start, "end": end,
                                                      "kind": kind, "note": note})

    def app_status(self, person_id: int) -> str:
        """Today's check-in on the attendance app (ConnectsPlus): not_marked | pending_checkout | not_listed | unknown."""
        return str(self._json("GET", f"/api/bot/app-status/{person_id}").get("state") or "unknown")

    def save_chat(self, items: list[dict]) -> None:
        """Messages in the bot's private chats, for the portal's Chats page."""
        self._json("POST", "/api/bot/chat", items)

    def save_contacts(self, items: list[dict], replace: bool = False) -> None:
        """The bot's contacts for the portal's Saved contacts page: [{phone, name, at, saved, chatted}]
        (POST /api/bot/contacts). replace=True: this is the whole list (the portal drops anyone not in it)."""
        for i in range(0, max(len(items), 1), 500):
            path = "/api/bot/contacts" + ("?replace=true" if replace and i == 0 else "")
            self._json("POST", path, items[i:i + 500])

    def guest_request(self, phone: str, name: str, kind: str, note: str | None) -> dict:
        """A request from a number that is not a registered person, for HR's Requests page."""
        return self._json("POST", "/api/bot/guest-request",
                          {"phone": phone, "name": name[:100], "kind": kind, "note": (note or "")[:300] or None})

    def save_identity(self, phone: str, name: str, employee_id: str) -> dict:
        """Name / employee ID that someone not saved on the bot phone sent (portal's Saved contacts page)."""
        return self._json("POST", "/api/bot/identity", {"phone": phone, "name": (name or "")[:100],
                                                        "employee_id": (employee_id or "")[:30]})

    def contacts_sync(self) -> dict:
        """{"pending": bool}: HR pressed Sync on the Saved contacts page (GET /api/bot/contacts/sync)."""
        return self._json("GET", "/api/bot/contacts/sync")

    def contacts_sync_done(self, note: str) -> None:
        self._json("POST", "/api/bot/contacts/sync/done", {"note": note[:300]})

    def chat_senders(self) -> list[str]:
        """Numbers that wrote to the bot (GET /api/bot/chat/senders), from the portal's chat history."""
        return [str(p) for p in self._json("GET", "/api/bot/chat/senders").get("phones") or []]

    def save_chat_media(self, meta: dict, data: bytes) -> None:
        """One chat message with its photo/video, for the portal's Chats page."""
        try:
            r = self._client.post("/api/bot/chat/media", files={"file": ("media", data, "application/octet-stream")},
                                  data={k: str(v) for k, v in meta.items() if v is not None})
        except httpx.TransportError as exc:
            raise ApiError(f"backend request failed: {exc}") from exc
        if r.status_code == 401:
            raise ApiAuthError("API key rejected by backend")
        if r.status_code >= 500:
            raise ApiError(f"backend HTTP {r.status_code}")
        if r.status_code >= 400:
            log.warning("chat photo/video not kept: HTTP %s", r.status_code)   # e.g. not a photo: drop it

    def self_register(self, phone: str, data: bytes | None = None, content_type: str = "image/jpeg") -> dict:
        """A number saved on the bot phone registers its face (POST /api/bot/self-register).
        Without data: only asks whether it may. ImageRejected 403 = not saved, 409 = already registered,
        422 = no face / several faces."""
        files = {"file": ("selfie", data, content_type)} if data else None
        fields = {"phone": phone} if data else {"phone": phone, "check": "true"}
        try:
            r = self._client.post("/api/bot/self-register", files=files, data=fields)
        except httpx.TransportError as exc:
            raise ApiError(f"backend request failed: {exc}") from exc
        if r.status_code == 401:
            raise ApiAuthError("API key rejected by backend")
        if 400 <= r.status_code < 500:
            try:
                detail = str(r.json().get("detail", ""))
            except ValueError:
                detail = r.text[:200]
            raise ImageRejected(r.status_code, detail)
        if r.status_code != 200:
            raise ApiError(f"backend HTTP {r.status_code}")
        return r.json()

    def request_help(self, person_id: int, kind: str = "login", note: str | None = None) -> dict:
        return self._json("POST", "/api/bot/help", {"person_id": int(person_id), "kind": kind, "note": note})

    def close(self) -> None:
        self._client.close()
