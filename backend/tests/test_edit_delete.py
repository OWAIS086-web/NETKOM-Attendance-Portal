"""Edit and delete options HR has in the portal: people, group photos and WhatsApp requests."""
from datetime import date

from app import botapi, main
from app.db import HelpRequest, Leave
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


def test_ppe_report_is_gone_from_attendance(db, people):
    """Gear checks moved to HSE AI: the attendance PPE report and its edit options are no longer there."""
    ali, _, _ = people
    c = client(db, main.app.router)
    q = {"start": DAY.isoformat(), "end": DAY.isoformat()}
    assert c.get("/api/reports/ppe", params=q).status_code in (404, 405)
    assert c.put(f"/api/reports/ppe/{ali.id}/{DAY}", json={"ok": True}).status_code in (404, 405)
    assert c.get("/api/training/status").status_code in (404, 405)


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
