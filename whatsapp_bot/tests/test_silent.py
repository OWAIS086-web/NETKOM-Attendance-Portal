"""BOT_SEND_MESSAGES off: the WhatsApp client cannot send anything."""
from bot import wa_adapter


class FakeClient:
    def __init__(self):
        self.sent = []

    def send_message(self, *a, **k):
        self.sent.append(("message", a))

    def reply_message(self, *a, **k):
        self.sent.append(("reply", a))

    def send_image(self, *a, **k):
        self.sent.append(("image", a))

    def mark_read(self, *a, **k):
        self.sent.append(("read", a))


def test_silenced_client_sends_nothing():
    c = FakeClient()
    wa_adapter.silence(c)
    c.send_message("971559438551", "hi")
    c.reply_message("hi", object())
    c.send_image("x", b"", caption="")
    c.mark_read("id")
    assert c.sent == []


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("BOT_SEND_MESSAGES", raising=False)
    import importlib
    assert importlib.reload(wa_adapter).SEND_MESSAGES is False
