import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import DEVICE_API_KEY, LOGIN_LOCK_MINUTES, LOGIN_MAX_FAILS, SECRET_KEY, TOKEN_HOURS
from .db import LoginFailure, User, get_db

bearer = HTTPBearer(auto_error=False)
ITER = 200_000
# Detail sent with 403 when the token was issued for the default password; the portal
# reacts to it by sending the user back to the login page to set a new password.
PASSWORD_CHANGE_REQUIRED = "password_change_required"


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


# Checked against unknown user names too, so the response time does not reveal which names exist.
_DUMMY_HASH = hash_password(os.urandom(8).hex())


def create_token(username: str, must_change_password: bool = False) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=TOKEN_HOURS)
    claims = {"sub": username, "exp": exp}
    if must_change_password:
        claims["pwc"] = True
    return jwt.encode(claims, SECRET_KEY, algorithm="HS256")


# ------------------------------------------------------------ login lockout
def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def login_locked_seconds(db: Session, username: str) -> int:
    """Seconds until this user name may try again (0 = allowed)."""
    window = timedelta(minutes=LOGIN_LOCK_MINUTES)
    recent = [at for (at,) in db.query(LoginFailure.at)
              .filter(LoginFailure.username == username[:80], LoginFailure.at >= _utcnow() - window)
              .order_by(LoginFailure.at.desc()).limit(LOGIN_MAX_FAILS)]
    if len(recent) < LOGIN_MAX_FAILS:
        return 0
    # Locked until the oldest of the last LOGIN_MAX_FAILS failures leaves the window.
    return max(1, int((recent[-1] + window - _utcnow()).total_seconds()) + 1)


def record_login_failure(db: Session, username: str) -> None:
    now = _utcnow()
    db.query(LoginFailure).filter(LoginFailure.at < now - timedelta(days=1)).delete()
    db.add(LoginFailure(username=username[:80], at=now))
    db.commit()


def clear_login_failures(db: Session, username: str) -> None:
    db.query(LoginFailure).filter(LoginFailure.username == username[:80]).delete()
    db.commit()


def authenticate(db: Session, username: str, password: str) -> User:
    """Check a login, enforcing the lockout. Raises 429 while locked, 401 on a wrong password."""
    wait = login_locked_seconds(db, username)
    if wait:
        minutes = (wait + 59) // 60
        raise HTTPException(429, f"Too many failed logins. Try again in {minutes} minute{'s' * (minutes != 1)}.",
                            headers={"Retry-After": str(wait)})
    user = db.query(User).filter(User.username == username).first()
    if not verify_password(password, user.password_hash if user else _DUMMY_HASH) or not user:
        record_login_failure(db, username)
        raise HTTPException(401, "Wrong username or password")
    clear_login_failures(db, username)
    return user


# ------------------------------------------------------------ request auth
def _claims(creds):
    if not creds:
        return None
    try:
        return jwt.decode(creds.credentials, SECRET_KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def _user(claims, db):
    if not claims:
        return None
    return db.query(User).filter(User.username == claims["sub"]).first()


def current_hr_any(creds: HTTPAuthorizationCredentials = Depends(bearer), db: Session = Depends(get_db)):
    """Logged-in HR user, including one who still has to replace the default password."""
    user = _user(_claims(creds), db)
    if not user:
        raise HTTPException(401, "Login required")
    return user


def current_hr(creds: HTTPAuthorizationCredentials = Depends(bearer), db: Session = Depends(get_db)):
    claims = _claims(creds)
    user = _user(claims, db)
    if not user:
        raise HTTPException(401, "Login required")
    if claims.get("pwc"):
        raise HTTPException(403, PASSWORD_CHANGE_REQUIRED)
    return user


def hr_or_device(creds: HTTPAuthorizationCredentials = Depends(bearer),
                 x_api_key: str | None = Header(default=None), db: Session = Depends(get_db)):
    """HR bearer token, or the X-API-Key header for cameras/kiosks."""
    if DEVICE_API_KEY and x_api_key and hmac.compare_digest(x_api_key, DEVICE_API_KEY):
        return "device"
    claims = _claims(creds)
    if _user(claims, db):
        if claims.get("pwc"):
            raise HTTPException(403, PASSWORD_CHANGE_REQUIRED)
        return "hr"
    raise HTTPException(401, "Login or valid X-API-Key required")
