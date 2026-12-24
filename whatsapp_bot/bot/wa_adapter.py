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
from neonize.utils.enum import ChatPresence, ChatPresenceMedia, Presence, ReceiptType
from neonize.events import ConnectedEv, DisconnectedEv, HistorySyncEv, LoggedOutEv, MessageEv, PairStatusEv
from neonize.utils.jid import build_jid

from .config import Config
from .employees import normalize_phone
from .handler import AttendanceHandler, IncomingImage, IncomingLocation, IncomingText
from .status import write_status

log = logging.getLogger(__name__)
PN_SERVER = "s.whatsapp.net"
# Off by default: the bot sends NOTHING (no replies, reminders, HR notices, typing, blue ticks, profile changes)
# until BOT_SEND_MESSAGES=true. It still connects, reads the phone's contacts, records group photos silently and
# keeps incoming private messages for the portal's Chats page.
SEND_MESSAGES = os.getenv("BOT_SEND_MESSAGES", "false").strip().lower() in ("1", "true", "yes", "on")
SEND_METHODS = ("send_message", "send_image", "send_video", "send_audio", "send_document", "send_sticker",
                "send_contact", "send_location", "reply_message", "edit_message", "revoke_message",
                "send_reaction", "send_chat_presence", "send_presence", "mark_read", "set_profile_name",
                "set_profile_photo", "set_status_message", "send_app_state", "build_reaction")


class _Skip(Exception):
    pass


def silence(client) -> None:
    """Make every method that sends something to WhatsApp do nothing (a safety net under SEND_MESSAGES).
    The real send_message is kept as client._real_send_message, used only by a one-time send HR asked for
    (CHECKOUT_NOW_FILE)."""
    if hasattr(client, "send_message"):
        client._real_send_message = client.send_message
    for name in SEND_METHODS:
        if hasattr(client, name):
            def blocked(*_a, _name=name, **_k):
                log.info("not sent (BOT_SEND_MESSAGES is off): %s", _name)
            setattr(client, name, blocked)


CHECKOUT_NOW_FILE = "send_checkout_now"   # created by HR: send the check-out reminder once, now (even read-only)
CHECKIN_NOW_FILE = "send_checkin_now"     # ... the "check-in is missing" reminder once, now
OUTBOX_EVERY_S = 30                 # how often reminders / HR decisions are sent (a batch per run)
LOOKUP_CHUNK = 40                   # numbers per WhatsApp lookup (one request instead of one per number)


def lookup_numbers(client, phones: list[str]) -> dict[str, bool]:
    """{phone: on WhatsApp?} for many numbers, LOOKUP_CHUNK per request (a number WhatsApp did not answer for
    is left out: it is still sent to). Also loads their WhatsApp ids
    into the session, so sending to them later needs no lookup per message (which is what WhatsApp
    limits with "429 too many requests")."""
    out: dict[str, bool] = {}
    for i in range(0, len(phones), LOOKUP_CHUNK):
        chunk = phones[i:i + LOOKUP_CHUNK]
        res = client.is_on_whatsapp(*("+" + p for p in chunk))
        found = {}
        for r in res:
            digits = "".join(ch for ch in (r.Query or "") if ch.isdigit())
            if digits:
                out[digits] = bool(r.IsIn)
                if r.IsIn:
                    found[digits] = r.JID
        if found:
            try:
                client.get_user_info(*found.values())
            except Exception:   # noqa: BLE001  (only a speed-up)
                log.debug("user info lookup failed", exc_info=True)
        if i + LOOKUP_CHUNK < len(phones):
            time.sleep(random.uniform(2.0, 4.0))
    return out
def phone_contacts(client) -> dict[str, str]:
    """{phone: name} of the contacts saved on the bot phone (its address book, as WhatsApp syncs it to linked
    devices). People WhatsApp lists by LID are mapped back to their number."""
    out: dict[str, str] = {}
    for c in client.contact.get_all_contacts():
        name = (c.Info.FullName or c.Info.FirstName or "").strip()
        if not name:
            continue                       # only a WhatsApp name (push name): not saved by HR
        jid = c.JID
        if jid.Server == "lid":
            try:
                jid = client.get_pn_from_lid(jid)
            except Exception:   # noqa: BLE001
                continue
        if jid.Server == PN_SERVER and jid.User:
            out[normalize_phone(jid.User)] = name
    return out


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


TYPING_MIN_S, TYPING_MAX_S = 1.0, 2.5     # "typing..." shown before each message, longer for longer text


def show_typing(client, chat, text: str = "") -> None:
    """ "typing..." in the chat for a moment, like a person (longer text, a little longer). Cosmetic:
    never stops the message itself."""
    try:
        client.send_chat_presence(chat, ChatPresence.CHAT_PRESENCE_COMPOSING,
                                  ChatPresenceMedia.CHAT_PRESENCE_MEDIA_TEXT)
        time.sleep(min(TYPING_MAX_S, TYPING_MIN_S + len(text) / 400) + random.uniform(0, 0.4))
    except Exception:
        log.debug("typing indicator failed", exc_info=True)


def _helpers(client: NewClient, ev: MessageEv):
    """Reply (quoted, like a real chat), blue ticks and typing indicator."""
    src = ev.Info.MessageSource

    def reply(text: str) -> None:
        show_typing(client, src.Chat, text)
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
        send_sticker=None if src.IsGroup else (lambda data: client.send_sticker(src.Chat, data, passthrough=True)),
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


def history_contacts(data) -> list[tuple[str, str, float]]:
    """The private chats in a history sync (WhatsApp sends the existing chats when the QR code is scanned) where
    the person wrote to the bot at least once: [(phone, name, time of their last message)]. The name is the one
    saved on the bot phone, else the person's WhatsApp name (push name)."""
    push = {}
    for p in data.pushnames:
        push[p.ID] = p.pushname
    out = []
    for conv in data.conversations:
        user, _, server = conv.ID.partition("@")
        if server == "lid":
            user, _, server = (conv.pnJID or "").partition("@")
        if server != PN_SERVER or not user:
            continue                       # groups, broadcasts, newsletters, or a number WhatsApp hides
        phone = normalize_phone(user.split(":")[0])
        last_in = max((_ts_seconds(int(hm.message.messageTimestamp)) for hm in conv.messages
                       if not hm.message.key.fromMe), default=None)
        if not phone or last_in is None:
            continue                       # the person never wrote: the bot must not write to them first
        name = (conv.name or conv.displayName or push.get(conv.ID) or push.get(conv.pnJID or "") or "").strip()
        out.append((phone, name, last_in))
    return out


def session_chats(session_db) -> list[tuple[str, str, float]]:
    """People who wrote to the bot in a private chat, read from WhatsApp's own session store (it keeps a row for
    every message received since linking, including the chats sent at the QR scan): [(phone, name, time)].
    Chats by LID are mapped to the phone number; the name is the one saved on the bot phone, else their
    WhatsApp name. Opened read-only."""
    import sqlite3
    user = lambda jid: (jid or "").split("@")[0].split(":")[0]   # noqa: E731
    try:
        con = sqlite3.connect(f"file:{session_db}?mode=ro", uri=True)
        try:
            dev = con.execute("SELECT jid, lid FROM whatsmeow_device LIMIT 1").fetchone() or ("", "")
            ours = {user(dev[0]), user(dev[1])} - {""}
            rows = con.execute("SELECT DISTINCT chat_jid, sender_jid FROM whatsmeow_message_secrets "
                               "WHERE chat_jid LIKE '%@lid' OR chat_jid LIKE '%@s.whatsapp.net'").fetchall()
            lid_pn = dict(con.execute("SELECT lid, pn FROM whatsmeow_lid_map").fetchall())
            names = {}
            for jid, full, first, push in con.execute(
                    "SELECT their_jid, full_name, first_name, push_name FROM whatsmeow_contacts"):
                names[user(jid)] = (full or first or push or "").strip() or names.get(user(jid), "")
        finally:
            con.close()
    except sqlite3.Error as exc:
        log.warning("could not read chats from the WhatsApp session: %s", exc)
        return []
    out: dict[str, tuple[str, str, float]] = {}
    now = time.time()
    for chat, sender in rows:
        if user(sender) in ours:
            continue                                   # a message the bot sent
        u = user(chat)
        phone = normalize_phone(lid_pn.get(u, "") if chat.endswith("@lid") else u)
        if phone and phone not in ours:
            out[phone] = (phone, names.get(phone) or names.get(u, ""), now)
    return list(out.values())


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
        reply=reply, read=read, typing=typing, timestamp=_ts_seconds(ev.Info.Timestamp),
        send_image=lambda data, caption: (show_typing(client, src.Chat, caption),
                                          client.send_image(src.Chat, data, caption=caption)),
        send_sticker=lambda data: client.send_sticker(src.Chat, data, passthrough=True),   # ready-made WebP
    )


def run(cfg: Config, handler: AttendanceHandler) -> None:
    global SEND_MESSAGES
    SEND_MESSAGES = os.getenv("BOT_SEND_MESSAGES", "false").strip().lower() in ("1", "true", "yes", "on")  # after .env
    client = NewClient(str(cfg.data_dir / "whatsapp_session"))
    if not SEND_MESSAGES:
        silence(client)
        log.warning("BOT_SEND_MESSAGES is off: the bot sends no messages to anyone (read-only)")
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

    def direct(phone: str, text: str) -> None:
        """HR requests to Syed Bilal Akbar, feedback to Awais (handler.direct_send)."""
        jid = build_jid(phone)
        show_typing(client, jid, text)
        client.send_message(jid, text)
    handler.direct_send = direct

    def outbox_loop():
        """Reminders and leave decisions: ask the portal every minute while connected."""
        def send(phone: str, text: str) -> None:
            jid = build_jid(phone)
            show_typing(client, jid, text)
            client.send_message(jid, text)

        def send_image(phone: str, data: bytes, caption: str) -> None:
            jid = build_jid(phone)
            show_typing(client, jid, caption)
            client.send_image(jid, data, caption=caption)

        def send_bulk(phone: str, text: str) -> None:
            """Reminders to many people at once: plain text, no "typing..." pause."""
            client.send_message(build_jid(phone), text)
        while True:
            time.sleep(OUTBOX_EVERY_S)
            if not online.is_set():
                continue
            try:
                if handler.contacts_sync_requested():          # HR pressed "Sync" on the Saved contacts page
                    handler.sync_contacts(lambda: phone_contacts(client),
                                          lambda: session_chats(cfg.data_dir / "whatsapp_session"))
                handler.load_phone_contacts(lambda: phone_contacts(client))
                for name, now_send in ((CHECKOUT_NOW_FILE, handler.send_checkout_now),
                                       (CHECKIN_NOW_FILE, handler.send_checkin_now)):
                    trigger = cfg.data_dir / name
                    if trigger.exists():
                        trigger.unlink(missing_ok=True)      # once: never repeated by a crash or restart
                        real = getattr(client, "_real_send_message", client.send_message)
                        now_send(lambda phone, text: real(build_jid(phone), text))
                if not SEND_MESSAGES:
                    raise _Skip       # nothing is sent; reminders stay queued on the portal
                handler.run_outbox(send, send_image, lookup=lambda phones: lookup_numbers(client, phones),
                                   send_bulk=send_bulk)
            except _Skip:
                pass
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
        try:   # WhatsApp shows "typing..." only from an account that is online
            client.send_presence(Presence.AVAILABLE)
        except Exception:
            log.debug("could not set online presence", exc_info=True)
        write_status(cfg.data_dir, "connected")
        (cfg.data_dir / "login_qr.png").unlink(missing_ok=True)
        if SEND_MESSAGES:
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
                found = history_contacts(data)
                if found:
                    handler.remember_contacts(found)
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
            if not SEND_MESSAGES and not src.IsGroup:
                if text is not None and not text.from_me and text.sender_phone:
                    handler.chatlog.record(text.sender_phone, "in", text.text)   # kept for the Chats page only
                    handler.state.touch(text.sender_phone)
                return            # read-only: no reply, no check-in from a private chat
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


