"""All settings come from environment variables so the same image runs anywhere."""
import os
import secrets
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

# SQLite by default. For several workers/servers use PostgreSQL, e.g.
# postgresql+psycopg2://user:pass@host:5432/dbname
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'app.db').as_posix()}")


def _secret_key() -> str:
    if os.getenv("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    f = DATA_DIR / "secret.key"  # shared by all workers on this machine
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip()


SECRET_KEY = _secret_key()
TOKEN_HOURS = int(os.getenv("TOKEN_HOURS", "12"))

# First HR account, created on startup when it does not exist yet.
HR_USERNAME = os.getenv("HR_USERNAME", "hr")
DEFAULT_HR_PASSWORD = "ChangeMe123!"  # published in the README: must be changed at first login
HR_PASSWORD = os.getenv("HR_PASSWORD", DEFAULT_HR_PASSWORD)

# Login lockout: after LOGIN_MAX_FAILS wrong passwords for one user name within
# LOGIN_LOCK_MINUTES, further attempts for that name are refused until the window passes.
LOGIN_MAX_FAILS = int(os.getenv("LOGIN_MAX_FAILS", "5"))
LOGIN_LOCK_MINUTES = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))

# Optional key so cameras/other systems can post attendance images without a login.
DEVICE_API_KEY = os.getenv("DEVICE_API_KEY", "")

CORS_ORIGINS = [o for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o]
MAX_IMAGE_BYTES = int(os.getenv("MAX_IMAGE_MB", "15")) * 1024 * 1024
MAX_SIDE = int(os.getenv("MAX_IMAGE_SIDE", "1920"))
