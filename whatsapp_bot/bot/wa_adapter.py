"""neonize (whatsmeow) adapter: QR login, inbound photos / videos / locations / text, replies."""
from __future__ import annotations

import logging
import os
import queue
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from neonize.client import NewClient
from neonize.utils.enum import ChatPresence, ChatPresenceMedia, ReceiptType
from neonize.events import ConnectedEv, DisconnectedEv, HistorySyncEv, LoggedOutEv, MessageEv, PairStatusEv
from neonize.utils.jid import build_jid

from .config import Config
from .employees import normalize_phone
from .handler import AttendanceHandler, IncomingImage, IncomingLocation, IncomingText
from .status import write_status

log = logging.getLogger(__name__)
PN_SERVER = "s.whatsapp.net"
OUTBOX_EVERY_S = 60
SYNC_PAGE = 100            # messages asked for per request
SYNC_MAX_PAGES = 8         # a sync goes back page by page until midnight, at most this many pages
_paging: dict[str, int] = {}   # group -> pages still allowed in the running sync
_group_names: dict[str, tuple[float, str]] = {}


def group_name(client, chat) -> str:
    """The group's subject, cached for an hour."""
    key = f"{chat.User}@{chat.Server}"
    hit = _group_names.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        name = client.get_group_info(chat).GroupName.Name or ""
    except Exception:
        log.warning("could not read a group's name")
        return hit[1] if hit else ""
    _group_names[key] = (time.time(), name)
    return name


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


TYPING_MIN_S, TYPING_MAX_S = 0.6, 1.6


def _helpers(client: NewClient, ev: MessageEv):
    """Reply (quoted, like a real chat), blue ticks and typing indicator."""
    src = ev.Info.MessageSource

    def reply(text: str) -> None:
        # "typing..." for a moment first, like a person (longer text, a little longer; at most ~1.6 s)
        try:
            client.send_chat_presence(src.Chat, ChatPresence.CHAT_PRESENCE_COMPOSING,
                                      ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT)
            time.sleep(min(TYPING_MAX_S, TYPING_MIN_S + len(text) / 600) + random.uniform(0, 0.3))
        except Exception:   # cosmetic
            log.debug("typing indicator failed", exc_info=True)
        client.reply_message(text, ev)

    def read() -> None:
        client.mark_read(ev.Info.ID, chat=src.Chat, sender=src.Sender, receipt=ReceiptType.READ)

    def typing(on: bool) -> None:
        client.send_chat_presence(src.Chat, ChatPresence.CHAT_PRESENCE_COMPOSING if on
                                  else ChatPresence.CHAT_PRESENCE_PAUSED, ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT)

    return reply, read, typing


def to_incoming(client: NewClient, ev: MessageEv) -> IncomingImage | None:
    """Photo, video, or round video note."""
    m = ev.Message
    img, is_video = m.imageMessage, False
    if not img.mediaKey:
        for vid in (m.videoMessage, m.ptvMessage):
            if vid.mediaKey:
                img, is_video = vid, True
                break
        else:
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
        caption=getattr(img, "caption", ""),
        download=lambda: client.download_any(ev.Message),
        reply=reply, read=read, typing=typing,
        is_video=is_video,
        duration_s=int(img.seconds) if is_video else 0,
        group_name=group_name(client, src.Chat) if src.IsGroup and not src.IsFromMe else "",
    )


def start_of_today() -> float:
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def history_images(client, data, handler, more=None):
    """Group photos inside a history sync (asked for by "Sync today", or sent at linking):
    [IncomingImage]. Every group message seen is remembered as an anchor. more(chat_jid, oldest)
    is called with the oldest message of each group batch, to page further back."""
    out = []
    for conv in data.conversations:
        user, _, server = conv.ID.partition("@")
        if server != "g.us":
            continue
        chat = build_jid(user, server)
        name = None
        oldest = None
        for hm in conv.messages:
            wm = hm.message
            ts = _ts_seconds(int(wm.messageTimestamp))
            if wm.key.ID and (oldest is None or ts < oldest[1]):
                oldest = (wm.key.ID, ts, bool(wm.key.fromMe))
        if more and oldest:
            more(conv.ID, chat, oldest)
        for hm in conv.messages:
            wm = hm.message
            ts = _ts_seconds(int(wm.messageTimestamp))
            handler.state.remember_group_msg(conv.ID, wm.key.ID, ts, bool(wm.key.fromMe))
            img = wm.message.imageMessage
            if not img.mediaKey or wm.key.fromMe:
                continue
            name = group_name(client, chat) if name is None else name
            if not handler.watched(name):
                break
            out.append(IncomingImage(
                msg_id=wm.key.ID, sender_phone=None, timestamp=ts, is_group=True, from_me=False,
                is_forwarded=bool(img.contextInfo.isForwarded), declared_size=int(img.fileLength),
                caption=img.caption, download=(lambda m=wm.message: client.download_any(m)),
                reply=lambda _t: None, group_name=name))
    return out


def session_anchor(session_db, chat_key: str) -> tuple[str, float, bool] | None:
    """Fallback anchor when the bot has not seen a message in the group itself (e.g. right after
    an update): the newest message id WhatsApp's own session store recorded for that chat (it
    keeps one row per received message, in arrival order). Opened read-only."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{session_db}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT message_id, sender_jid, our_jid FROM whatsmeow_message_secrets "
                              "WHERE chat_jid=? ORDER BY rowid DESC LIMIT 1", (chat_key,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    msg_id, sender, ours = row
    return msg_id, time.time(), sender.split("@")[0].split(":")[0] == (ours or "").split("@")[0].split(":")[0]


def sync_groups(client, handler, api, session_db=None) -> str:
    """Ask the phone for the watched groups' messages before the newest one the bot knows there;
    the answers (HistorySyncEv) page further back until midnight (see history_images)."""
    asked, missing = [], []
    for g in client.get_joined_groups():
        name = g.GroupName.Name or ""
        if not handler.watched(name):
            continue
        key = f"{g.JID.User}@{g.JID.Server}"
        anchor = handler.state.group_anchor(key) or (session_anchor(session_db, key) if session_db else None)
        if anchor is None:
            missing.append(name)
            continue
        msg_id, ts, from_me = anchor
        _paging[key] = SYNC_MAX_PAGES - 1
        client.request_history_sync(g.JID, msg_id, from_me, int(ts * 1000), count=SYNC_PAGE)
        asked.append(name)
    note = (f"Asked WhatsApp for today's photos in: {', '.join(asked)}. They appear within a few minutes. "
            if asked else "")
    if missing:
        note += (f"No message seen yet in {', '.join(missing)}: once anyone posts there, press Sync again. ")
    if not asked and not missing:
        note = "The bot's number is not a member of the watched group (check the name on the WhatsApp bot page)."
    return note.strip()


def to_incoming_location(client: NewClient, ev: MessageEv) -> IncomingLocation | None:
    m = ev.Message
    if m.HasField("locationMessage"):
        loc, place = m.locationMessage, bool(m.locationMessage.name or m.locationMessage.address)
    elif m.HasField("liveLocationMessage"):
        loc, place = m.liveLocationMessage, False
    else:
        return None
    src = ev.Info.MessageSource
    reply, read, _ = _helpers(client, ev)
    return IncomingLocation(
        msg_id=ev.Info.ID,
        sender_phone=None if src.IsGroup or src.IsFromMe else resolve_sender_phone(client, src),
        lat=float(loc.degreesLatitude), lon=float(loc.degreesLongitude),
        timestamp=_ts_seconds(ev.Info.Timestamp),
        is_group=bool(src.IsGroup), from_me=bool(src.IsFromMe),
        is_forwarded=bool(loc.contextInfo.isForwarded), is_place=place,
        reply=reply, read=read,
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
        send_image=lambda data, caption: client.send_image(src.Chat, data, caption=caption),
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

    online = threading.Event()

    def outbox_loop():
        """Reminders and leave decisions: ask the portal every minute while connected."""
        def send(phone: str, text: str) -> None:
            client.send_message(build_jid(phone), text)

        def send_image(phone: str, data: bytes, caption: str) -> None:
            client.send_image(build_jid(phone), data, caption=caption)
        while True:
            time.sleep(OUTBOX_EVERY_S)
            if not online.is_set():
                continue
            try:
                handler.run_outbox(send, send_image)
            except Exception:
                log.exception("outbox run failed")
            req = handler.sync_request
            if req:
                try:
                    note = sync_groups(client, handler, handler.api, cfg.data_dir / "whatsapp_session")
                except Exception as exc:
                    log.exception("group sync failed")
                    note = f"Sync failed: {exc}"
                log.info("group sync: %s", note)
                try:
                    handler.api.group_sync_done(req, note)
                    handler.sync_request = None
                except Exception:
                    log.warning("could not report the group sync")

    threading.Thread(target=outbox_loop, name="outbox", daemon=True).start()

    @client.event(ConnectedEv)
    def _connected(_c, _ev):
        log.info("WhatsApp connected")
        online.set()
        write_status(cfg.data_dir, "connected")
        (cfg.data_dir / "login_qr.png").unlink(missing_ok=True)
        threading.Thread(target=set_name, name="profile-name", daemon=True).start()

    def set_name():
        """WhatsApp profile name = the bot name from the portal, photo = the logo (each only when it changed)."""
        from .handler import LOGO
        photo_mark = cfg.data_dir / "profile_photo.txt"
        try:
            stamp = f"{LOGO.stat().st_size}:{int(LOGO.stat().st_mtime)}"
            if not (photo_mark.exists() and photo_mark.read_text(encoding="utf-8").strip() == stamp):
                client.set_profile_photo(LOGO.read_bytes())
                photo_mark.write_text(stamp, encoding="utf-8")
                log.info("WhatsApp profile photo set to the logo")
        except Exception as exc:   # noqa: BLE001
            log.warning("could not set the WhatsApp profile photo: %s", exc)
        mark = cfg.data_dir / "profile_name.txt"
        try:
            name = handler.bot_name()
            if mark.exists() and mark.read_text(encoding="utf-8").strip() == name:
                return
            client.set_profile_name(name)
            mark.write_text(name, encoding="utf-8")
            log.info("WhatsApp profile name set to %r", name)
        except Exception as exc:   # noqa: BLE001  (a name is nice to have, never stop the bot for it)
            log.warning("could not set the WhatsApp profile name: %s", exc)

    @client.event(DisconnectedEv)
    def _disconnected(_c, _ev):
        online.clear()
        log.warning("WhatsApp disconnected (will auto-reconnect)")
        write_status(cfg.data_dir, "disconnected")

    @client.event(PairStatusEv)
    def _paired(_c, ev):
        log.info("Paired WhatsApp account %s", ev.ID.User[-4:].rjust(len(ev.ID.User), "*"))

    @client.event(LoggedOutEv)
    def _logged_out(_c, _ev):
        online.clear()
        log.warning("WhatsApp session logged out from the phone")
        write_status(cfg.data_dir, "logged_out")

    def more(key, chat, oldest):
        """Page back while a sync runs and the batch has not reached midnight yet."""
        if _paging.get(key, 0) > 0 and oldest[1] >= start_of_today():
            _paging[key] -= 1
            log.info("group sync: fetching earlier messages (before %s)", time.strftime("%H:%M", time.localtime(oldest[1])))
            client.request_history_sync(chat, oldest[0], oldest[2], int(oldest[1] * 1000), count=SYNC_PAGE)
        else:
            _paging.pop(key, None)

    # WhatsApp delivers events one at a time: anything slow done right in an event handler holds
    # up every later message. So the handlers only hand the work over and return at once:
    #   chats   one thread, in order: text replies (fast; never wait behind photos)
    #   media   one thread: photos / videos sent to the bot (face check, a few seconds each)
    #   history one thread: re-reading today's group photos after a start or "Sync today"
    chats = ThreadPoolExecutor(max_workers=1, thread_name_prefix="chats")
    media = ThreadPoolExecutor(max_workers=1, thread_name_prefix="media")
    history: queue.Queue = queue.Queue()

    def history_worker():
        while True:
            c, data = history.get()
            try:
                for incoming in history_images(c, data, handler, more):
                    with gate:
                        status = handler.handle(incoming)
                    log.info("history group photo %s: %s", incoming.msg_id[-6:], status)
            except Exception:
                log.exception("error while reading a history sync")

    threading.Thread(target=history_worker, name="history", daemon=True).start()

    @client.event(HistorySyncEv)
    def _history(c, ev):
        history.put((c, ev.Data))

    @client.event(MessageEv)
    def _message(c, ev):
        try:
            src = ev.Info.MessageSource
            if src.IsGroup:
                handler.state.remember_group_msg(f"{src.Chat.User}@{src.Chat.Server}", ev.Info.ID,
                                                 _ts_seconds(ev.Info.Timestamp), bool(src.IsFromMe))
            text = to_incoming_text(c, ev)
            if text is not None:
                chats.submit(_guard, handler.handle_text, text)
                return
        except Exception:
            log.exception("error while handling WhatsApp event")
            return
        media.submit(_media, c, ev)

    def _guard(fn, *args):
        try:
            fn(*args)
        except Exception:
            log.exception("error while handling WhatsApp event")

    def _media(c, ev):
        try:
            incoming = to_incoming(c, ev)
            if incoming is not None:
                with gate:
                    handler.handle(incoming)
                return
            where = to_incoming_location(c, ev)
            if where is not None:
                with gate:   # may process a kept video
                    handler.handle_location(where)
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


