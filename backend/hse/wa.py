"""Start / stop the HSE WhatsApp watcher (hse_watcher/): its own process, its own WhatsApp link (a second linked
device on the bot phone) and its own files under data/hse/whatsapp. Rehnuma's bot is never touched."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import psutil

from app.config import DEVICE_API_KEY

from . import store

REPO = Path(__file__).resolve().parents[2]
DATA = store.ROOT / "whatsapp"
DATA.mkdir(parents=True, exist_ok=True)
STATUS = DATA / "status.json"
PID_FILE = DATA / "watcher.pid"
SYNC_FILE = DATA / "sync_request"      # the watcher asks the phone for the group's earlier photos
OFF_FILE = DATA / "off"               # HR turned HSE WhatsApp OFF: stays off after restarts
_venv = REPO / "whatsapp_bot" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PYTHON = os.getenv("HSE_WATCHER_PYTHON", str(_venv))   # needs neonize (the bot's venv has it)
API_URL = os.getenv("HSE_API_URL", os.getenv("WHATSAPP_API_URL", "http://127.0.0.1:8000"))
DEFAULT_GROUP = "UAE NETKOM HSE PROGRAM"
_lock = threading.Lock()
_owned: int | None = None


def group() -> str:
    return store.setting("group", DEFAULT_GROUP) or DEFAULT_GROUP


def _process() -> psutil.Process | None:
    try:
        pid, created = PID_FILE.read_text().split()
        proc = psutil.Process(int(pid))
        if abs(proc.create_time() - float(created)) < 1 and proc.status() != psutil.STATUS_ZOMBIE:
            return proc
    except (OSError, ValueError, psutil.Error):
        pass
    return None


def running() -> bool:
    return _process() is not None


def linked() -> bool:
    return any(DATA.glob("session*"))


def enabled() -> bool:
    return not OFF_FILE.exists()


def start() -> None:
    global _owned
    if not enabled():
        raise RuntimeError("HSE WhatsApp is turned OFF. Turn it ON first.")
    if not DEVICE_API_KEY:
        raise RuntimeError("Set DEVICE_API_KEY on the server first; the watcher uses it to send photos here")
    if not Path(PYTHON).exists():
        raise RuntimeError(f"Python with neonize not found: {PYTHON}")
    with _lock:
        if running():
            return
        STATUS.unlink(missing_ok=True)
        env = {**os.environ, "HSE_API_URL": API_URL, "DEVICE_API_KEY": DEVICE_API_KEY, "HSE_DATA_DIR": str(DATA),
               "HSE_GROUP": group(), "PYTHONUTF8": "1"}
        with open(DATA / "watcher.log", "ab") as log:
            proc = subprocess.Popen([PYTHON, "-m", "hse_watcher"], cwd=REPO, env=env, stdout=log, stderr=log)
        PID_FILE.write_text(f"{proc.pid} {psutil.Process(proc.pid).create_time()}")
        _owned = proc.pid


def stop() -> None:
    global _owned
    with _lock:
        proc = _process()
        if proc:
            try:
                procs = proc.children(recursive=True) + [proc]
            except psutil.Error:
                procs = [proc]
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
        PID_FILE.unlink(missing_ok=True)
        _owned = None


def shutdown() -> None:
    proc = _process()
    if _owned is not None and proc is not None and proc.pid == _owned:
        stop()


def autostart() -> None:
    """Resume after a server restart, once linked and not turned OFF."""
    if os.getenv("HSE_AUTOSTART", "true").lower() == "true" and linked() and enabled() and DEVICE_API_KEY:
        try:
            start()
        except RuntimeError:
            pass


def set_enabled(on: bool) -> None:
    if not on:
        OFF_FILE.touch()
        stop()
        return
    OFF_FILE.unlink(missing_ok=True)
    if linked() and not running():
        start()


def unlink() -> None:
    """Sign HSE's link out: the next start shows a new QR code."""
    stop()
    for f in DATA.glob("session*"):
        try:
            f.unlink()
        except OSError:
            shutil.rmtree(f, ignore_errors=True)
    STATUS.unlink(missing_ok=True)


def request_sync() -> None:
    """Fetch older photos: the running watcher picks this up within a few seconds."""
    if not running():
        raise RuntimeError("Start HSE WhatsApp first.")
    SYNC_FILE.touch()


def status() -> dict:
    data = {"state": "stopped", "qr": None}
    if running():
        try:
            raw = json.loads(STATUS.read_text(encoding="utf-8"))
            data = {"state": raw.get("state", "starting"), "qr": raw.get("qr_png"), "updated": raw.get("updated"),
                    "group_found": raw.get("group_found"), "sync_note": raw.get("sync_note")}
        except (OSError, ValueError):
            data = {"state": "starting", "qr": None}
    return {**data, "running": running(), "linked": linked(), "enabled": enabled(), "group": group(),
            "installed": Path(PYTHON).exists(), "api_key_set": bool(DEVICE_API_KEY)}
