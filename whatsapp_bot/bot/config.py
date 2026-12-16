"""Configuration from environment variables (and an optional .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(RuntimeError):
    pass


def load_dotenv(path: Path) -> None:
    """Minimal .env reader. Real environment variables win over the file."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Config:
    api_base_url: str
    api_key: str = field(repr=False)
    employees_file: Path
    data_dir: Path
    max_image_bytes: int = 10 * 1024 * 1024
    api_timeout: float = 60.0
    api_retries: int = 2
    max_message_age_s: int = 300
    # WhatsApp ban safety: the bot only ever replies (never messages first), stays silent to
    # unknown numbers, and keeps its sending rate low and human-like.
    max_images_per_hour: int = 10
    reject_forwarded: bool = True
    reply_to_unauthorized: bool = True     # once a day: "you are not an employee"
    max_replies_per_minute: int = 20       # all chats together
    # Liveness: a short video turning the head, in a pattern the bot asks for (a photo of a
    # photo cannot do it). Off = a selfie photo is enough.
    require_liveness: bool = True
    challenge_ttl_s: int = 600
    max_video_bytes: int = 16 * 1024 * 1024
    max_video_seconds: int = 15
    location_max_age_s: int = 600          # a shared location is used for this long
    log_level: str = "INFO"
    allow_insecure_http: bool = False
    # ConnectsPlus: remind everyone it lists as not checked in (empty URL = off). Local phone numbers
    # there (05x..., 5x...) get this country code.
    connects_url: str = ""
    default_country_code: str = "971"

    @property
    def temp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def state_db(self) -> Path:
        return self.data_dir / "bot_state.db"

    @classmethod
    def from_env(cls, env_file: Path | None = None) -> "Config":
        load_dotenv(env_file or Path(".env"))
        e = os.environ

        def need(name: str) -> str:
            v = e.get(name, "").strip()
            if not v:
                raise ConfigError(f"Missing required setting {name}")
            return v

        def flag(name: str, default: bool) -> bool:
            return e.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")

        base = need("ATTENDANCE_API_URL").rstrip("/")
        insecure = flag("ALLOW_INSECURE_HTTP", False)
        host = base.split("://", 1)[-1].split("/", 1)[0].split(":")[0]
        local = host in ("localhost", "127.0.0.1", "::1", "backend")
        if base.startswith("http://") and not (local or insecure):
            raise ConfigError("ATTENDANCE_API_URL must be https:// (or set ALLOW_INSECURE_HTTP=true)")
        data_dir = Path(e.get("BOT_DATA_DIR", "data")).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        cfg = cls(
            api_base_url=base,
            api_key=need("DEVICE_API_KEY"),
            employees_file=Path(need("EMPLOYEES_FILE")),
            data_dir=data_dir,
            max_image_bytes=int(e.get("MAX_IMAGE_MB", "10")) * 1024 * 1024,
            api_timeout=float(e.get("API_TIMEOUT_S", "60")),
            api_retries=int(e.get("API_RETRIES", "2")),
            max_message_age_s=int(e.get("MAX_MESSAGE_AGE_S", "300")),
            max_images_per_hour=int(e.get("MAX_IMAGES_PER_HOUR", "10")),
            reject_forwarded=flag("REJECT_FORWARDED", True),
            reply_to_unauthorized=flag("REPLY_TO_UNAUTHORIZED", True),
            max_replies_per_minute=int(e.get("MAX_REPLIES_PER_MINUTE", "20")),
            require_liveness=flag("REQUIRE_LIVENESS", True),
            challenge_ttl_s=int(e.get("CHALLENGE_TTL_S", "600")),
            max_video_bytes=int(e.get("MAX_VIDEO_MB", "16")) * 1024 * 1024,
            max_video_seconds=int(e.get("MAX_VIDEO_SECONDS", "15")),
            location_max_age_s=int(e.get("LOCATION_MAX_AGE_S", "600")),
            log_level=e.get("LOG_LEVEL", "INFO").upper(),
            allow_insecure_http=insecure,
            connects_url=e.get("CONNECTS_URL", "https://app.netkomconnects.com").strip().rstrip("/"),
            default_country_code=e.get("DEFAULT_COUNTRY_CODE", "971").strip().lstrip("+"),
        )
        cfg.temp_dir.mkdir(parents=True, exist_ok=True)
        return cfg

