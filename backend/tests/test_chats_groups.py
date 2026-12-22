"""Chats page (messages in the bot's private chats) and removing a WhatsApp group."""
from datetime import date, datetime, time

from app import botapi, chats
from app.db import AppSetting, Attendance, ChatMessage, GroupPhoto
from tests.test_bot_features import client, db, people  # noqa: F401  (fixtures)


def test_chat_messages_saved_and_listed(db, people):
    ali, sara, _ = people
    c = client(db, chats.router)
    c.post("/api/bot/chat", json=[
        {"phone": "923001111111", "direction": "in", "text": "hi"},
        {"phone": "923001111111", "direction": "out", "kind": "image", "text": "Hello Ali"},
        {"phone": "971509999999", "direction": "in", "kind": "photo", "text": ""}])
    convs = c.get("/api/chats").json()
    assert {x["phone"]: x["name"] for x in convs} == {"923001111111": "Ali Khan", "971509999999": None}
    ali_conv = next(x for x in convs if x["phone"] == "923001111111")
    assert ali_conv["count"] == 2 and ali_conv["last"]["text"] == "Hello Ali"
    msgs = c.get("/api/chats/923001111111").json()
    assert [(m["direction"], m["kind"], m["text"]) for m in msgs] == [("in", "text", "hi"), ("out", "image", "Hello Ali")]


def test_remove_group_stops_watching_and_deletes_its_photos(db, people):
    from app import main
    ali, sara, _ = people
    db.add(AppSetting(key=botapi.KEY, value={"groups": ["Old group", "Site A"]}))
    day = date.today()
    t_in = datetime.combine(day, time(8, 0))
    db.add(Attendance(person_id=ali.id, day=day, check_in=t_in, source="WA group"))
    db.add(Attendance(person_id=sara.id, day=day, check_in=t_in, source="WA +92300"))      # not from the group
    db.add(GroupPhoto(day=day, taken_at=t_in, group_name="Old group", people=[
        {"person_id": ali.id, "name": "Ali", "action": "check_in", "check_in": t_in.isoformat()},
        {"person_id": sara.id, "name": "Sara", "action": "already", "check_in": t_in.isoformat()}]))
    db.add(GroupPhoto(day=day, taken_at=t_in, group_name="Site A", people=[]))
    db.commit()
    c = client(db, main.app.router)
    groups = {g["name"]: g for g in c.get("/api/group/day").json()["known_groups"]}
    assert set(groups) == {"Old group", "Site A"} and groups["Old group"]["watched"]
    r = c.delete("/api/group", params={"name": "Old group", "checkins": "true"}).json()
    assert r == {"photos": 1, "checkins": 1, "groups": ["Site A"]}
    assert db.query(GroupPhoto).count() == 1
    assert [a.person_id for a in db.query(Attendance)] == [sara.id]        # only the group's own check-in went


def test_chat_photos_are_stored_once_and_served(db, people, tmp_path, monkeypatch):
    monkeypatch.setattr(chats, "MEDIA_DIR", tmp_path)
    c = client(db, chats.router)
    jpg = b"\xff\xd8\xff\xe0" + b"x" * 100
    for text in ("photo 1", "photo 2"):
        r = c.post("/api/bot/chat/media", files={"file": ("m", jpg)},
                   data={"phone": "923001111111", "direction": "in", "kind": "photo", "text": text})
        assert r.status_code == 200
    assert len(list(tmp_path.rglob("*.jpg"))) == 1                         # same picture kept once
    msgs = c.get("/api/chats/923001111111").json()
    assert [m["media"] for m in msgs] == [True, True]
    r = c.get(f"/api/chats/media/{msgs[0]['id']}")
    assert r.status_code == 200 and r.content == jpg and r.headers["content-type"] == "image/jpeg"
    bad = c.post("/api/bot/chat/media", files={"file": ("m", b"not a photo")},
                 data={"phone": "923001111111", "direction": "in"})
    assert bad.status_code == 400


def test_hr_deletes_a_chat_with_its_photos(db, people, tmp_path, monkeypatch):
    monkeypatch.setattr(chats, "MEDIA_DIR", tmp_path)
    c = client(db, chats.router)
    jpg = b"\xff\xd8\xff\xe0" + b"y" * 100
    for phone in ("923001111111", "971509999999"):        # same picture in two chats
        c.post("/api/bot/chat/media", files={"file": ("m", jpg)}, data={"phone": phone, "direction": "in"})
    c.post("/api/bot/chat", json=[{"phone": "923001111111", "direction": "out", "text": "Hello"}])
    assert c.delete("/api/chats/+92 300 1111111").json() == {"deleted": 2}
    assert [x["phone"] for x in c.get("/api/chats").json()] == ["971509999999"]
    assert len(list(tmp_path.rglob("*.jpg"))) == 1                         # still used by the other chat
    assert c.delete("/api/chats/971509999999").json() == {"deleted": 1}
    assert not list(tmp_path.rglob("*.jpg"))                               # nobody uses it any more: gone
    assert c.delete("/api/chats/971509999999").status_code == 404
