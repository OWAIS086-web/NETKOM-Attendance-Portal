"""Adapter tests with real neonize protobuf objects and a mocked client (no network)."""
from types import SimpleNamespace

from neonize.events import MessageEv
from neonize.proto.Neonize_pb2 import JID

from bot.wa_adapter import resolve_sender_phone, to_incoming, to_incoming_text


def event(sender_server="s.whatsapp.net", sender="923001234567", alt=None, group=False, image=True):
    ev = MessageEv()
    src = ev.Info.MessageSource
    src.Sender.User, src.Sender.Server = sender, sender_server
    src.Chat.User, src.Chat.Server = sender, sender_server
    src.IsGroup = group
    if alt:
        src.SenderAlt.User, src.SenderAlt.Server = alt, "s.whatsapp.net"
    ev.Info.ID = "ABC"
    ev.Info.Timestamp = 1_700_000_000_000
    if image:
        ev.Message.imageMessage.mediaKey = b"k"
        ev.Message.imageMessage.fileLength = 123
        ev.Message.imageMessage.caption = "hi"
        ev.Message.imageMessage.contextInfo.isForwarded = True
    return ev


def client(pn=None):
    c = SimpleNamespace(sent=[])
    c.reply_message = lambda text, ev: c.sent.append(('reply', text))
    c.mark_read = lambda *ids, **kw: c.sent.append(('read', ids))
    c.send_chat_presence = lambda jid, state, media: c.sent.append(('presence', state.value))
    c.download_any = lambda m: b"bytes"
    def get_pn(jid):
        if pn is None:
            raise RuntimeError("no mapping")
        return JID(User=pn, Server="s.whatsapp.net")
    c.get_pn_from_lid = get_pn
    return c


def test_phone_sender_message_is_translated_and_replies(monkeypatch):
    monkeypatch.setattr("bot.wa_adapter.time.sleep", lambda s: None)
    c = client()
    m = to_incoming(c, event())
    assert (m.msg_id, m.sender_phone, m.declared_size, m.is_forwarded) == ("ABC", "923001234567", 123, True)
    assert m.timestamp == 1_700_000_000
    assert m.download() == b"bytes"
    m.reply("ok")
    m.read()
    m.typing(True)
    assert c.sent == [('presence', 0), ('reply', 'ok'), ('read', ('ABC',)), ('presence', 0)]   # "typing..." first


def test_non_image_message_ignored():
    assert to_incoming(client(), event(image=False)) is None


def test_lid_sender_resolution():
    ev = event("lid", "1234567890123")
    assert resolve_sender_phone(client(), ev.Info.MessageSource) is None
    assert resolve_sender_phone(client(pn="923001234567"), ev.Info.MessageSource) == "923001234567"
    ev = event("lid", "1234567890123", alt="923009999999")
    assert resolve_sender_phone(client(), ev.Info.MessageSource) == "923009999999"


def test_text_message_translated():
    ev = event(image=False)
    ev.Message.conversation = 'hi'
    m = to_incoming_text(client(), ev)
    assert (m.text, m.sender_phone) == ('hi', '923001234567')
    assert to_incoming_text(client(), event(image=False)) is None


def test_lookup_numbers_in_bulk(monkeypatch):
    from types import SimpleNamespace as NS
    from bot import wa_adapter
    monkeypatch.setattr(wa_adapter.time, "sleep", lambda s: None)
    calls = {"is_on": [], "info": 0}

    class Client:
        def is_on_whatsapp(self, *numbers):
            calls["is_on"].append(len(numbers))
            return [NS(Query=n, IsIn=not n.endswith("0"), JID=n) for n in numbers if not n.endswith("5")]

        def get_user_info(self, *jids):
            calls["info"] += 1
    phones = [f"9715000000{i:02d}" for i in range(90)]
    out = wa_adapter.lookup_numbers(Client(), phones)
    assert calls["is_on"] == [40, 40, 10] and calls["info"] == 3               # 3 requests for 90 numbers
    assert out["971500000001"] is True and out["971500000010"] is False
    assert "971500000005" not in out                                            # no answer: unknown, still sent to
