"""Email alerts: WhatsApp bot stopped, WhatsApp unlinked or disconnected, disk space low.

One background thread per API process checks every ALERT_INTERVAL_S seconds, but only the
process holding a lock file actually runs the checks, so several workers never send the same
email twice. An email goes out when a problem starts, again every ALERT_REPEAT_HOURS while it
lasts, and once when it is resolved. A stopped bot is also restarted automatically (at most
every 5 minutes) when it is supposed to be running.

Settings (environment): SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM,
SMTP_SECURITY (starttls | ssl | none), ALERT_EMAILS (comma separated), ALERT_INTERVAL_S (60),
ALERT_REPEAT_HOURS (6), DISK_MIN_FREE_GB (5), DISK_MIN_FREE_PCT (10), BOT_DISCONNECTED_MIN (10).
"""
import json
import logging
import os
import shutil
import smtplib
import socket
import ssl
import threading
import time
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException

from . import whatsapp_ctl
from .config import DATA_DIR
from .security import current_hr

log = logging.getLogger("netkom.alerts")

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM = os.getenv("SMTP_FROM") or SMTP_USER
SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").lower()
ALERT_EMAILS = [e.strip() for e in os.getenv("ALERT_EMAILS", "").split(",") if e.strip()]
INTERVAL_S = int(os.getenv("ALERT_INTERVAL_S", "60"))
REPEAT_S = float(os.getenv("ALERT_REPEAT_HOURS", "6")) * 3600
DISK_MIN_FREE_GB = float(os.getenv("DISK_MIN_FREE_GB", "5"))
DISK_MIN_FREE_PCT = float(os.getenv("DISK_MIN_FREE_PCT", "10"))
BOT_DISCONNECTED_S = float(os.getenv("BOT_DISCONNECTED_MIN", "10")) * 60
RESTART_EVERY_S = int(os.getenv("BOT_RESTART_EVERY_S", "60"))   # a stopped bot is restarted within ~1 min

STATE_FILE = DATA_DIR / "alerts_state.json"
LOCK_FILE = DATA_DIR / "alerts.lock"
SITE_NAME = os.getenv("ALERT_SITE_NAME", socket.gethostname())

TITLES = {
    "bot_stopped": "WhatsApp attendance bot has stopped",
    "whatsapp_unlinked": "WhatsApp was unlinked from the attendance bot",
    "bot_disconnected": "WhatsApp attendance bot is disconnected",
    "disk_low": "Disk space is low on the attendance server",
}
ADVICE = {
    "bot_stopped": "The portal restarts it automatically within a minute. If this keeps happening, open "
                   "the portal > WhatsApp bot, and check data/whatsapp/process.log on the server.",
    "whatsapp_unlinked": "Employees cannot mark attendance on WhatsApp until it is linked again: open the "
                         "portal > WhatsApp bot > Link WhatsApp and scan the QR code with the bot phone.",
    "bot_disconnected": "Check the server's internet connection and that the bot phone is switched on "
                        "and connected.",
    "disk_low": "Free some space (old backups, logs) or add disk, or the database and photos may stop saving.",
}


def configured() -> bool:
    return bool(SMTP_HOST and ALERT_EMAILS)


# ------------------------------------------------------------------ facts and decisions
def disk_facts(path=DATA_DIR) -> dict:
    u = shutil.disk_usage(path)
    return {"free_gb": round(u.free / 1024 ** 3, 1), "free_pct": round(100 * u.free / u.total, 1)}


def gather() -> dict:
    """Current facts about the bot and the disk."""
    status = {}
    try:
        status = json.loads(whatsapp_ctl.STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"wanted": whatsapp_ctl.WANTED_FILE.exists() and whatsapp_ctl.bot_enabled(), "running": whatsapp_ctl._running(),
            "linked": whatsapp_ctl._session_exists(), "revoked": whatsapp_ctl.REVOKED_FILE.exists(),
            "state": status.get("state"), "state_since": status.get("updated"), **disk_facts()}


def problems(f: dict, now: float) -> dict[str, str]:
    """{condition: detail} for every current problem."""
    out = {}
    waiting_qr = f["wanted"] and f["running"] and f["state"] == "qr" and f["state_since"] \
        and now - f["state_since"] >= BOT_DISCONNECTED_S
    if f["revoked"] or f["state"] == "logged_out" or waiting_qr:
        out["whatsapp_unlinked"] = ("The bot is waiting for its QR code to be scanned." if waiting_qr else
                                    "The bot phone removed the linked device, or WhatsApp logged it out.")
    elif f["wanted"] and f["linked"] and not f["running"]:
        out["bot_stopped"] = "The bot should be running but its process is not."
    elif f["running"] and f["state"] == "disconnected" and f["state_since"] \
            and now - f["state_since"] >= BOT_DISCONNECTED_S:
        out["bot_disconnected"] = f"Disconnected for {int((now - f['state_since']) // 60)} minutes."
    if f["free_gb"] < DISK_MIN_FREE_GB or f["free_pct"] < DISK_MIN_FREE_PCT:
        out["disk_low"] = f"{f['free_gb']} GB free ({f['free_pct']}%)."
    return out


def decide(state: dict, current: dict[str, str], now: float) -> tuple[dict, list[tuple[str, str, str]]]:
    """Which emails to send. Returns (new state, [(condition, "problem"|"reminder"|"resolved", detail)])."""
    state = {k: dict(v) for k, v in state.items()}
    send = []
    for cond, detail in current.items():
        s = state.get(cond)
        if not s or not s.get("active"):
            state[cond] = {"active": True, "since": now, "last_sent": now}
            send.append((cond, "problem", detail))
        elif now - s.get("last_sent", 0) >= REPEAT_S:
            s["last_sent"] = now
            send.append((cond, "reminder", detail))
    for cond, s in state.items():
        if s.get("active") and cond not in current:
            s.update(active=False, resolved=now)
            send.append((cond, "resolved", ""))
    return state, send


# ------------------------------------------------------------------ email
def send_email(subject: str, body: str, to: list[str] | None = None) -> None:
    to = to or ALERT_EMAILS
    if not (SMTP_HOST and to):
        raise RuntimeError("Email is not set up (SMTP_HOST and ALERT_EMAILS)")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, SMTP_FROM or SMTP_USER, ", ".join(to)
    msg.set_content(body)
    ctx = ssl.create_default_context()
    if SMTP_SECURITY == "ssl":
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20)
    with server:
        if SMTP_SECURITY == "starttls":
            server.starttls(context=ctx)
        if SMTP_USER:
            server.login(SMTP_USER, SMTP_PASSWORD)
        server.send_message(msg)


def _email_for(cond: str, kind: str, detail: str) -> tuple[str, str]:
    stamp = time.strftime("%Y-%m-%d %H:%M")
    if kind == "resolved":
        return (f"[NETKOM {SITE_NAME}] Resolved: {TITLES[cond]}",
                f"{TITLES[cond]}: this is resolved now ({stamp}).")
    prefix = "Still a problem" if kind == "reminder" else "Problem"
    return (f"[NETKOM {SITE_NAME}] {prefix}: {TITLES[cond]}",
            f"{TITLES[cond]} ({stamp}).\n\n{detail}\n\nWhat to do: {ADVICE[cond]}\n\n"
            f"Server: {SITE_NAME}")


# ------------------------------------------------------------------ monitor thread
_stop = threading.Event()
_thread: threading.Thread | None = None
_last_restart = 0.0


def _try_lock(f) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def check_once() -> list[tuple[str, str, str]]:
    """One round: restart a stopped bot, work out problems, send emails. Returns what was sent."""
    global _last_restart
    now = time.time()
    facts = gather()
    current = problems(facts, now)
    if "bot_stopped" in current and now - _last_restart >= RESTART_EVERY_S:
        _last_restart = now
        try:
            whatsapp_ctl.start_bot()
            log.warning("WhatsApp bot was not running; restarted it")
            current["bot_stopped"] += " It was restarted automatically; check that it stays up."
        except Exception as exc:   # noqa: BLE001 - reported in the email
            current["bot_stopped"] += f" Automatic restart failed: {exc}"
    elif "bot_disconnected" in current and now - _last_restart >= BOT_DISCONNECTED_S:
        # WhatsApp normally reconnects by itself; if it has not for BOT_DISCONNECTED_MIN, start a fresh process.
        _last_restart = now
        try:
            whatsapp_ctl.stop_bot()
            whatsapp_ctl.start_bot()
            log.warning("WhatsApp bot stayed disconnected; restarted it")
            current["bot_disconnected"] += " The bot was restarted automatically."
        except Exception as exc:   # noqa: BLE001 - reported in the email
            current["bot_disconnected"] += f" Automatic restart failed: {exc}"
    state, send = decide(_load_state(), current, now)
    sent = []
    for cond, kind, detail in send:
        if not configured():
            log.warning("ALERT %s %s: %s (email not set up)", kind, cond, detail)
            continue
        try:
            send_email(*_email_for(cond, kind, detail))
            sent.append((cond, kind, detail))
        except Exception:
            log.exception("could not send alert email for %s", cond)
            if kind != "resolved":
                state[cond]["last_sent"] = 0   # try again next round
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, STATE_FILE)
    return sent


_cleaned_on = None


def daily_cleanup() -> None:
    """Once a day: delete proof photos/videos older than the bot settings' keep_days."""
    global _cleaned_on
    from datetime import date
    if _cleaned_on == date.today():
        return
    from . import botapi, proofs
    from .db import SessionLocal
    with SessionLocal() as db:
        proofs.cleanup(db, int(botapi.settings(db)["keep_days"]))
    _cleaned_on = date.today()


def _loop():
    with open(LOCK_FILE, "a+b") as f:
        holder = False
        while not _stop.is_set():
            holder = holder or _try_lock(f)
            if holder:
                try:
                    check_once()
                except Exception:
                    log.exception("alert check failed")
                try:
                    daily_cleanup()
                except Exception:
                    log.exception("proof clean-up failed")
            _stop.wait(INTERVAL_S)


def start_monitor() -> None:
    global _thread
    if os.getenv("ALERTS_ENABLED", "true").lower() != "true" or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="alerts", daemon=True)
    _thread.start()


def stop_monitor() -> None:
    _stop.set()


# ------------------------------------------------------------------ HR endpoints
router = APIRouter(prefix="/api/alerts", tags=["alerts"], dependencies=[Depends(current_hr)])


def _mask(addr: str) -> str:
    name, _, domain = addr.partition("@")
    return f"{name[:2]}***@{domain}" if domain else "***"


@router.get("/status")
def status():
    now = time.time()
    current = problems(gather(), now)
    return {"email_configured": configured(), "recipients": [_mask(a) for a in ALERT_EMAILS],
            "problems": [{"condition": c, "title": TITLES[c], "detail": d} for c, d in current.items()],
            "disk": disk_facts(), "interval_s": INTERVAL_S}


@router.post("/test")
def test_email():
    if not configured():
        raise HTTPException(400, "Email alerts are not set up: set SMTP_HOST and ALERT_EMAILS on the server")
    try:
        send_email(f"[NETKOM {SITE_NAME}] Test alert",
                   "This is a test from the NETKOM Attendance Portal. Alerts will arrive at this address.")
    except Exception as exc:   # noqa: BLE001 - shown to HR
        raise HTTPException(502, f"Sending failed: {exc}")
    return {"sent_to": [_mask(a) for a in ALERT_EMAILS]}
