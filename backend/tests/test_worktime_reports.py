from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import geo
from app import worktime as W
from app.db import Attendance, Base, Holiday, Leave, Person, Shift, Site
from app.reports import build_report, payroll_xlsx, ppe_report


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


DAY = ShiftDay = W.ShiftRule(time(8, 0), time(17, 0), grace_min=10, overtime_after_min=30, workdays="012345")
NIGHT = W.ShiftRule(time(20, 0), time(6, 0), workdays="0123456")


def test_metrics_late_early_overtime():
    d = date(2026, 12, 7)   # Monday
    m = W.metrics(d, datetime(2026, 12, 7, 8, 25), datetime(2026, 12, 7, 18, 0), DAY, True)
    assert m == {"worked_min": 575, "late_min": 25, "early_leave_min": 0, "overtime_min": 35}
    m = W.metrics(d, datetime(2026, 12, 7, 8, 9), datetime(2026, 12, 7, 16, 30), DAY, True)
    assert (m["late_min"], m["early_leave_min"], m["overtime_min"]) == (0, 30, 0)   # within grace
    m = W.metrics(d, datetime(2026, 12, 7, 8, 0), datetime(2026, 12, 7, 17, 20), DAY, True)
    assert m["overtime_min"] == 0   # 20 min extra is under the 30 min threshold
    m = W.metrics(d, datetime(2026, 12, 7, 9, 0), datetime(2026, 12, 7, 13, 0), DAY, False)
    assert (m["late_min"], m["overtime_min"]) == (0, 240)   # day off: all of it is overtime


def test_night_shift_belongs_to_start_day():
    assert W.work_day(datetime(2026, 12, 8, 5, 50), NIGHT) == date(2026, 12, 7)
    assert W.work_day(datetime(2026, 12, 8, 19, 55), NIGHT) == date(2026, 12, 8)
    m = W.metrics(date(2026, 12, 7), datetime(2026, 12, 7, 20, 5), datetime(2026, 12, 8, 6, 0), NIGHT, True)
    assert (m["worked_min"], m["late_min"], m["early_leave_min"]) == (595, 0, 0)


def test_scan_check_in_then_out(db, monkeypatch):
    p = Person(name="Ali")
    db.add(p)
    db.commit()
    t = datetime(2026, 12, 7, 8, 0)
    rec, a = W.record_scan(db, p.id, "WA +92", when=t)
    assert a == "check_in"
    assert W.record_scan(db, p.id, "WA +92", when=t + timedelta(minutes=20))[1] == "already"
    rec, a = W.record_scan(db, p.id, "WA +92", when=t + timedelta(hours=9), location={"lat": 1, "lon": 2})
    assert a == "check_out" and rec.check_out == t + timedelta(hours=9) and rec.location["out"]["lat"] == 1
    rec, a = W.record_scan(db, p.id, "WA +92", when=t + timedelta(hours=10))
    assert a == "check_out" and rec.check_out == t + timedelta(hours=10)   # last scan wins


def test_report_statuses_and_totals(db):
    shift = Shift(name="Day", start=time(8), end=time(17), grace_min=10, overtime_after_min=30,
                  workdays="012345", is_default=True)
    site = Site(name="Tower A", lat=24.86, lon=67.0, radius_m=200)
    db.add_all([shift, site])
    db.flush()
    p = Person(name="Ali", employee_code="E1", site_id=site.id)
    db.add(p)
    db.flush()
    # Mon 30: late + overtime; Tue 1: holiday; Wed 2: leave; Thu-Sat: absent; Sun 6: worked on day off
    db.add_all([
        Attendance(person_id=p.id, day=date(2026, 11, 30), check_in=datetime(2026, 11, 30, 8, 30),
                   check_out=datetime(2026, 11, 30, 18, 0), ppe={"helmet": False, "safety_jacket": True}),
        Holiday(day=date(2026, 12, 1), name="Holiday"),
        Leave(person_id=p.id, start=date(2026, 12, 2), end=date(2026, 12, 2), kind="sick"),
        Attendance(person_id=p.id, day=date(2026, 12, 6), check_in=datetime(2026, 12, 6, 9),
                   check_out=datetime(2026, 12, 6, 12)),
    ])
    db.commit()
    rep = build_report(db, date(2026, 11, 30), date(2026, 12, 6))
    r = rep["people"][0]
    cal = r["calendar"]
    assert (cal["2026-11-30"], cal["2026-12-01"], cal["2026-12-02"], cal["2026-12-03"], cal["2026-12-06"]) == \
        ("present", "holiday", "leave:sick", "absent", "present")
    assert (r["site"], r["shift"], r["days"], r["present"], r["leave_days"], r["holidays"]) == \
        ("Tower A", "Day", 5, 2, 1, 1)
    assert (r["late_days"], r["late_min"], r["overtime_min"]) == (1, 30, 30 + 180)
    assert r["absent"] == 3 and r["percent"] == 25.0   # 1 of 4 expected workdays (5 minus 1 leave)
    ppe = ppe_report(db, date(2026, 11, 30), date(2026, 12, 6))
    assert ppe["totals"]["checked"] == 1 and ppe["violations"][0]["missing"] == ["helmet"]
    assert payroll_xlsx(rep, ppe)[:2] == b"PK"   # a real xlsx (zip) file


def test_geofence(db):
    a = Site(name="A", lat=24.8600, lon=67.0000, radius_m=200)
    b = Site(name="B", lat=24.9000, lon=67.1000, radius_m=300)
    open_site = Site(name="Office")   # no area
    db.add_all([a, b, open_site])
    db.flush()
    own = Person(name="X", site_id=a.id)
    roam = Person(name="Y")
    office = Person(name="Z", site_id=open_site.id)
    db.add_all([own, roam, office])
    db.commit()
    assert 100 < geo.distance_m(24.86, 67.0, 24.861, 67.0) < 120
    assert geo.check(db, own, 24.8605, 67.0, True)["ok"]
    far = geo.check(db, own, 24.9, 67.1, True)
    assert not far["ok"] and far["reason"] == "outside_site" and far["site"] == "A" and far["distance_m"] > 10000
    assert geo.check(db, own, None, None, True)["reason"] == "location_required"
    assert geo.check(db, roam, 24.9001, 67.1, True)["site"] == "B"          # no own site: any site's area
    assert geo.check(db, office, None, None, True)["ok"]                   # own site has no area: no check
    assert geo.check(db, roam, None, None, True)["reason"] == "location_required"   # no site, areas exist
    assert geo.check(db, own, None, None, False)["ok"]                      # HR upload: no check


def test_admin_api_shifts_and_sites(db):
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
    body = {"name": "Day", "start": "08:00", "end": "17:00", "is_default": True}
    a = c.post("/api/shifts", json=body)
    assert a.status_code == 200 and a.json()["is_default"]
    assert c.post("/api/shifts", json=body).status_code == 409              # same name
    b = c.post("/api/shifts", json={**body, "name": "Night", "start": "20:00", "end": "06:00"}).json()
    shifts = {s["name"]: s["is_default"] for s in c.get("/api/shifts").json()}
    assert shifts == {"Day": False, "Night": True} and b["is_default"]     # only one default
    assert c.post("/api/sites", json={"name": "X", "lat": 24.0}).status_code == 422
    assert c.post("/api/sites", json={"name": "Office"}).status_code == 200


def test_site_rules_photo_video_and_required_ppe(db):
    from app import rules
    from app.main import attach_attendance
    office = Site(name="Office", proof="video", ppe_required=[])
    field = Site(name="Field", proof="photo", ppe_required=["helmet", "safety_shoes", "safety_gloves"])
    db.add_all([office, field])
    db.flush()
    sara, ali, nob = Person(name="Sara", site_id=office.id), Person(name="Ali", site_id=field.id), Person(name="Nob")
    db.add_all([sara, ali, nob])
    db.commit()
    assert rules.for_person(db, nob) == {"proof": "video", "ppe_required": list(rules.STANDARD_PPE),
                                         "group_photos": True, "site": None, "needs_location": False}
    rules.save_defaults(db, {"proof": "photo", "ppe_required": ["helmet"], "group_photos": False})
    assert rules.for_person(db, nob)["proof"] == "photo" and rules.for_person(db, nob)["ppe_required"] == ["helmet"]
    assert rules.for_person(db, ali)["ppe_required"] == ["helmet", "safety_shoes"]   # old gloves setting dropped

    worn = {"helmet": True, "safety_jacket": False, "blue_shirt": False, "safety_shoes": False,
            "safety_shoes": True, "safety_gloves": True, "safety_glasses": False}
    crew = {"people": [{"person_id": p.id, "ppe": dict(worn), "face": None} for p in (sara, ali)], "faces": []}
    out = attach_attendance(crew, db, "WA +92", liveness="not_checked", enforce_proof=True)
    assert [e["name"] for e in out["attendance"]] == ["Ali"]
    assert out["rejected"] == [{"person_id": sara.id, "name": "Sara", "ok": False, "reason": "video_required",
                                "site": "Office"}]
    rec = db.query(Attendance).filter_by(person_id=ali.id).one()
    assert rec.ppe == {"helmet": True, "safety_shoes": True}           # only the required items are stored

    video = {"people": [{"person_id": sara.id, "ppe": dict(worn), "face": None}], "faces": []}
    attach_attendance(video, db, "WA +92", liveness="passed", enforce_proof=True)
    assert db.query(Attendance).filter_by(person_id=sara.id).one().ppe is None   # office: no PPE check
    # HR uploads in the portal are never limited by the proof rule
    hr = {"people": [{"person_id": nob.id, "ppe": dict(worn), "face": None}], "faces": []}
    assert attach_attendance(hr, db, "image")["attendance"][0]["name"] == "Nob"


def test_admin_api_rules_and_site_fields(db):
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
    s = c.post("/api/sites", json={"name": "Office", "proof": "video", "ppe_required": []}).json()
    assert (s["proof"], s["ppe_required"]) == ("video", [])
    assert c.post("/api/sites", json={"name": "X", "ppe_required": ["hat"]}).status_code == 422
