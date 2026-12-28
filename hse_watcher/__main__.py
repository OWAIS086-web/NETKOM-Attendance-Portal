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
from neonize.events import ConnectedEv, DisconnectedEv, LoggedOutEv, MessageEv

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
        if int(img.fileLength or 0) > MAX_BYTES:
            return
        try:
            data = client.download_any(ev.Message)
        except Exception:   # noqa: BLE001
            log.exception("could not download photo %s", ev.Info.ID)
            return
        if not data:
            return
        meta = {"msg_id": ev.Info.ID, "sender": sender_of(ev), "caption": img.caption or "", "group_name": gname,
                "taken_at": str(_ts(ev.Info.Timestamp))}
        try:
            send(data, meta)
        except Exception:   # noqa: BLE001  portal down / restarting: keep it and send it later
            log.warning("portal not reachable; photo %s kept to send later", ev.Info.ID)
            safe = "".join(ch for ch in ev.Info.ID if ch.isalnum())[:64] or str(time.time_ns())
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
            m = ev.Message
            if m.imageMessage.mediaKey:
                work.submit(post_photo, ev, m.imageMessage, gname)
                return
            text = m.conversation or m.extendedTextMessage.text
            if text and not src.IsFromMe:
                work.submit(post_names, ev, text)
        except Exception:   # noqa: BLE001
            log.exception("error handling a message")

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
