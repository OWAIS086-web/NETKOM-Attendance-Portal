"""Reminder rounds, leave and login requests, proof photos/videos, group check-ins, training photo deletion."""
import json
from datetime import date, datetime, time, timedelta

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import botapi, proofs
from app import worktime as W
from app.db import Attendance, Base, BotMessage, Person


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def people(db, monkeypatch):
    ali, sara, nophone = Person(name="Ali Khan"), Person(name="Sara Noor"), Person(name="Nob")
    db.add_all([ali, sara, nophone])
    db.commit()
    monkeypatch.setattr(botapi, "_phones", lambda: {ali.id: "923001111111", sara.id: "923002222222"})
    return ali, sara, nophone


def client(db, *routers):
    from app.db import get_db
    from app.security import current_hr, hr_or_device
    app = FastAPI()
    for r in routers:
        app.include_router(r)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_hr] = lambda: "hr"
    app.dependency_overrides[hr_or_device] = lambda: "device"
    return TestClient(app)


MON = date(2026, 12, 14)   # a Monday


def keys(db):
    return sorted(m.key.split(":")[0] + ":" + str(m.person_id) for m in db.query(BotMessage))


def test_check_in_reminder_only_when_due_and_not_checked_in(db, people):
    ali, sara, nophone = people
    botapi.queue_reminders(db, datetime.combine(MON, time(7, 59)))
    assert keys(db) == []                                          # before 08:00
    W.record_scan(db, sara.id, "WA", when=datetime.combine(MON, time(7, 40)))
    botapi.queue_reminders(db, datetime.combine(MON, time(8, 5)))
    assert keys(db) == [f"in:{ali.id}"]                            # Sara is in; Nob has no WhatsApp
    botapi.queue_reminders(db, datetime.combine(MON, time(8, 30)))
    assert db.query(BotMessage).count() == 1                       # once per round
    assert "as you start your day" in db.query(BotMessage).one().text             # the first round asks to check in


def test_reminder_rounds_stop_once_checked_in(db, people, monkeypatch):
    ali, sara, _ = people
    for hh in (8, 9, 10):
        botapi.queue_reminders(db, datetime.combine(MON, time(hh, 2)))
    assert keys(db).count(f"in:{ali.id}") == 3 and keys(db).count(f"in:{sara.id}") == 3
    assert "check-in is missing" in db.query(BotMessage).filter(BotMessage.key.endswith(":1000")).first().text
    W.record_scan(db, ali.id, "WA", when=datetime.combine(MON, time(10, 30)))
    botapi.queue_reminders(db, datetime.combine(MON, time(11, 1)))
    assert keys(db).count(f"in:{ali.id}") == 3 and keys(db).count(f"in:{sara.id}") == 4
    # a round queued before the check-in but not yet sent is dropped, not sent
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    c = client(db, botapi.router)
    db.query(BotMessage).update({BotMessage.created_at: datetime.now()})
    db.commit()
    real_attendance = db.query(Attendance).filter_by(person_id=ali.id).one()
    real_attendance.day = date.today()
    for m in db.query(BotMessage):
        m.key = m.key.replace(str(MON), str(date.today()))
    db.commit()
    box = c.get("/api/bot/outbox").json()["messages"]
    assert {m["person_id"] for m in box} == {sara.id}
    assert db.query(BotMessage).filter_by(person_id=ali.id, result="cancelled").count() == 3


def test_no_reminder_with_leave_asked_for(db, people):
    ali, sara, _ = people
    c = client(db, botapi.router)
    r = c.post("/api/bot/leave", json={"person_id": ali.id, "start": str(date.today()), "end": str(date.today()),
                                       "kind": "sick"})
    assert r.status_code == 200 and r.json()["status"] == "pending"
    assert c.post("/api/bot/leave", json={"person_id": ali.id, "start": str(date.today()),
                                          "end": str(date.today())}).status_code == 409
    botapi.queue_reminders(db, datetime.combine(date.today(), time(8, 1)))
    assert keys(db) == [f"in:{sara.id}"]


def test_own_times_and_off_every_day(db, people):
    ali, sara, _ = people
    ali.remind_in, sara.remind_in = "09:30", "off"
    db.commit()
    botapi.queue_reminders(db, datetime.combine(MON, time(8, 30)))
    assert keys(db) == []
    botapi.queue_reminders(db, datetime.combine(MON, time(9, 31)))
    assert keys(db) == [f"in:{ali.id}"]
    sat = MON + timedelta(days=5)
    botapi.queue_reminders(db, datetime.combine(sat, time(10)))
    assert keys(db).count(f"in:{ali.id}") == 2                     # every work day, Saturday too
    botapi.queue_reminders(db, datetime.combine(sat + timedelta(days=1), time(10)))
    assert keys(db).count(f"in:{ali.id}") == 2                     # not on Sunday (off)


def test_check_out_reminder_and_window(db, people):
    ali, sara, _ = people
    W.record_scan(db, ali.id, "WA", when=datetime.combine(MON, time(8)))
    W.record_scan(db, sara.id, "WA", when=datetime.combine(MON, time(8)))
    W.record_scan(db, sara.id, "WA", when=datetime.combine(MON, time(16, 50)))      # Sara checked out
    botapi.queue_reminders(db, datetime.combine(MON, time(21)))                     # 4 h late: outside window
    assert keys(db) == []
    botapi.queue_reminders(db, datetime.combine(MON, time(17, 1)))
    assert keys(db) == [f"out:{ali.id}"]


def test_reminders_switched_off(db, people):
    c = client(db, botapi.router)
    cfg = c.get("/api/bot/settings").json()
    assert cfg["groups"] == ["UAE NETKOM HSE PROGRAM"] and cfg["reminder_times"] == ["08:00", "09:00", "10:00", "11:00"]
    assert c.put("/api/bot/settings", json={**cfg, "reminder_times": ["7:5"]}).status_code == 422
    assert c.put("/api/bot/settings", json={**cfg, "reminder_times": ["07:00"] * 5}).status_code == 422
    assert c.put("/api/bot/settings", json={**cfg, "reminder_times": ["10:00", "7:30"]}).json()["reminder_times"] \
        == ["07:30", "10:00"]
    assert c.put("/api/bot/settings", json={**cfg, "reminders": False}).json()["reminders"] is False
    botapi.queue_reminders(db, datetime.combine(MON, time(9)))
    assert keys(db) == []


def test_outbox_and_sent(db, people, monkeypatch):
    ali, *_ = people
    c = client(db, botapi.router)
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    db.add(BotMessage(key=f"in:{ali.id}:x", person_id=ali.id, text="hi"))
    db.add(BotMessage(key="in:old", person_id=ali.id, text="old", created_at=datetime.now() - timedelta(hours=5)))
    db.commit()
    box = c.get("/api/bot/outbox").json()
    assert [m["text"] for m in box["messages"]] == ["hi"] and box["messages"][0]["phone"] == "923001111111"
    mid = box["messages"][0]["id"]
    assert c.post("/api/bot/outbox/sent", json=[{"id": mid, "result": "failed"}]).status_code == 200
    assert len(c.get("/api/bot/outbox").json()["messages"]) == 1     # a failed send is tried again
    c.post("/api/bot/outbox/sent", json=[{"id": mid, "result": "sent"}])
    assert c.get("/api/bot/outbox").json()["messages"] == []


def test_reminder_times_from_chat(db, people):
    ali, *_ = people
    c = client(db, botapi.router)
    r = c.put(f"/api/bot/reminders/{ali.id}", json={"check_in": "7:30", "check_out": None}).json()
    assert (r["check_in"], r["check_out"], r["own"]) == ("07:30", "17:00", ["07:30", None])
    assert c.put(f"/api/bot/reminders/{ali.id}", json={"check_in": "25:00"}).status_code == 400
    assert c.put(f"/api/bot/reminders/{ali.id}", json={"check_in": "off", "check_out": "off"}).json()["check_in"] == "off"


def test_old_single_check_in_time_becomes_the_first_round(db):
    from app.db import AppSetting
    db.add(AppSetting(key=botapi.KEY, value={"check_in": "08:30", "reminders": True}))
    db.commit()
    assert botapi.settings(db)["reminder_times"] == ["08:30", "09:00", "10:00", "11:00"]


def test_hr_decides_leave_and_login_requests_and_employee_is_told(db, people):
    from app import reports
    ali, sara, _ = people
    c = client(db, botapi.router)
    lv = c.post("/api/bot/leave", json={"person_id": ali.id, "start": str(MON), "end": str(MON),
                                        "kind": "sick"}).json()
    h = c.post("/api/bot/help", json={"person_id": sara.id, "kind": "login", "note": "forgot password"}).json()
    assert h["already"] is False
    assert c.post("/api/bot/help", json={"person_id": sara.id}).json()["already"] is True
    req = c.get("/api/bot/requests").json()
    assert [x["id"] for x in req["leave"]] == [lv["id"]] and req["help"][0]["name"] == "Sara Noor"
    assert c.put(f"/api/bot/requests/leave/{lv['id']}", json={"approve": True}).json()["status"] == "approved"
    assert c.put(f"/api/bot/requests/help/{h['id']}", json={"approve": True}).json()["status"] == "approved"
    texts = {m.person_id: m.text for m in db.query(BotMessage)}
    assert "approved" in texts[ali.id] and "HR will contact you" in texts[sara.id]
    rep = reports.build_report(db, MON, MON)
    row = next(p for p in rep["people"] if p["id"] == ali.id)
    assert row["leave_days"] == 1 and row["absent"] == 0 and row["calendar"][str(MON)] == "leave"


# ------------------------------------------------------------------ proofs and group check-ins
def _jpeg():
    ok, buf = cv2.imencode(".jpg", np.full((3000, 2000, 3), 128, np.uint8))
    return buf.tobytes()


def test_proof_files_saved_shrunk_and_cleaned(db, tmp_path, monkeypatch):
    monkeypatch.setattr(proofs, "ROOT", tmp_path / "proofs")
    rel = proofs.save(_jpeg(), False, day=date(2026, 1, 1))
    f = proofs.path(rel)
    assert f is not None and max(cv2.imread(str(f)).shape[:2]) == proofs.MAX_SIDE
    assert proofs.path("../../etc/passwd") is None
    vid = proofs.path(proofs.save(b"\x00\x00\x00\x18ftypmp42", True))
    assert vid.suffix == ".mp4" and proofs.media_type(vid) == "video/mp4"
    p = Person(name="A")
    db.add(p)
    db.commit()
    db.add(Attendance(person_id=p.id, day=date(2026, 1, 1), check_in=datetime(2026, 1, 1, 8), proof_in=rel))
    db.commit()
    assert proofs.cleanup(db, 90, today=date(2026, 6, 1)) == 1
    assert proofs.path(rel) is None and db.query(Attendance).one().proof_in is None
    assert vid.exists()                                                     # today's files are kept


def test_group_photo_checkin_only_with_proof_and_photo_time(db, tmp_path, monkeypatch):
    from app.main import attach_attendance
    monkeypatch.setattr(proofs, "ROOT", tmp_path / "proofs")
    a, b = Person(name="A"), Person(name="B")
    db.add_all([a, b])
    db.commit()
    crew = lambda: {"people": [{"person_id": p.id, "ppe": {}, "face": None} for p in (a, b)], "faces": []}  # noqa: E731
    t = datetime.combine(date.today(), time(9))    # same day as the later scan, whatever the clock says
    out = attach_attendance(crew(), db, "WA group", proof=(_jpeg(), False), when=t, checkin_only=True)
    assert [e["action"] for e in out["attendance"]] == ["check_in", "check_in"]
    recs = db.query(Attendance).all()
    assert all(r.check_in == t for r in recs)                               # time the photo was taken
    assert recs[0].proof_in == recs[1].proof_in and proofs.path(recs[0].proof_in)   # one file for the crew
    later = attach_attendance(crew(), db, "WA group", proof=(_jpeg(), False), checkin_only=True, when=t + timedelta(hours=3))
    assert [e["action"] for e in later["attendance"]] == ["already", "already"]     # never a check-out
    assert all(r.check_out is None for r in db.query(Attendance))
    # with saving switched off nothing is stored
    botapi_cfg = {**botapi.DEFAULTS, "save_proofs": False}
    monkeypatch.setattr(botapi, "settings", lambda db: botapi_cfg)
    c = Person(name="C")
    db.add(c)
    db.commit()
    attach_attendance({"people": [{"person_id": c.id, "ppe": {}, "face": None}], "faces": []}, db, "image",
                      proof=(_jpeg(), False))
    assert db.query(Attendance).filter_by(person_id=c.id).one().proof_in is None


def test_training_photo_delete_one(tmp_path, monkeypatch):
    from app import training
    monkeypatch.setattr(training, "IMAGES", tmp_path)
    monkeypatch.setattr(training, "LABELS", tmp_path / "labels.jsonl")
    for n in ("a.jpg", "b.jpg"):
        (tmp_path / n).write_bytes(_jpeg())
    training.LABELS.write_text("".join(json.dumps({"image": n, "people": [{"box": [0, 0, 1, 1], "correct": {"helmet": True}}]})
                                       + "\n" for n in ("a.jpg", "b.jpg")), encoding="utf-8")
    assert [p["image"] for p in training.photos()] == ["b.jpg", "a.jpg"]
    assert training.delete_photo("a.jpg")["photos"] == 1
    assert not (tmp_path / "a.jpg").exists() and [p["image"] for p in training.photos()] == ["b.jpg"]
    with pytest.raises(Exception):
        training.delete_photo("../labels.jsonl")


def test_group_page_lists_photos_present_and_absent(db, tmp_path, monkeypatch):
    from app.main import attach_attendance, group_day, log_group_photo
    monkeypatch.setattr(proofs, "ROOT", tmp_path / "proofs")
    a, b, c, d = Person(name="A"), Person(name="B"), Person(name="C"), Person(name="D")
    db.add_all([a, b, c, d])
    db.commit()
    t = datetime.now().replace(microsecond=0)
    res = {"people": [{"person_id": p.id, "ppe": {"helmet": p is a, "safety_glasses": False}, "face": None}
                      for p in (a, b)],
           "faces": [{"person_id": a.id}, {"person_id": b.id}, {"person_id": None}]}
    out = attach_attendance(res, db, "WA group", proof=(_jpeg(), False), when=t, checkin_only=True)
    log_group_photo(db, out, _jpeg(), "UAE NETKOM HSE PROGRAM", t)
    log_group_photo(db, {"attendance": [], "people": [], "faces": [{"person_id": None}]}, _jpeg(), "UAE NETKOM HSE PROGRAM",
                    t + timedelta(minutes=5))                                   # nobody recognised: still listed
    page = group_day(date.today(), db)
    assert [len(p["people"]) for p in page["photos"]] == [2, 0]
    assert page["photos"][0]["unknown"] == 1 and page["photos"][1]["unknown"] == 1
    assert page["photos"][0]["has_photo"] and page["photos"][1]["has_photo"]
    assert [p["name"] for p in page["present"]] == ["A", "B"]
    first = page["photos"][0]["people"][0]["ppe"]
    assert first["helmet"] is True and "safety_glasses" not in first        # only the required items
    assert [p["name"] for p in page["not_seen"]] == ["C", "D"] and "leave" not in page["not_seen"][0]


def test_group_sync_request_reaches_the_bot_once(db, people, monkeypatch):
    c = client(db, botapi.router)
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    assert c.get("/api/bot/outbox").json()["sync_request"] is None
    req = c.post("/api/bot/group-sync").json()["requested_at"]
    assert c.get("/api/bot/outbox").json()["sync_request"] == req
    done = c.post("/api/bot/group-sync/done", json={"requested_at": req, "note": "asked WhatsApp for 1 group"}).json()
    assert done["done_at"] and done["note"] == "asked WhatsApp for 1 group"
    assert c.get("/api/bot/outbox").json()["sync_request"] is None


def test_reminder_points_to_the_app_and_stops_when_checked_in_there(db, people, monkeypatch):
    ali, sara, _ = people
    today = date.today()
    botapi.queue_reminders(db, datetime.combine(today, time(8, 1)))
    msg = db.query(BotMessage).filter_by(person_id=ali.id).one()
    assert "*check-in* on *ConnectsPlus*" in msg.text
    c = client(db, botapi.router)
    r = c.post("/api/bot/help", json={"person_id": ali.id, "kind": "app_checkin", "note": "checked in on the app"})
    assert r.json()["status"] == "noted"
    assert c.post("/api/bot/help", json={"person_id": ali.id, "kind": "app_checkin"}).json()["already"] is True
    botapi.queue_reminders(db, datetime.combine(today, time(9, 1)))
    assert keys(db).count(f"in:{ali.id}") == 1 and keys(db).count(f"in:{sara.id}") == 2
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    sent_to = {m["person_id"] for m in c.get("/api/bot/outbox").json()["messages"]}
    assert ali.id not in sent_to and sara.id in sent_to                # the queued 08:00 one is dropped too
    p = c.post("/api/bot/help", json={"person_id": ali.id, "kind": "problem", "note": "shows absent"}).json()
    assert c.put(f"/api/bot/requests/help/{r.json()['id']}", json={"approve": True}).status_code == 400
    c.put(f"/api/bot/requests/help/{p['id']}", json={"approve": True})
    assert "resolved" in db.query(BotMessage).filter(BotMessage.key.startswith("help:")).one().text



def test_new_defaults(db, monkeypatch):
    """Netkom's defaults: the first reminder at 09:00, the attendance app is called Connect."""
    monkeypatch.undo()
    import importlib
    fresh = importlib.reload(botapi)
    try:
        cfg = fresh.settings(db)
        assert cfg["reminder_times"][0] == "09:00" and cfg["app_name"] == "Connect"
    finally:
        importlib.reload(botapi)


def test_no_reminders_on_sunday(db, people):
    sunday = MON + timedelta(days=6)
    botapi.queue_reminders(db, datetime.combine(sunday, time(9, 5)))
    assert keys(db) == []                                          # Sunday is off
    botapi.queue_reminders(db, datetime.combine(MON + timedelta(days=5), time(8, 5)))
    assert keys(db)                                                # Saturday is a work day
