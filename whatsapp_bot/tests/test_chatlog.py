"""Every private-chat message, both ways, is passed on to the portal's Chats page."""
from bot.chatlog import ChatLog
from bot.handler import BANNER
from tests.conftest import PHONE, make_msg
from tests.test_site_rules import make_text


def test_incoming_and_replies_are_logged(handler, backend):
    log = handler.chatlog
    handler.handle_text(make_text(handler, "hello"))
    handler.handle(make_msg(handler))
    rows = [(r["phone"], r["direction"], r["kind"]) for r in log._queue]
    assert rows[0] == (PHONE, "in", "text") and log._queue[0]["text"] == "hello"
    assert (PHONE, "out", "text") in rows and (PHONE, "in", "photo") in rows


def test_reminders_are_logged(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 0, "messages": [{"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ check in"}]}
    handler.state.touch(PHONE)              # chatted with the bot once: may be reminded
    handler.run_outbox(lambda p, t: None, lambda p, d, c: None)
    e = handler.chatlog._queue[-1]
    assert (e["phone"], e["direction"], e["kind"], e["text"]) == (PHONE, "out", "image", "⏰ check in")
    assert e["media"] == BANNER.read_bytes()


def test_flush_keeps_messages_when_the_portal_is_down():
    posted = []
    fail = [True]

    def post(batch):
        if fail[0]:
            raise OSError("down")
        posted.extend(batch)
    log = ChatLog(post, start=False)
    log.record("923001234567", "in", "hi")
    assert log.flush() == 0 and len(log._queue) == 1
    fail[0] = False
    assert log.flush() == 1 and posted[0]["text"] == "hi" and log._queue == []


def test_photo_kept_and_replies_stay_after_it(handler, backend):
    from tests.conftest import JPEG
    handler.handle(make_msg(handler))
    q = handler.chatlog._queue
    assert q[0]["kind"] == "photo" and q[0]["media"] == JPEG and not q[0]["hold"]
    assert all(e["direction"] == "out" for e in q[1:]) and len(q) > 1


def test_forwarded_photo_is_still_shown(handler, backend):
    from tests.conftest import JPEG
    handler.handle(make_msg(handler, is_forwarded=True))
    assert handler.chatlog._queue[0]["media"] == JPEG


def test_unknown_numbers_media_is_not_downloaded(handler, backend):
    calls = []
    handler.handle(make_msg(handler, phone="971500000000", download=lambda: calls.append(1) or b""))
    assert calls == [] and handler.chatlog._queue[0]["media"] is None


def test_flush_waits_for_a_held_photo_and_sends_media_alone():
    texts, media = [], []
    log = ChatLog(lambda b: texts.extend(b), lambda meta, data: media.append((meta["text"], data)), start=False)
    log.record("923001234567", "in", "hi")
    log.record("923001234567", "in", "cap", "photo", ref="m1", hold=True)
    log.record("923001234567", "out", "reply")
    assert log.flush() == 1 and [t["text"] for t in texts] == ["hi"]          # stops at the held photo
    log.attach("m1", b"jpg")
    log.release("m1")
    assert log.flush() == 2 and media == [("cap", b"jpg")] and texts[-1]["text"] == "reply"
