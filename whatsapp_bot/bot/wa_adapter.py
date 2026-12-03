"""neonize (whatsmeow) adapter: QR login, inbound image messages, replies."""
from __future__ import annotations

import logging
import os
import threading

from neonize.client import NewClient
from neonize.utils.enum import ChatPresence, ChatPresenceMedia, ReceiptType
from neonize.events import ConnectedEv, DisconnectedEv, LoggedOutEv, MessageEv, PairStatusEv

from .config import Config
from .employees import normalize_phone
from .handler import AttendanceHandler, IncomingImage, IncomingText
from .status import write_status

log = logging.getLogger(__name__)
PN_SERVER = "s.whatsapp.net"


def _ts_seconds(ts: int) -> float:
    return ts / 1000.0 if ts > 10**11 else float(ts)


def resolve_sender_phone(client, source) -> str | None:
    """Return the sender's phone digits. New WhatsApp accounts may be addressed by
    LID (@lid); map those back to a phone number via SenderAlt or the local store."""
    sender = source.Sender
    if sender.Server == PN_SERVER:
        return normalize_phone(sender.User)
    alt = source.SenderAlt
    if alt.User and alt.Server == PN_SERVER:
        return normalize_phone(alt.User)
    try:
        pn = client.get_pn_from_lid(sender)
        if pn.User:
            return normalize_phone(pn.User)
    except Exception:
        log.warning("could not resolve LID to a phone number")
    return None


def _helpers(client: NewClient, ev: MessageEv):
    """Reply (quoted, like a real chat), blue ticks and typing indicator."""
    src = ev.Info.MessageSource

    def reply(text: str) -> None:
        client.reply_message(text, ev)

    def read() -> None:
        client.mark_read(ev.Info.ID, chat=src.Chat, sender=src.Sender, receipt=ReceiptType.READ)

    def typing(on: bool) -> None:
        client.send_chat_presence(src.Chat, ChatPresence.CHAT_PRESENCE_COMPOSING if on
                                  else ChatPresence.CHAT_PRESENCE_PAUSED, ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT)

    return reply, read, typing


def to_incoming(client: NewClient, ev: MessageEv) -> IncomingImage | None:
    img = ev.Message.imageMessage
    if not img.mediaKey:  # not an image message
        return None
    src = ev.Info.MessageSource
    reply, read, typing = _helpers(client, ev)
    return IncomingImage(
        msg_id=ev.Info.ID,
        sender_phone=None if src.IsGroup or src.IsFromMe else resolve_sender_phone(client, src),
        timestamp=_ts_seconds(ev.Info.Timestamp),
        is_group=bool(src.IsGroup),
        from_me=bool(src.IsFromMe),
        is_forwarded=bool(img.contextInfo.isForwarded),
        declared_size=int(img.fileLength),
        caption=img.caption,
        download=lambda: client.download_any(ev.Message),
        reply=reply, read=read, typing=typing,
    )


def to_incoming_text(client: NewClient, ev: MessageEv) -> IncomingText | None:
    text = ev.Message.conversation or ev.Message.extendedTextMessage.text
    if not text:
        return None
    src = ev.Info.MessageSource
    reply, read, typing = _helpers(client, ev)
    return IncomingText(
        msg_id=ev.Info.ID,
        sender_phone=None if src.IsGroup or src.IsFromMe else resolve_sender_phone(client, src),
        text=text, is_group=bool(src.IsGroup), from_me=bool(src.IsFromMe),
        reply=reply, read=read, typing=typing,
    )

def run(cfg: Config, handler: AttendanceHandler) -> None:
    client = NewClient(str(cfg.data_dir / "whatsapp_session"))
    # one worker per message would let a burst of images overload the AI backend
    gate = threading.Semaphore(2)

    @client.qr
    def _qr(_c, data: bytes):
        """Save the QR as a PNG (always works) and print it if the console allows."""
        import segno
        qr = segno.make_qr(data)
        import base64, io
        buf = io.BytesIO()
        qr.save(buf, kind="png", scale=8, border=2)
        write_status(cfg.data_dir, "qr", qr_png=base64.b64encode(buf.getvalue()).decode())
        png = cfg.data_dir / "login_qr.png"
        qr.save(str(png), scale=8)
        log.warning("Scan the QR code with the bot phone (Linked devices). Image saved at %s", png)
        try:
            qr.terminal(compact=True)
        except UnicodeEncodeError:
            pass

    @client.event(ConnectedEv)
    def _connected(_c, _ev):
        log.info("WhatsApp connected")
        write_status(cfg.data_dir, "connected")
        (cfg.data_dir / "login_qr.png").unlink(missing_ok=True)

    @client.event(DisconnectedEv)
    def _disconnected(_c, _ev):
        log.warning("WhatsApp disconnected (will auto-reconnect)")
        write_status(cfg.data_dir, "disconnected")

    @client.event(PairStatusEv)
    def _paired(_c, ev):
        log.info("Paired WhatsApp account %s", ev.ID.User[-4:].rjust(len(ev.ID.User), "*"))

    @client.event(LoggedOutEv)
    def _logged_out(_c, _ev):
        log.warning("WhatsApp session logged out from the phone")
        write_status(cfg.data_dir, "logged_out")

    @client.event(MessageEv)
    def _message(c, ev):
        try:
            incoming = to_incoming(c, ev)
            if incoming is not None:
                with gate:
                    handler.handle(incoming)
                return
            text = to_incoming_text(c, ev)
            if text is not None:
                handler.handle_text(text)
        except Exception:
            log.exception("error while handling WhatsApp event")

    for f in cfg.data_dir.glob("whatsapp_session*"):
        try:
            os.chmod(f, 0o600)  # session file holds WhatsApp credentials
        except OSError:
            pass
    write_status(cfg.data_dir, "starting")
    log.info("Starting WhatsApp client; scan the QR code with the dedicated bot phone if shown")
    client.connect()   # prints QR in the terminal on first run, then blocks


