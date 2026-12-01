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
HR_PASSWORD = os.getenv("HR_PASSWORD", "ChangeMe123!")

# Optional key so cameras/other systems can post attendance images without a login.
DEVICE_API_KEY = os.getenv("DEVICE_API_KEY", "")

CORS_ORIGINS = [o for o in os.getenv(
    "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o]
MAX_IMAGE_BYTES = int(os.getenv("MAX_IMAGE_MB", "15")) * 1024 * 1024
MAX_SIDE = int(os.getenv("MAX_IMAGE_SIDE", "1920"))
