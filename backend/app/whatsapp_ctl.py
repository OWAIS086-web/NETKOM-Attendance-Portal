"""HR-only endpoints to link WhatsApp (QR) and run the attendance bot as a child process.

The bot is the separate program in ../whatsapp_bot. It talks to this API with the device
API key like any other device, and writes its state to a status file that is read here.
Needs the bot and API on the same machine (not the stock docker-compose layout).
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
from pathlib import Path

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

router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_revoked = False  # WhatsApp unlinked the device; shown until the next start


def _running() -> bool:
    return _proc is not None and _proc.poll() is None


def _session_exists() -> bool:
    return any(DATA.glob("whatsapp_session*"))


def start_bot() -> None:
    global _proc, _revoked
    if not DEVICE_API_KEY:
        raise HTTPException(400, "Set DEVICE_API_KEY on the server first; the bot uses it to call this API")
    if not Path(BOT_PYTHON).exists():
        raise HTTPException(400, f"Bot is not installed (missing {BOT_PYTHON}). See whatsapp_bot/README.md")
    with _lock:
        if _running():
            return
        if not EMPLOYEES.exists():
            EMPLOYEES.write_text("phone,person_id,name\n", encoding="utf-8")
        STATUS.unlink(missing_ok=True)
        _revoked = False
        env = {**os.environ, "ATTENDANCE_API_URL": API_URL, "DEVICE_API_KEY": DEVICE_API_KEY,
               "EMPLOYEES_FILE": str(EMPLOYEES), "BOT_DATA_DIR": str(DATA), "PYTHONUTF8": "1"}
        log = open(DATA / "process.log", "ab")
        _proc = subprocess.Popen([BOT_PYTHON, "-m", "bot"], cwd=BOT_DIR, env=env, stdout=log, stderr=log)


def stop_bot() -> None:
    global _proc
    with _lock:
        if _running():
            if os.name == "nt":
                # The venv python.exe is a launcher; kill the whole tree or the real bot keeps running.
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(_proc.pid)],
                               capture_output=True, check=False)
            else:
                _proc.terminate()
            try:
                _proc.wait(10)
            except subprocess.TimeoutExpired:
                _proc.kill()
        _proc = None


def autostart() -> None:
    """Resume the bot after a server restart once WhatsApp has been linked."""
    if os.getenv("WHATSAPP_AUTOSTART", "true").lower() == "true" and _session_exists() and DEVICE_API_KEY:
        try:
            start_bot()
        except HTTPException:
            pass


atexit.register(stop_bot)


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
        global _revoked
        _forget_session()
        _revoked = True
    if _revoked and not _running():
        data = {"state": "logged_out", "qr": None}
    return {**data, "running": _running(), "installed": installed, "linked": _session_exists(),
            "api_key_set": bool(DEVICE_API_KEY), "mapped": _read_map().__len__()}


@router.post("/start")
def start(_=Depends(current_hr)):
    start_bot()
    return {"ok": True}


@router.post("/stop")
def stop(_=Depends(current_hr)):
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
             "phone": phones.get(p.id, "")} for p in db.query(Person).order_by(Person.name)]


class PhoneItem(BaseModel):
    person_id: int
    phone: str


@router.put("/employees")
def save_employees(items: list[PhoneItem], db: Session = Depends(get_db), _=Depends(current_hr)):
    names = {p.id: p.name for p in db.query(Person.id, Person.name)}
    rows, seen = [], set()
    for it in items:
        phone = _digits(it.phone)
        if not phone:
            continue  # blank = not authorized
        if it.person_id not in names:
            raise HTTPException(404, f"Person {it.person_id} not found")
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
    return {"saved": len(rows)}
