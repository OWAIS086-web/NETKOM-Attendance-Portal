"""HSE AI's WhatsApp watcher: a second linked device on the bot phone, separate from Rehnuma.

It reads ONLY the HSE group (HSE_GROUP, default "UAE NETKOM HSE PROGRAM"): photos go to the portal's
/api/hse/ingest, the names people write under them to /api/hse/ingest/names. It is silent: every method
that could send something to WhatsApp (messages, read ticks, typing, presence) is switched off below, and
private chats and other groups are ignored.

Run by the portal (backend/hse/wa.py) with the bot's Python (it has neonize):  python -m hse_watcher
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from neonize.client import NewClient
from neonize.events import ConnectedEv, DisconnectedEv, HistorySyncEv, LoggedOutEv, MessageEv
from neonize.utils.jid import build_jid

DATA = Path(os.environ.get("HSE_DATA_DIR", Path(__file__).resolve().parents[1] / "backend" / "data" / "hse" /
                           "whatsapp"))
DATA.mkdir(parents=True, exist_ok=True)
GROUP = os.environ.get("HSE_GROUP", "UAE NETKOM HSE PROGRAM").strip()
API = os.environ.get("HSE_API_URL", "http://127.0.0.1:8000").rstrip("/")
KEY = os.environ.get("DEVICE_API_KEY", "")
MAX_BYTES = 15 * 1024 * 1024
SPOOL = DATA / "spool"            # photos the portal could not take yet (it was down): sent again later
SPOOL.mkdir(exist_ok=True)
RETRY_S = 60
HISTORY_DAYS = float(os.environ.get("HSE_HISTORY_DAYS", "90"))  # photos older than this in WhatsApp history are skipped
BACKFILL_DONE = DATA / "backfill_done"   # the one-time fetch of the group's older photos has run (delete to run again)
BACKFILL_PAGE = 100                       # messages asked for per page
BACKFILL_MAX_PAGES = 200                  # safety stop
BACKFILL_WAIT_S = 120                     # no new page from the phone for this long: stop
ANCHORS = DATA / "anchors.json"      # newest / oldest group message seen: where "Fetch older photos" starts
SYNC_FILE = DATA / "sync_request"    # created by the portal: ask the phone for the group's earlier photos
SEND_METHODS = ("send_message", "send_image", "send_video", "send_audio", "send_document", "send_sticker",
                "send_contact", "send_location", "reply_message", "edit_message", "revoke_message",
                "send_reaction", "send_chat_presence", "send_presence", "mark_read", "set_profile_name",
                "set_profile_photo", "set_status_message", "send_app_state", "build_reaction")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("hse_watcher")
_names: dict[str, tuple[float, str]] = {}
_status: dict = {}


def write_status(state: str, **extra) -> None:
    _status.update(state=state, updated=time.time(), **extra)
    if state != "qr":
        _status.pop("qr_png", None)
    tmp = DATA / "status.tmp"
    tmp.write_text(json.dumps(_status), encoding="utf-8")
    os.replace(tmp, DATA / "status.json")


def silence(client) -> None:
    """HSE AI never writes in WhatsApp: no messages, no blue ticks, no typing, no online status."""
    for name in SEND_METHODS:
        if hasattr(client, name):
            setattr(client, name, lambda *_a, _n=name, **_k: log.debug("blocked: %s", _n))


def is_hse_group(name: str) -> bool:
    return bool(name) and name.strip().casefold() == GROUP.casefold()


def group_name(client, chat) -> str:
    key = f"{chat.User}@{chat.Server}"
    hit = _names.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        name = client.get_group_info(chat).GroupName.Name or ""
    except Exception:   # noqa: BLE001
        return hit[1] if hit else ""
    _names[key] = (time.time(), name)
    return name


def _ts(ts: int) -> float:
    return ts / 1000.0 if ts > 10**11 else float(ts)


def sender_of(ev) -> str:
    src = ev.Info.MessageSource
    push = (getattr(ev.Info, "Pushname", "") or "").strip()
    return push or src.Sender.User or ""


_anchor_lock = threading.Lock()


def anchors() -> dict:
    try:
        return json.loads(ANCHORS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember(chat: str, msg_id: str, ts: float, from_me: bool) -> None:
    """Keep the newest and oldest message seen in the group (anchors for asking the phone for history)."""
    if not msg_id:
        return
    with _anchor_lock:
        data = anchors()
        a = data.setdefault(chat, {})
        if not a.get("newest") or ts > a["newest"][1]:
            a["newest"] = [msg_id, ts, from_me]
        if not a.get("oldest") or ts < a["oldest"][1]:
            a["oldest"] = [msg_id, ts, from_me]
        tmp = ANCHORS.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, ANCHORS)


def session_anchor(chat: str):
    """When nothing was seen live yet: the newest group message in HSE's own WhatsApp session store (read-only)."""
    import sqlite3
    try:
        con = sqlite3.connect(f"file:{DATA / 'session.sqlite3'}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT message_id, sender_jid, our_jid FROM whatsmeow_message_secrets WHERE chat_jid=? "
                              "ORDER BY rowid DESC LIMIT 1", (chat,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    me = lambda j: (j or "").split("@")[0].split(":")[0]   # noqa: E731
    return [row[0], time.time(), me(row[1]) == me(row[2])]


def main() -> None:
    if not KEY:
        log.error("DEVICE_API_KEY is not set; cannot send photos to the portal")
        raise SystemExit(2)
    api = httpx.Client(base_url=API, headers={"X-API-Key": KEY}, timeout=60)
    client = NewClient(str(DATA / "session.sqlite3"))
    silence(client)
    work = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hse")

    @client.qr
    def _qr(_c, data: bytes):
        import segno
        buf = io.BytesIO()
        segno.make_qr(data).save(buf, kind="png", scale=8, border=2)
        write_status("qr", qr_png=base64.b64encode(buf.getvalue()).decode())
        log.warning("Scan the HSE QR code on the portal (HSE AI > WhatsApp) with the bot phone")

    @client.event(ConnectedEv)
    def _connected(_c, _ev):
        found = None
        try:
            found = any(is_hse_group(g.GroupName.Name or "") for g in client.get_joined_groups())
        except Exception:   # noqa: BLE001
            log.warning("could not list groups")
        write_status("connected", group_found=found)
        log.info("HSE watcher connected; watching group %r (found: %s)", GROUP, found)

    @client.event(DisconnectedEv)
    def _disconnected(_c, _ev):
        write_status("disconnected")

    @client.event(LoggedOutEv)
    def _logged_out(_c, _ev):
        write_status("logged_out")

    def send(data: bytes, meta: dict) -> None:
        r = api.post("/api/hse/ingest", files={"file": ("photo.jpg", data, "image/jpeg")}, data=meta)
        r.raise_for_status()
        log.info("photo %s sent to HSE AI (%s)", meta["msg_id"], r.json())

    def post_photo(ev, img, gname):
        take_photo(ev.Message, img, ev.Info.ID, sender_of(ev), _ts(ev.Info.Timestamp), gname)

    def take_photo(message, img, msg_id, sender, ts, gname):
        if int(img.fileLength or 0) > MAX_BYTES:
            return
        try:
            data = client.download_any(message)
        except Exception:   # noqa: BLE001  (old media can be gone from WhatsApp's servers)
            log.warning("could not download photo %s", msg_id)
            return
        if not data:
            return
        meta = {"msg_id": msg_id, "sender": sender, "caption": img.caption or "", "group_name": gname,
                "taken_at": str(ts)}

        try:
            send(data, meta)
        except Exception:   # noqa: BLE001  portal down / restarting: keep it and send it later
            log.warning("portal not reachable; photo %s kept to send later", msg_id)
            safe = "".join(ch for ch in msg_id if ch.isalnum())[:64] or str(time.time_ns())
            (SPOOL / f"{safe}.jpg").write_bytes(data)
            (SPOOL / f"{safe}.json").write_text(json.dumps(meta), encoding="utf-8")

    def resend_loop():
        while True:
            time.sleep(RETRY_S)
            for meta_file in sorted(SPOOL.glob("*.json")):
                photo = meta_file.with_suffix(".jpg")
                try:
                    send(photo.read_bytes(), json.loads(meta_file.read_text(encoding="utf-8")))
                except FileNotFoundError:
                    meta_file.unlink(missing_ok=True)
                except Exception:   # noqa: BLE001  still down: try again next round
                    break
                else:
                    photo.unlink(missing_ok=True)
                    meta_file.unlink(missing_ok=True)
    threading.Thread(target=resend_loop, name="hse-resend", daemon=True).start()

    def post_names(ev, text):
        try:
            api.post("/api/hse/ingest/names", json={"sender": sender_of(ev), "text": text[:2000],
                                                    "at": _ts(ev.Info.Timestamp)}).raise_for_status()
        except Exception:   # noqa: BLE001
            log.warning("could not send names for %s", ev.Info.ID)

    @client.event(MessageEv)
    def _message(c, ev):
        try:
            src = ev.Info.MessageSource
            if not src.IsGroup:
                return                            # private chats: never read, never answered
            gname = group_name(c, src.Chat)
            if not is_hse_group(gname):
                return                            # any other group: ignored
            ts = _ts(ev.Info.Timestamp)
            remember(f"{src.Chat.User}@{src.Chat.Server}", ev.Info.ID, ts, bool(src.IsFromMe))
            fill_gap(src.Chat, ev.Info.ID, ts, bool(src.IsFromMe))
            m = ev.Message
            if m.imageMessage.mediaKey:
                work.submit(post_photo, ev, m.imageMessage, gname)
                return
            text = m.conversation or m.extendedTextMessage.text
            if text and not src.IsFromMe:
                work.submit(post_names, ev, text)
        except Exception:   # noqa: BLE001
            log.exception("error handling a message")

    @client.event(HistorySyncEv)
    def _history(c, ev):
        """WhatsApp sends history when the device links, after time offline, and when asked ("Fetch older
        photos"): the HSE group's photos in it are checked like live ones (the portal skips ones it has)."""
        try:
            found = 0
            since = time.time() - HISTORY_DAYS * 86400
            oldest = None                    # oldest message of the HSE group in this batch: where the next page starts
            group_msgs = 0
            for conv in ev.Data.conversations:
                user, _, server = conv.ID.partition("@")
                if server != "g.us":
                    continue
                gname = group_name(c, build_jid(user, server))
                if not is_hse_group(gname):
                    continue
                for hm in conv.messages:
                    wm = hm.message
                    ts = _ts(int(wm.messageTimestamp))
                    remember(conv.ID, wm.key.ID, ts, bool(wm.key.fromMe))
                    group_msgs += 1
                    if wm.key.ID and (oldest is None or ts < oldest[2]):
                        oldest = (build_jid(user, server), wm.key.ID, ts, bool(wm.key.fromMe))
                    img = wm.message.imageMessage
                    if img.mediaKey and ts >= since:
                        sender = (wm.pushName or "").strip() or (wm.key.participant or wm.participant).split("@")[0]
                        work.submit(take_photo, wm.message, img, wm.key.ID, sender, ts, gname)
                        found += 1
            log.info("history batch (type %s): %d chat(s), %d HSE group message(s), %d photo(s)%s",
                     int(ev.Data.syncType), len(ev.Data.conversations), group_msgs, found,
                     f", oldest {time.ctime(oldest[2])}" if oldest else "")
            if _backfill["active"] and oldest is not None:      # batches of other chats: keep waiting for the group's
                backfill_page(oldest, found, since)
            elif found:
                log.info("history: %d photo(s) from the HSE group", found)
                note(f"Received {found} photo(s) from WhatsApp history.")
        except Exception:   # noqa: BLE001
            log.exception("error reading WhatsApp history")

    def note(text):
        write_status(_status.get("state", "connected"), sync_note=text, group_found=_status.get("group_found"))

    def backfill_page(oldest, found, since):
        """One page of the one-time fetch arrived: count its photos, then ask for the page before it, until the
        page reaches HISTORY_DAYS back, the group's start, or the safety stop."""
        b = _backfill
        b["photos"] += found
        b["pages"] += 1
        b["last"] = time.time()
        back = time.strftime("%d %b %Y", time.localtime(oldest[2])) if oldest else None
        if oldest[1] in b["asked"] or oldest[2] <= b["stop"] or b["pages"] >= BACKFILL_MAX_PAGES:
            finish_backfill(f"Older photos fetched: {b['photos']} photo(s) from the group"
                            + (f", back to {back}" if back else "") + ". Now checking new photos as they come.")
            return
        b["asked"].add(oldest[1])
        note(f"Fetching older photos… {b['photos']} so far, back to {back}.")
        try:
            client.request_history_sync(oldest[0], oldest[1], oldest[3], int(oldest[2] * 1000), count=BACKFILL_PAGE)
        except Exception:   # noqa: BLE001
            finish_backfill(f"Stopped after {b['photos']} photo(s): WhatsApp refused the next page. Press Fetch again.",
                            done=False)

    def covered_until():
        """Up to when the group's history has been fetched (the newest message a finished fetch started from)."""
        try:
            return float(json.loads(BACKFILL_DONE.read_text(encoding="utf-8")).get("from_ts") or 0)
        except (OSError, ValueError):
            return None

    def finish_backfill(text, done=True):
        b = _backfill
        b["active"] = False
        if done:
            prev = covered_until() or 0
            BACKFILL_DONE.write_text(json.dumps({"at": time.time(), "photos": b["photos"],
                                                 "from_ts": max(prev, b["from_ts"])}), encoding="utf-8")
        log.info("older photos: %s", text)
        note(text)

    def start_backfill(anchor=None, stop_ts=None) -> str:
        """Page back through the group from `anchor` (chat, id, ts, from_me), else the newest message known, down to
        stop_ts (default HISTORY_DAYS back). Photos the portal already has are skipped there."""
        _backfill.update(active=True, photos=0, pages=0, asked=set(), last=time.time(),
                         stop=stop_ts if stop_ts is not None else time.time() - HISTORY_DAYS * 86400)
        text = ask_history(anchor)
        if not text.startswith("Asked"):
            _backfill["active"] = False
            return text
        return f"Fetching the group's older photos (up to {HISTORY_DAYS:g} days back), one time. This takes a few minutes."

    def fill_gap(chat, msg_id, ts, from_me):
        """A new message in the group: if older messages may be missing before it (posted before HSE AI was linked,
        or while it was off), fetch back from this message to where the last fetch began. Once per start."""
        b = _backfill
        if b["active"] or b["gap_checked"]:
            return
        b["gap_checked"] = True
        done = covered_until()
        if done is not None and ts - done < 60:
            return
        text = start_backfill((chat, msg_id, ts, from_me), stop_ts=done if done else None)
        log.info("new group message, fetching what came before it: %s", text)
        note(text)

    def sync_loop():
        while True:
            time.sleep(5)
            b = _backfill
            if b["active"] and time.time() - b["last"] > BACKFILL_WAIT_S:
                if b["pages"]:                    # the phone answered, then sent nothing older: that is the group's start
                    finish_backfill(f"Older photos fetched: {b['photos']} photo(s) from the group (everything the phone "
                                    "has). Now checking new photos as they come.")
                else:
                    finish_backfill("No answer from the bot phone for the group's older photos. Keep the phone online "
                                    "with WhatsApp open, then press Fetch older photos again.", done=False)
            if SYNC_FILE.exists():
                SYNC_FILE.unlink(missing_ok=True)
                text = start_backfill() if not b["active"] else "Already fetching older photos…"
                log.info("fetch older photos: %s", text)
                note(text)
            elif (not BACKFILL_DONE.exists() and not b["active"] and not b["tried"]
                  and _status.get("state") == "connected"):
                b["tried"] = True                  # once per start, automatically, until it has finished
                text = start_backfill()
                log.info("one-time fetch of older photos: %s", text)
                note(text)
    _backfill = {"active": False, "tried": False, "gap_checked": False, "photos": 0, "pages": 0, "asked": set(),
                 "last": 0.0, "stop": 0.0, "from_ts": 0.0}
    threading.Thread(target=sync_loop, name="hse-sync", daemon=True).start()

    def ask_history(start=None) -> str:
        if start:
            jid, msg_id, ts, from_me = start
        else:
            try:
                group = next((g for g in client.get_joined_groups() if is_hse_group(g.GroupName.Name or "")), None)
            except Exception:   # noqa: BLE001
                return "Could not reach WhatsApp. Try again in a minute."
            if group is None:
                return f"The bot phone is not in a group named \"{GROUP}\"."
            jid, key = group.JID, f"{group.JID.User}@{group.JID.Server}"
            anchor = anchors().get(key, {}).get("newest")
            if not anchor:                       # from WhatsApp's own store: its time is not known, so it covers nothing
                anchor = session_anchor(key)
                if anchor:
                    anchor = [anchor[0], 0.0, anchor[2]]
            if not anchor:
                return ("No message seen in the group yet since HSE AI was linked. As soon as anyone posts there, the "
                        "older photos are fetched by themselves.")
            msg_id, ts, from_me = anchor
        _backfill["from_ts"] = ts
        try:
            client.request_history_sync(jid, msg_id, from_me, int((ts or time.time()) * 1000), count=BACKFILL_PAGE)
        except Exception:   # noqa: BLE001
            return "WhatsApp refused the request. Make sure the bot phone is online, then try again."
        return "Asked the phone for the group's earlier photos. They appear on Site photos within a few minutes."

    for f in DATA.glob("session*"):
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
    write_status("starting")
    threading.current_thread().name = "hse-watcher"
    client.connect()


if __name__ == "__main__":
    main()
