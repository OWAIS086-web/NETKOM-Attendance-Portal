"""Tiny status file the portal reads to show QR code / connection state."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path


def write_status(data_dir: Path, state: str, **extra) -> None:
    """state: starting | qr | connected | disconnected | logged_out"""
    path = data_dir / "status.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"state": state, "updated": time.time(), **extra}), encoding="utf-8")
    os.replace(tmp, path)
