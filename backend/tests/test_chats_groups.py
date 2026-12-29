"""Chats page (messages in the bot's private chats)."""
from app import chats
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
