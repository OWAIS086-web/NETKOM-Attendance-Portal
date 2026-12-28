"""HR-only endpoints to link WhatsApp (QR) and run the attendance bot as a child process.

The bot is the separate program in ../whatsapp_bot. It talks to this API with the device
API key like any other device, and writes its state to a status file that is read here.
Needs the bot and API on the same machine (not the stock docker-compose layout).

The API may run as several worker processes, and any of them can get the start/stop/status
request. So the running bot is tracked in a PID file (shared by all workers) and changed only
while holding a file lock: there is never more than one bot, whichever worker started it.
"""
import atexit
import base64
import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psutil
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .config import DATA_DIR, DEVICE_API_KEY
from .db import Person, get_db
from .security import current_hr

BOT_DIR = Path(os.getenv("WHATSAPP_BOT_DIR", Path(__file__).resolve().parents[2] / "whatsapp_bot"))
_venv_py = BOT_DIR / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
BOT_PYTHON = os.getenv("WHATSAPP_BOT_PYTHON", str(_venv_py))
API_URL = os.getenv("WHATSAPP_API_URL", "http://127.0.0.1:8000")
DATA = DATA_DIR / "whatsapp"
DATA.mkdir(parents=True, exist_ok=True)
EMPLOYEES = DATA / "employees.csv"
STATUS = DATA / "status.json"
PID_FILE = DATA / "bot.pid"   # "<pid> <create_time>" of the running bot, shared by all workers
LOCK_FILE = DATA / "bot.lock"
REVOKED_FILE = DATA / "revoked"  # WhatsApp unlinked the device; shown until the next start
WANTED_FILE = DATA / "wanted"    # HR started the bot and has not stopped it (alerts restart it)
OFF_FILE = DATA / "bot_off"      # HR turned the bot OFF: it stays off (restarts, alerts) until turned ON again

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])
_lock = threading.Lock()  # threads of this process; the file lock covers other processes
_owned_pid: int | None = None  # bot started by this process (stopped when this process shuts down)


@contextmanager
def _bot_lock():
    with _lock, open(LOCK_FILE, "a+b") as f:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            while True:
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)  # retries for ~10 s itself
                    break
                except OSError:
                    pass
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


def _bot_process() -> psutil.Process | None:
    """The running bot, from the PID file. The start time guards against a reused PID."""
    try:
        pid, created = PID_FILE.read_text().split()
        proc = psutil.Process(int(pid))
        if abs(proc.create_time() - float(created)) < 1 and proc.status() != psutil.STATUS_ZOMBIE:
            return proc
    except (OSError, ValueError, psutil.Error):
        pass
    return None


def _running() -> bool:
    return _bot_process() is not None


def _kill_tree(proc: psutil.Process) -> None:
    # On Windows the venv python.exe is a launcher: kill the whole tree or the real bot keeps running.
    try:
        procs = proc.children(recursive=True) + [proc]
    except psutil.Error:
        return
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(procs, timeout=10)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass


def _session_exists() -> bool:
    return any(DATA.glob("whatsapp_session*"))


def bot_enabled() -> bool:
    return not OFF_FILE.exists()


def start_bot() -> None:
    global _owned_pid
    if not bot_enabled():
        raise HTTPException(409, "The bot is turned OFF. Turn it ON first.")
    if not DEVICE_API_KEY:
        raise HTTPException(400, "Set DEVICE_API_KEY on the server first; the bot uses it to call this API")
    if not Path(BOT_PYTHON).exists():
        raise HTTPException(400, f"Bot is not installed (missing {BOT_PYTHON}). See whatsapp_bot/README.md")
    with _bot_lock():
        if _running():
            return
        if not EMPLOYEES.exists():
            EMPLOYEES.write_text("phone,person_id,name\n", encoding="utf-8")
        STATUS.unlink(missing_ok=True)
        REVOKED_FILE.unlink(missing_ok=True)
        env = {**os.environ, "ATTENDANCE_API_URL": API_URL, "DEVICE_API_KEY": DEVICE_API_KEY,
               "EMPLOYEES_FILE": str(EMPLOYEES), "BOT_DATA_DIR": str(DATA), "PYTHONUTF8": "1"}
        with open(DATA / "process.log", "ab") as log:
            proc = subprocess.Popen([BOT_PYTHON, "-m", "bot"], cwd=BOT_DIR, env=env, stdout=log, stderr=log)
        PID_FILE.write_text(f"{proc.pid} {psutil.Process(proc.pid).create_time()}")
        WANTED_FILE.touch()
        _owned_pid = proc.pid


def stop_bot() -> None:
    global _owned_pid
    with _bot_lock():
        proc = _bot_process()
        if proc:
            _kill_tree(proc)
        PID_FILE.unlink(missing_ok=True)
        _owned_pid = None


def shutdown() -> None:
    """On server shutdown, stop the bot only in the worker that started it, not in every worker."""
    proc = _bot_process()
    if _owned_pid is not None and proc is not None and proc.pid == _owned_pid:
        stop_bot()


def autostart() -> None:
    """Resume the bot after a server restart once WhatsApp has been linked."""
    if os.getenv("WHATSAPP_AUTOSTART", "true").lower() == "true" and _session_exists() and DEVICE_API_KEY \
            and bot_enabled():
        try:
            start_bot()
        except HTTPException:
            pass


atexit.register(shutdown)


@router.get("/status")
def status(_=Depends(current_hr)):
    installed = Path(BOT_PYTHON).exists()
    data = {"state": "stopped", "qr": None}
    if _running() and STATUS.exists():
        try:
            raw = json.loads(STATUS.read_text(encoding="utf-8"))
            data = {"state": raw.get("state", "starting"), "qr": raw.get("qr_png"), "updated": raw.get("updated")}
        except (OSError, ValueError):
            data = {"state": "starting", "qr": None}
    elif _running():
        data = {"state": "starting", "qr": None}
    if data["state"] == "logged_out" and _running():
        # WhatsApp revoked the link (device removed on the phone). The session is useless now:
        # stop and forget it so the next "Link WhatsApp" shows a fresh QR.
        _forget_session()
        REVOKED_FILE.touch()
    if REVOKED_FILE.exists() and not _running():
        data = {"state": "logged_out", "qr": None}
    return {**data, "enabled": bot_enabled(), "running": _running(), "installed": installed, "linked": _session_exists(),
            "api_key_set": bool(DEVICE_API_KEY), "mapped": _read_map().__len__()}


@router.post("/start")
def start(_=Depends(current_hr)):
    start_bot()
    return {"ok": True}


class Power(BaseModel):
    enabled: bool


@router.put("/enabled")
def set_enabled(body: Power, _=Depends(current_hr)):
    """The bot's ON/OFF switch. OFF stops it and keeps it off; ON starts it again (when WhatsApp is linked)."""
    DATA.mkdir(parents=True, exist_ok=True)
    if not body.enabled:
        OFF_FILE.touch()
        WANTED_FILE.unlink(missing_ok=True)
        stop_bot()
        return {"enabled": False, "running": _running()}
    OFF_FILE.unlink(missing_ok=True)
    if _session_exists() and not _running():
        start_bot()
    return {"enabled": True, "running": _running()}


@router.post("/stop")
def stop(_=Depends(current_hr)):
    WANTED_FILE.unlink(missing_ok=True)
    stop_bot()
    return {"ok": True}


def _forget_session() -> None:
    stop_bot()
    for f in list(DATA.glob("whatsapp_session*")) + [DATA / "login_qr.png"]:
        for _ in range(10):  # the OS may take a moment to release the file after the bot exits
            try:
                f.unlink(missing_ok=True)
                break
            except PermissionError:
                time.sleep(0.5)


@router.post("/reset")
def reset(_=Depends(current_hr)):
    """Stop the bot and forget the linked WhatsApp account, so a new QR is needed."""
    WANTED_FILE.unlink(missing_ok=True)
    _forget_session()
    STATUS.unlink(missing_ok=True)
    return {"ok": True}


# ------------------------------------------------------------ phone numbers of employees
def _digits(raw: str) -> str:
    d = re.sub(r"\D", "", raw or "")
    return d[2:] if d.startswith("00") else d


def _read_map() -> dict[int, str]:
    if not EMPLOYEES.exists():
        return {}
    with open(EMPLOYEES, newline="", encoding="utf-8-sig") as f:
        return {int(r["person_id"]): r["phone"] for r in csv.DictReader(f) if r.get("person_id")}


@router.get("/employees")
def employees(db: Session = Depends(get_db), _=Depends(current_hr)):
    phones = _read_map()
    return [{"person_id": p.id, "name": p.name, "employee_code": p.employee_code,
             "phone": phones.get(p.id, ""), "remind_in": p.remind_in or "", "remind_out": p.remind_out or ""}
            for p in db.query(Person).order_by(Person.name)]


class PhoneItem(BaseModel):
    person_id: int
    phone: str
    remind_in: str | None = None     # own reminder times: "HH:MM", "off", or empty = company default
    remind_out: str | None = None


@router.put("/employees")
def save_employees(items: list[PhoneItem], db: Session = Depends(get_db), _=Depends(current_hr)):
    from .botapi import clean_time
    names = {p.id: p.name for p in db.query(Person.id, Person.name)}
    rows, seen = [], set()
    for it in items:
        if it.person_id in names and (it.remind_in is not None or it.remind_out is not None):
            person = db.get(Person, it.person_id)
            person.remind_in, person.remind_out = clean_time(it.remind_in), clean_time(it.remind_out)
        phone = _digits(it.phone)
        if not phone:
            continue  # blank = not authorized
        if it.person_id not in names:
            raise HTTPException(404, f"Person {it.person_id} not found")
        if phone.startswith("0") and not phone.startswith("00"):
            raise HTTPException(400, f"Phone for {names[it.person_id]} starts with 0: write it with the country code, "
                                     "e.g. +923001234567 (Pakistan) or +971501234567 (UAE)")
        for cc, digits, country in (("92", 12, "Pakistan"), ("971", 12, "UAE")):
            if phone.startswith(cc) and len(phone) != digits:
                raise HTTPException(400, f"Phone for {names[it.person_id]} has {len(phone)} digits: a {country} mobile "
                                         f"number with country code has {digits} (e.g. "
                                         f"{'+923001234567' if cc == '92' else '+971501234567'})")
        if not 8 <= len(phone) <= 15:
            raise HTTPException(400, f"Invalid phone for {names[it.person_id]} (use international format, e.g. +923001234567)")
        if phone in seen:
            raise HTTPException(400, f"Phone {phone} is used for more than one person")
        seen.add(phone)
        rows.append((phone, it.person_id, names[it.person_id]))
    tmp = EMPLOYEES.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["phone", "person_id", "name"])
        w.writerows(rows)
    os.replace(tmp, EMPLOYEES)  # the running bot reloads the file when it changes
    db.commit()
    return {"saved": len(rows)}


def add_employee(phone: str, person_id: int, name: str) -> None:
    """Authorize one more WhatsApp number (self-registration from the bot). Keeps the other rows."""
    rows = []
    if EMPLOYEES.exists():
        with open(EMPLOYEES, newline="", encoding="utf-8-sig") as f:
            rows = [(r["phone"], r["person_id"], r.get("name") or "") for r in csv.DictReader(f)
                    if r.get("phone") and _digits(r["phone"]) != phone and str(r.get("person_id")) != str(person_id)]
    rows.append((phone, person_id, name))
    EMPLOYEES.parent.mkdir(parents=True, exist_ok=True)
    tmp = EMPLOYEES.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["phone", "person_id", "name"])
        w.writerows(rows)
    os.replace(tmp, EMPLOYEES)  # the running bot reloads the file when it changes
