"""Edit and delete options HR has in the portal: people, PPE results, group photos and WhatsApp requests."""
from datetime import date, datetime, time

from app import botapi, main, proofs
from app.db import Attendance, GroupPhoto, HelpRequest, Leave
from tests.test_bot_features import client, db, people  # noqa: F401  (fixtures)

DAY = date(2026, 12, 14)


def test_edit_person_name_and_code(db, people):
    ali, sara, _ = people
    c = client(db, main.app.router)
    r = c.put(f"/api/people/{ali.id}", json={"name": " Ali Raza ", "employee_code": "E-7"}).json()
    assert r == {"id": ali.id, "name": "Ali Raza", "employee_code": "E-7"}
    assert c.put(f"/api/people/{ali.id}", json={"name": "sara noor"}).status_code == 409   # someone else's name
    assert c.put(f"/api/people/{ali.id}", json={"name": "  "}).status_code == 400
    assert c.put("/api/people/9999", json={"name": "X"}).status_code == 404


def test_ppe_result_marked_ok_or_removed(db, people):
    ali, sara, _ = people
    t = datetime.combine(DAY, time(8))
    db.add_all([Attendance(person_id=ali.id, day=DAY, check_in=t, ppe={"helmet": False, "vest": True}),
                Attendance(person_id=sara.id, day=DAY, check_in=t, ppe={"helmet": False})])
    db.commit()
    c = client(db, main.app.router)
    q = {"start": DAY.isoformat(), "end": DAY.isoformat()}
    assert len(c.get("/api/reports/ppe", params=q).json()["violations"]) == 2
    assert c.put(f"/api/reports/ppe/{ali.id}/{DAY}", json={"ok": True}).json()["ppe"] == {"helmet": True, "vest": True}
    assert c.delete(f"/api/reports/ppe/{sara.id}/{DAY}").json() == {"ok": True}
    rep = c.get("/api/reports/ppe", params=q).json()
    assert rep["violations"] == [] and rep["totals"]["checked"] == 1 and rep["totals"]["compliant"] == 1
    assert db.query(Attendance).count() == 2                                 # the check-ins stay
    assert c.delete(f"/api/reports/ppe/{sara.id}/{DAY}").status_code == 404


def test_delete_one_group_photo(db, people, tmp_path, monkeypatch):
    monkeypatch.setattr(proofs, "ROOT", tmp_path)
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "p.jpg").write_bytes(b"jpg")
    ph = GroupPhoto(day=DAY, taken_at=datetime.combine(DAY, time(8)), group_name="Site A", proof="d/p.jpg", people=[])
    db.add(ph)
    db.commit()
    c = client(db, main.app.router)
    assert c.delete(f"/api/group/photos/{ph.id}").json() == {"ok": True}
    assert db.query(GroupPhoto).count() == 0 and not (tmp_path / "d" / "p.jpg").exists()
    assert c.delete(f"/api/group/photos/{ph.id}").status_code == 404


def test_delete_whatsapp_requests(db, people):
    ali, _, _ = people
    lv = Leave(person_id=ali.id, start=DAY, end=DAY, kind="sick", status="approved", source="whatsapp")
    h = HelpRequest(person_id=ali.id, kind="login", status="pending")
    db.add_all([lv, h])
    db.commit()
    c = client(db, botapi.router)
    assert c.delete(f"/api/bot/requests/leave/{lv.id}").json() == {"ok": True}
    assert c.delete(f"/api/bot/requests/help/{h.id}").json() == {"ok": True}
    assert db.query(Leave).count() == 0 and db.query(HelpRequest).count() == 0
    assert c.delete(f"/api/bot/requests/leave/{lv.id}").status_code == 404
    assert c.delete("/api/bot/requests/other/1").status_code == 404
