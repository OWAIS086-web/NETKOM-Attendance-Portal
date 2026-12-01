import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import DEVICE_API_KEY, SECRET_KEY, TOKEN_HOURS
from .db import User, get_db

bearer = HTTPBearer(auto_error=False)
ITER = 200_000


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    return f"{salt.hex()}${hashlib.pbkdf2_hmac('sha256', pw.encode(), salt, ITER).hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        salt, digest = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), ITER)
        return hmac.compare_digest(got.hex(), digest)
    except ValueError:
        return False


def create_token(username: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=TOKEN_HOURS)
    return jwt.encode({"sub": username, "exp": exp}, SECRET_KEY, algorithm="HS256")


def _user_from(creds, db):
    if not creds:
        return None
    try:
        sub = jwt.decode(creds.credentials, SECRET_KEY, algorithms=["HS256"])["sub"]
    except jwt.PyJWTError:
        return None
    return db.query(User).filter(User.username == sub).first()


def current_hr(creds: HTTPAuthorizationCredentials = Depends(bearer), db: Session = Depends(get_db)):
    user = _user_from(creds, db)
    if not user:
        raise HTTPException(401, "Login required")
    return user


def hr_or_device(creds: HTTPAuthorizationCredentials = Depends(bearer),
                 x_api_key: str | None = Header(default=None), db: Session = Depends(get_db)):
    """HR bearer token, or the X-API-Key header for cameras/kiosks."""
    if DEVICE_API_KEY and x_api_key and hmac.compare_digest(x_api_key, DEVICE_API_KEY):
        return "device"
    if _user_from(creds, db):
        return "hr"
    raise HTTPException(401, "Login or valid X-API-Key required")
