"""Picture guides for the app (ConnectsPlus), step by step.

Two guides share the folder GUIDE_DIR (default: whatsapp_bot/screen shot), each sent in the order
of the number in the file names:
- checking in: "step 0.jpeg", "step 1.jpeg", ... (captions: CAPTIONS)
- HR requests: "Hr step 0.jpeg", "Hr step 1.jpeg", ... (captions: HR_CAPTIONS)
To change a guide, replace or add files there; the folder is read each time a guide is sent.
With a different number of pictures than captions, each gets a plain "Step n of N" caption.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

GUIDE_DIR = Path(os.getenv("GUIDE_DIR") or Path(__file__).resolve().parent.parent / "screen shot")
IMAGE_TYPES = {".jpg", ".jpeg", ".png"}
MAX_BYTES = 4 * 1024 * 1024

CAPTIONS = [
    "*Step 1 of 5:* Open the *{app}* app on your phone (the red *{app}* icon).",
    "*Step 2 of 5:* Wait for the loading screen. It can take a few seconds (sometimes a minute).",
    "*Step 3 of 5:* On the home screen tap *Attendance* (top left).",
    "*Step 4 of 5:* Wait while the app gets your location. Keep Location / GPS *on*.",
    "*Step 5 of 5:* Check it says *You are inside office*, then tap *CHECK IN*. Done ✅",
]
HR_CAPTIONS = [
    "*Step 1 of 5:* Open the *{app}* app on your phone (the red *{app}* icon).",
    "*Step 2 of 5:* Wait for the loading screen. It can take a few seconds (sometimes a minute).",
    "*Step 3 of 5:* Tap *Work* at the bottom, then tap *HR Request*.",
    "*Step 4 of 5:* Choose your request type: *Change Bank Details*, *Delay Deduction*, *Deduction Refund*, "
    "*Missed Allowance*, *Add Mobile Allowance* ...",
    "*Step 5 of 5:* Scroll down for more: *Overtime Query*, *Resignation Notice*, *Highlight Achievement*, "
    "*Grievance*. Tap one, fill in the form and submit ✅\n\nTo see your past requests, tap the 🕘 "
    "history icon at the top right.",
]


def _number(p: Path) -> tuple[int, str]:
    m = re.search(r"\d+", p.stem)
    return (int(m.group()) if m else 10_000, p.name.lower())


def steps(app: str, folder: Path | None = None) -> list[tuple[bytes, str]]:
    """Check-in guide: [(image bytes, caption)] in order; [] when the folder is missing or empty."""
    return _pictures(app, folder, "step", CAPTIONS)


def hr_steps(app: str, folder: Path | None = None) -> list[tuple[bytes, str]]:
    """HR request guide: [(image bytes, caption)] in order; [] when there are no "Hr step" pictures."""
    return _pictures(app, folder, "hr step", HR_CAPTIONS)


def _pictures(app: str, folder: Path | None, prefix: str, captions: list[str]) -> list[tuple[bytes, str]]:
    folder = folder or GUIDE_DIR
    try:
        files = sorted((p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES and p.is_file()
                        and re.sub(r"[\s_-]+", " ", p.stem.lower()).startswith(prefix)), key=_number)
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
        caption = (captions[i] if len(files) == len(captions) else f"*Step {i + 1} of {len(files)}*")
        out.append((data, caption.replace("{app}", app)))
    return out
