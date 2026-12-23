"""Missing attendance page: the ConnectsPlus notMarked / pendingCheckout lists."""
from app import connects, missing
from tests.test_bot_features import client, db  # noqa: F401  (fixtures)

LISTS = {"success": True, "date": "2026-12-22",
         "notMarked": [{"resourceID": 8, "name": "Zara", "whatsAppNumber": "0509999999"},
                       {"resourceID": 7, "name": "Ali Khan", "phoneNumber": "+92 300 111 1111"}],
         "pendingCheckout": [{"resourceID": 9, "name": "Sara Noor", "whatsAppNumber": "03002222222"}]}


def test_lists_from_connectsplus(db, monkeypatch):
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_get", lambda path: LISTS)
    connects.forget()
    out = client(db, missing.router).get("/api/attendance/missing").json()
    assert out["date"] == "2026-12-22"
    assert [r["name"] for r in out["not_checked_in"]] == ["Ali Khan", "Zara"]
    assert out["not_checked_in"][0] == {"resource_id": 7, "name": "Ali Khan", "phone": "+92 300 111 1111",
                                        "bot_contact": None}
    assert [r["name"] for r in out["not_checked_out"]] == ["Sara Noor"]
    connects.forget()


def test_unreachable_or_off(db, monkeypatch):
    monkeypatch.setattr(connects, "URL", "https://connects.test")

    def boom(path):
        raise OSError("down")
    monkeypatch.setattr(connects, "_get", boom)
    connects.forget()
    assert client(db, missing.router).get("/api/attendance/missing").status_code == 503
    monkeypatch.setattr(connects, "URL", "")
    assert client(db, missing.router).get("/api/attendance/missing").status_code == 503


def test_chat_senders_lists_numbers_that_wrote(db):
    from datetime import datetime

    from app import chats
    from app.db import ChatMessage
    db.add_all([ChatMessage(phone="971559438551", direction="in", text="Hi I am Irfan", at=datetime.now()),
                ChatMessage(phone="971559438551", direction="in", text="again", at=datetime.now()),
                ChatMessage(phone="971500000000", direction="out", text="reminder", at=datetime.now())])
    db.commit()
    assert client(db, chats.router).get("/api/bot/chat/senders").json() == {"phones": ["971559438551"]}


def test_contacts_from_whatsapp_scan_mark_who_wrote(db, monkeypatch):
    from app import chats
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_get", lambda path: LISTS)
    connects.forget()
    c = client(db, missing.router, chats.router)
    # the bot read the WhatsApp chats after the QR scan: Zara wrote to it (saved as "Zara Netkom")
    assert c.post("/api/bot/contacts", json=[{"phone": "971509999999", "name": "Zara Netkom", "at": 5,
                                                   "chatted": True}]).json()["total"] == 1
    c.post("/api/bot/contacts", json=[{"phone": "971509999999", "name": "", "at": 9}])       # name kept
    assert c.get("/api/bot/contacts").json() == [{"phone": "971509999999", "name": "Zara Netkom", "at": 9,
                                                   "saved": False, "chatted": True}]
    assert c.get("/api/bot/chat/senders").json() == {"phones": ["971509999999"]}
    out = c.get("/api/attendance/missing").json()
    tags = {r["name"]: r["bot_contact"] for r in out["not_checked_in"] + out["not_checked_out"]}
    assert tags == {"Ali Khan": None, "Zara": "Zara Netkom", "Sara Noor": None}
    connects.forget()


def test_contacts_replace_with_the_full_list(db):
    from app import chats
    c = client(db, chats.router)
    c.post("/api/bot/contacts", json=[{"phone": "971500000001", "name": "Old Netkom", "saved": True}])
    c.post("/api/bot/contacts?replace=true", json=[{"phone": "971500000002", "name": "Ali Netkom", "saved": True},
                                                   {"phone": "971500000003", "name": "Sara", "chatted": True}])
    rows = c.get("/api/bot/contacts").json()
    assert [(r["name"], r["saved"], r["chatted"]) for r in rows] == [("Ali Netkom", True, False), ("Sara", False, True)]


def test_contacts_sync_request_and_done(db):
    from app import chats
    c = client(db, chats.router)
    assert c.get("/api/bot/contacts/sync").json()["pending"] is False
    c.post("/api/bot/contacts/sync")
    assert c.get("/api/bot/contacts/sync").json()["pending"] is True
    c.post("/api/bot/contacts/sync/done", json={"note": "17 people who chatted"})
    s = c.get("/api/bot/contacts/sync").json()
    assert s["pending"] is False and s["note"] == "17 people who chatted"


def test_guest_requests_on_the_requests_page(db):
    from app import botapi
    c = client(db, botapi.router)
    r = c.post("/api/bot/guest-request", json={"phone": "+92 300 1112233", "name": "Awais Saeed Netkom", "kind": "login"})
    assert r.json()["already"] is False
    assert c.post("/api/bot/guest-request", json={"phone": "923001112233", "name": "Awais Saeed Netkom",
                                                 "kind": "login"}).json()["already"] is True   # asked twice: one row
    g = c.get("/api/bot/requests").json()["guest"]
    assert [(x["name"], x["phone"], x["kind"], x["status"]) for x in g] == [
        ("Awais Saeed Netkom", "923001112233", "login", "pending")]
    assert c.put(f"/api/bot/requests/guest/{g[0]['id']}", json={"approve": True}).json()["status"] == "approved"
    box = [m for m in c.get("/api/bot/outbox").json()["messages"] if m.get("guest")]   # HR's answer, for the bot
    assert [(m["phone"], m["id"]) for m in box] == [("923001112233", -g[0]["id"])]
    assert "Awais" in box[0]["text"] and "approved your login recovery" in box[0]["text"]
    c.post("/api/bot/outbox/sent", json=[{"id": box[0]["id"], "result": "sent"}])
    assert not [m for m in c.get("/api/bot/outbox").json()["messages"] if m.get("guest")]     # sent once
    assert c.delete(f"/api/bot/requests/guest/{g[0]['id']}").json() == {"ok": True}
    assert c.get("/api/bot/requests").json()["guest"] == []


def test_saved_contacts_recorded_day_by_day(db, monkeypatch):
    from datetime import date
    from app import chats
    c = client(db, chats.router)
    c.post("/api/bot/contacts", json=[{"phone": "971509999999", "name": "Zara Netkom", "chatted": True},
                                      {"phone": "923002222222", "name": "Sara Netkom", "chatted": True},
                                      {"phone": "971501234567", "name": "Omar Netkom", "chatted": True},
                                      {"phone": "971507777777", "name": "Only saved", "saved": True}])
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_get", lambda path: LISTS)
    connects.forget()
    today = date.today().isoformat()
    out = client(db, missing.router).get(f"/api/attendance/saved-contacts?start={today}&end={today}").json()
    got = {p["name"]: (p["calendar"].get(today), p["present"], p["absent"]) for p in out["people"]}
    assert got == {"Zara Netkom": ("absent", 0, 1), "Sara Netkom": ("not_out", 1, 0), "Omar Netkom": ("present", 1, 0)}
    # Later Zara checks in: she becomes present; a present person stays present
    monkeypatch.setattr(connects, "_get", lambda path: {**LISTS, "notMarked": [], "pendingCheckout": []})
    connects.forget()
    out = client(db, missing.router).get(f"/api/attendance/saved-contacts?start={today}&end={today}").json()
    assert {p["name"]: p["calendar"][today] for p in out["people"]} == \
        {"Zara Netkom": "present", "Sara Netkom": "present", "Omar Netkom": "present"}
    connects.forget()
