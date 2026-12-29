"""Attendance rules: what proof a person must send and which PPE they must wear.

Company-wide, set in Settings > General (sites were removed: the same rules apply to everyone):

- proof "video": WhatsApp attendance needs a selfie video with the head-turn check (liveness).
  Suits office staff: one person, a phone in hand, no PPE.
- proof "photo": a photo is enough, including a group photo of the crew (like a supervisor
  photographing the team at the site). Suits field workers in PPE.
- ppe_required: the items that must be worn. Every item is still detected and shown; only the
  required ones decide "PPE complete" and are stored on the attendance record. An empty list
  (an office) means no PPE check at all.
- group_photos: whether one WhatsApp photo may check in several people.

HR uploads in the portal and camera devices are not limited by the proof rule.
"""
import os

from sqlalchemy.orm import Session

from .db import AppSetting, Person

# Gloves and glasses were dropped (too unreliable on real site photos); old settings that still
# list them are filtered through this tuple everywhere.
PPE_ITEMS = ("helmet", "safety_jacket", "blue_shirt", "safety_shoes")
STANDARD_PPE = PPE_ITEMS
PROOFS = ("video", "photo")
KEY = "attendance"
# Rehnuma (attendance) no longer checks safety gear: that is HSE AI's job now. No item is ever required here, so the
# bot asks only for a clear face and nothing is stored or reported about gear. (PPE_ITEMS stays for old records.)
PPE_IN_ATTENDANCE = False
BUILTIN = {"proof": os.getenv("DEFAULT_PROOF", "video"), "ppe_required": [], "group_photos": True}


def defaults(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    out = {**BUILTIN, **(row.value if row and row.value else {})}
    if not PPE_IN_ATTENDANCE:
        out["ppe_required"] = []
    return out


def save_defaults(db: Session, values: dict) -> dict:
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=values))
    else:
        row.value = values
    db.commit()
    return defaults(db)


def for_person(db: Session, person: Person | None, base: dict | None = None) -> dict:
    """The rules for a person: the company defaults (the same for everyone)."""
    base = base or defaults(db)
    return {"proof": base["proof"] if base["proof"] in PROOFS else "video",
            "ppe_required": [k for k in base["ppe_required"] if k in PPE_ITEMS],
            "group_photos": bool(base["group_photos"]), "site": None, "needs_location": False}


def required_ppe(ppe: dict | None, required) -> dict | None:
    """What is stored on the attendance record: only the required items (None = no PPE check)."""
    if not ppe or not required:
        return None
    return {k: bool(ppe.get(k)) for k in required}
