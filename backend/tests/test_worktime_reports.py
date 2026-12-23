from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import worktime as W
from app.db import Attendance, Base, Person
from app.reports import build_report, payroll_xlsx, ppe_report


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


def test_scan_check_in_then_out(db):
    p = Person(name="Ali")
    db.add(p)
    db.commit()
    t = datetime(2026, 12, 7, 8, 0)
    rec, a = W.record_scan(db, p.id, "WA +92", when=t)
    assert a == "check_in" and rec.day == t.date()
    assert W.record_scan(db, p.id, "WA +92", when=t + timedelta(minutes=20))[1] == "already"
    rec, a = W.record_scan(db, p.id, "WA +92", when=t + timedelta(hours=9), location={"lat": 1, "lon": 2})
    assert a == "check_out" and rec.check_out == t + timedelta(hours=9) and rec.location["out"]["lat"] == 1
    rec, a = W.record_scan(db, p.id, "WA +92", when=t + timedelta(hours=10))
    assert a == "check_out" and rec.check_out == t + timedelta(hours=10)   # last scan wins
    assert W.worked_min(rec.check_in, rec.check_out) == 600


def test_report_present_absent_hours(db):
    ali, sara = Person(name="Ali", employee_code="E1"), Person(name="Sara")
    db.add_all([ali, sara])
    db.flush()
    start = date(2026, 12, 7)
    db.add_all([
        Attendance(person_id=ali.id, day=start, check_in=datetime(2026, 12, 7, 8), check_out=datetime(2026, 12, 7, 17),
                   source="WA", ppe={"helmet": True, "safety_shoes": False}),
        Attendance(person_id=ali.id, day=start + timedelta(days=2), check_in=datetime(2026, 12, 9, 9), source="WA",
                   ppe={"helmet": True, "safety_shoes": True}),
    ])
    db.commit()
    rep = build_report(db, start, start + timedelta(days=3))
    a = next(p for p in rep["people"] if p["name"] == "Ali")
    assert (a["days"], a["present"], a["absent"], a["worked_min"], a["percent"]) == (4, 2, 2, 540, 50.0)
    assert a["calendar"]["2026-12-08"] == "absent" and a["calendar"]["2026-12-09"] == "present"
    assert set(a["records"][0]) >= {"day", "check_in", "check_out", "worked_min", "ppe", "liveness"}
    assert not {"site", "shift", "late_min", "overtime_min"} & set(a)
    s = next(p for p in rep["people"] if p["name"] == "Sara")
    assert (s["present"], s["absent"]) == (0, 4)

    ppe = ppe_report(db, start, start + timedelta(days=3))
    assert ppe["totals"]["checked"] == 2 and ppe["totals"]["compliant"] == 1 and ppe["totals"]["safety_shoes"] == 1
    assert ppe["violations"][0]["missing"] == ["safety_shoes"] and "site" not in ppe["violations"][0]
    assert payroll_xlsx(rep, ppe)[:2] == b"PK"   # a valid workbook


def test_company_rules_apply_to_everyone(db):
    from app import rules
    from app.main import attach_attendance
    sara, ali = Person(name="Sara"), Person(name="Ali")
    db.add_all([sara, ali])
    db.commit()
    assert rules.for_person(db, sara) == {"proof": "video", "ppe_required": list(rules.STANDARD_PPE),
                                          "group_photos": True, "site": None, "needs_location": False}
    rules.save_defaults(db, {"proof": "photo", "ppe_required": ["helmet", "safety_shoes", "safety_gloves"],
                             "group_photos": True})
    assert rules.for_person(db, ali)["ppe_required"] == ["helmet", "safety_shoes"]   # old gloves setting dropped

    worn = {"helmet": True, "safety_jacket": False, "blue_shirt": False, "safety_shoes": True}
    crew = {"people": [{"person_id": p.id, "ppe": dict(worn), "face": None} for p in (sara, ali)], "faces": []}
    out = attach_attendance(crew, db, "WA +92", liveness="not_checked", enforce_proof=True, lat=24.8, lon=67.0)
    assert sorted(e["name"] for e in out["attendance"]) == ["Ali", "Sara"] and out["rejected"] == []
    rec = db.query(Attendance).filter_by(person_id=ali.id).one()
    assert rec.ppe == {"helmet": True, "safety_shoes": True}           # only the required items are stored
    assert rec.location == {"in": {"lat": 24.8, "lon": 67.0}}          # stored, not checked

    rules.save_defaults(db, {"proof": "video", "ppe_required": [], "group_photos": False})
    bob = Person(name="Bob")
    db.add(bob)
    db.commit()
    photo = {"people": [{"person_id": bob.id, "ppe": dict(worn), "face": None}], "faces": []}
    out = attach_attendance(photo, db, "WA +92", liveness="not_checked", enforce_proof=True)
    assert out["rejected"][0]["reason"] == "video_required"
    attach_attendance(photo, db, "WA +92", liveness="passed", enforce_proof=True)
    assert db.query(Attendance).filter_by(person_id=bob.id).one().ppe is None   # no PPE required
    # HR uploads in the portal are never limited by the proof rule
    hr = {"people": [{"person_id": sara.id, "ppe": dict(worn), "face": None}], "faces": []}
    assert attach_attendance(hr, db, "image")["attendance"][0]["name"] == "Sara"


def test_settings_api_and_removed_endpoints(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app import admin_api
    from app.db import get_db
    from app.security import current_hr
    app = FastAPI()
    app.include_router(admin_api.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_hr] = lambda: "hr"
    c = TestClient(app)
    r = c.put("/api/settings/attendance", json={"proof": "photo", "ppe_required": ["safety_glasses", "safety_shoes", "helmet"],
                                                "group_photos": True}).json()
    assert r["ppe_required"] == ["helmet", "safety_shoes"] and r["proof"] == "photo"
    assert c.put("/api/settings/attendance", json={"proof": "selfie"}).status_code == 422
    for path in ("/api/sites", "/api/shifts", "/api/holidays", "/api/leaves"):
        assert c.get(path).status_code == 404
    assert c.post("/api/people/assign", json={"person_ids": [1], "set_site": True}).status_code == 404


def test_record_scan_follows_what_connectsplus_shows(db):
    from datetime import datetime
    from app.db import Person
    from app.worktime import record_scan
    p = Person(name="Awais")
    db.add(p)
    db.commit()
    t0 = datetime(2026, 12, 23, 14, 18)
    rec, act = record_scan(db, p.id, "wa", when=t0, want="check_in")
    assert act == "check_in"
    assert record_scan(db, p.id, "wa", when=t0.replace(minute=19), want="check_out")[1] == "already"   # same selfie again
    rec, act = record_scan(db, p.id, "wa", when=t0.replace(minute=30), want="check_out")       # 12 min later: out
    assert act == "check_out" and rec.check_out == t0.replace(minute=30)
    q = Person(name="App only")                       # checked in on the app only: a record is made at check-out
    db.add(q)
    db.commit()
    rec, act = record_scan(db, q.id, "wa", when=t0, want="check_out")
    assert act == "check_out" and rec.check_out == t0
    assert record_scan(db, q.id, "wa", when=t0.replace(hour=18), want="check_in")[1] == "already"
