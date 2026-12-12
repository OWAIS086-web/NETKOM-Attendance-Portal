"""Reminders, leave requests, proof photos/videos, group check-ins, training photo deletion."""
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
from app.db import Attendance, Base, BotMessage, Holiday, Leave, Person, Shift


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as s:
        yield s


@pytest.fixture
def people(db, monkeypatch):
    db.add(Shift(name="Day", start=time(8), end=time(17), workdays="012345", is_default=True))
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
    assert db.query(BotMessage).count() == 1                       # once a day
    assert "not checked in" in db.query(BotMessage).one().text


def test_own_times_off_leave_holiday_and_days_off(db, people):
    ali, sara, _ = people
    ali.remind_in, sara.remind_in = "09:30", "off"
    db.commit()
    botapi.queue_reminders(db, datetime.combine(MON, time(8, 30)))
    assert keys(db) == []
    botapi.queue_reminders(db, datetime.combine(MON, time(9, 31)))
    assert keys(db) == [f"in:{ali.id}"]
    tue = MON + timedelta(days=1)
    db.add(Leave(person_id=ali.id, start=tue, end=tue, kind="sick", status="approved"))
    db.commit()
    botapi.queue_reminders(db, datetime.combine(tue, time(10)))
    assert keys(db) == [f"in:{ali.id}"]                            # on leave: no reminder
    wed = MON + timedelta(days=2)
    db.add(Leave(person_id=ali.id, start=wed, end=wed, kind="sick", status="pending"))
    db.commit()
    botapi.queue_reminders(db, datetime.combine(wed, time(10)))
    assert keys(db).count(f"in:{ali.id}") == 2                     # pending leave does not count yet
    sun = MON + timedelta(days=6)
    botapi.queue_reminders(db, datetime.combine(sun, time(10)))
    db.add(Holiday(day=MON + timedelta(days=3), name="National day"))
    db.commit()
    botapi.queue_reminders(db, datetime.combine(MON + timedelta(days=3), time(10)))
    assert keys(db).count(f"in:{ali.id}") == 2                     # Sunday off and the holiday: none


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
    assert cfg["groups"] == ["UAE NETKOM HSE PROGRAM"] and cfg["check_in"] == "08:00"
    assert c.put("/api/bot/settings", json={**cfg, "reminders": False, "check_in": "7:5"}).status_code == 422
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


def test_leave_request_pending_until_approved(db, people):
    from app import admin_api
    ali, *_ = people
    c = client(db, botapi.router, admin_api.router)
    tomorrow = date.today() + timedelta(days=1)
    lv = c.post("/api/bot/leave", json={"person_id": ali.id, "start": str(tomorrow), "end": str(tomorrow),
                                        "kind": "sick", "note": "fever"}).json()
    assert lv["status"] == "pending" and lv["source"] == "whatsapp"
    assert c.post("/api/bot/leave", json={"person_id": ali.id, "start": str(tomorrow), "end": str(tomorrow)}
                  ).status_code == 409                                       # overlaps the request
    assert W.Calendar(db, tomorrow, tomorrow).leave_on(ali.id, tomorrow) is None   # not counted yet
    c.put(f"/api/leaves/{lv['id']}/decision", json={"approve": True})
    assert W.Calendar(db, tomorrow, tomorrow).leave_on(ali.id, tomorrow) is not None
    msg = db.query(BotMessage).one()
    assert msg.person_id == ali.id and "approved" in msg.text
    c.put(f"/api/leaves/{lv['id']}/decision", json={"approve": False})
    assert "not approved" in db.query(BotMessage).order_by(BotMessage.id.desc()).first().text
    # HR-added leave is approved at once and sends no WhatsApp message
    hr = c.post("/api/leaves", json={"person_id": ali.id, "start": str(tomorrow + timedelta(days=5)),
                                      "end": str(tomorrow + timedelta(days=5))}).json()
    assert hr["status"] == "approved" and db.query(BotMessage).count() == 2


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
    t = datetime.now() - timedelta(hours=3)
    out = attach_attendance(crew(), db, "WA group", proof=(_jpeg(), False), when=t, checkin_only=True)
    assert [e["action"] for e in out["attendance"]] == ["check_in", "check_in"]
    recs = db.query(Attendance).all()
    assert all(r.check_in == t for r in recs)                               # time the photo was taken
    assert recs[0].proof_in == recs[1].proof_in and proofs.path(recs[0].proof_in)   # one file for the crew
    later = attach_attendance(crew(), db, "WA group", proof=(_jpeg(), False), checkin_only=True)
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


def test_group_page_lists_photos_present_absent_and_leave(db, tmp_path, monkeypatch):
    from app.main import attach_attendance, group_day, log_group_photo
    monkeypatch.setattr(proofs, "ROOT", tmp_path / "proofs")
    a, b, c, d = Person(name="A"), Person(name="B"), Person(name="C"), Person(name="D")
    db.add_all([a, b, c, d])
    db.commit()
    db.add(Leave(person_id=d.id, start=date.today(), end=date.today(), kind="sick", status="approved"))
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
    assert {p["name"]: p["leave"] for p in page["not_seen"]} == {"C": None, "D": "sick"}


def test_group_sync_request_reaches_the_bot_once(db, people, monkeypatch):
    c = client(db, botapi.router)
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    assert c.get("/api/bot/outbox").json()["sync_request"] is None
    req = c.post("/api/bot/group-sync").json()["requested_at"]
    assert c.get("/api/bot/outbox").json()["sync_request"] == req
    done = c.post("/api/bot/group-sync/done", json={"requested_at": req, "note": "asked WhatsApp for 1 group"}).json()
    assert done["done_at"] and done["note"] == "asked WhatsApp for 1 group"
    assert c.get("/api/bot/outbox").json()["sync_request"] is None
