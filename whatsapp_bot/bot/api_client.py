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

    def _post_image(self, path: str, image: Path, content_type: str, headers: dict | None = None) -> dict:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                with image.open("rb") as fh:
                    r = self._client.post(path, files={"file": (image.name, fh, content_type)}, headers=headers)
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

    def verify(self, image: Path, content_type: str) -> dict:
        """Run recognition without recording attendance (POST /api/attendance/verify)."""
        return self._post_image("/api/attendance/verify", image, content_type)

    def mark(self, image: Path, content_type: str, source: str | None = None) -> dict:
        """Record attendance via the existing endpoint (POST /api/attendance/mark)."""
        headers = {"X-Source": source} if source else None  # shown as "Source" in the portal
        return self._post_image("/api/attendance/mark", image, content_type, headers)

    def close(self) -> None:
        self._client.close()
