from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import security as S
from app.db import Base, LoginFailure, User


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        session.add(User(username="hr", password_hash=S.hash_password("right-password")))
        session.commit()
        yield session


def _fail(db, n, user="hr"):
    for _ in range(n):
        with pytest.raises(HTTPException) as e:
            S.authenticate(db, user, "wrong")
        assert e.value.status_code == 401


def test_lockout_after_max_failures(db):
    _fail(db, S.LOGIN_MAX_FAILS)
    with pytest.raises(HTTPException) as e:
        S.authenticate(db, "hr", "right-password")  # even the right password is refused while locked
    assert e.value.status_code == 429
    assert int(e.value.headers["Retry-After"]) > 0


def test_lock_expires_and_success_clears_failures(db):
    _fail(db, S.LOGIN_MAX_FAILS)
    for f in db.query(LoginFailure):
        f.at -= timedelta(minutes=S.LOGIN_LOCK_MINUTES + 1)
    db.commit()
    assert S.authenticate(db, "hr", "right-password").username == "hr"
    assert db.query(LoginFailure).count() == 0


def test_fewer_failures_do_not_lock(db):
    _fail(db, S.LOGIN_MAX_FAILS - 1)
    assert S.authenticate(db, "hr", "right-password").username == "hr"


def test_unknown_user_counts_and_locks_too(db):
    _fail(db, S.LOGIN_MAX_FAILS, user="ghost")
    with pytest.raises(HTTPException) as e:
        S.authenticate(db, "ghost", "x")
    assert e.value.status_code == 429
    assert S.authenticate(db, "hr", "right-password")  # other names are not affected


def test_default_password_token_is_restricted(db):
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=S.create_token("hr", True))
    assert S.current_hr_any(creds, db).username == "hr"
    for dep in (S.current_hr, lambda c, d: S.hr_or_device(c, None, d)):
        with pytest.raises(HTTPException) as e:
            dep(creds, db)
        assert e.value.status_code == 403 and e.value.detail == S.PASSWORD_CHANGE_REQUIRED
    normal = HTTPAuthorizationCredentials(scheme="Bearer", credentials=S.create_token("hr"))
    assert S.current_hr(normal, db).username == "hr"
