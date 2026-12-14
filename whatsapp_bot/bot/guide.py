"""Picture guide: how to check in on the attendance app (ConnectsPlus), step by step.

The screenshots are the image files in GUIDE_DIR (default: whatsapp_bot/screen shot), sent in
the order of the number in their name ("step 0.jpeg", "step 1.jpeg", ...). To change the guide,
replace or add files there; the folder is read each time the guide is sent. CAPTIONS has the
text under each picture for the current 5 screenshots; with a different number of pictures each
gets a plain "Step n of N" caption.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

GUIDE_DIR = Path(os.getenv("GUIDE_DIR") or Path(__file__).resolve().parent.parent / "screen shot")
IMAGE_TYPES = {".jpg", ".jpeg", ".png"}
MAX_BYTES = 4 * 1024 * 1024

CAPTIONS = [
    "*Step 1 of 5:* Open the *{app}* app on your phone (the red *Connects* icon).",
    "*Step 2 of 5:* Wait for the loading screen. It can take a few seconds (sometimes a minute).",
    "*Step 3 of 5:* On the home screen tap *Attendance* (top left).",
    "*Step 4 of 5:* Wait while the app gets your location. Keep Location / GPS *on*.",
    "*Step 5 of 5:* Check it says *You are inside office*, then tap *CHECK IN*. Done ✅",
]


def _number(p: Path) -> tuple[int, str]:
    m = re.search(r"\d+", p.stem)
    return (int(m.group()) if m else 10_000, p.name.lower())


def steps(app: str, folder: Path | None = None) -> list[tuple[bytes, str]]:
    """[(image bytes, caption)] in order; [] when the folder is missing or empty."""
    folder = folder or GUIDE_DIR
    try:
        files = sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES and p.is_file()), key=_number)
    except OSError:
        return []
    out = []
    for i, p in enumerate(files):
        try:
            if p.stat().st_size > MAX_BYTES:
                continue
            data = p.read_bytes()
        except OSError:
            continue
        caption = (CAPTIONS[i] if len(files) == len(CAPTIONS) else f"*Step {i + 1} of {len(files)}*")
        out.append((data, caption.replace("{app}", app)))
    return out
