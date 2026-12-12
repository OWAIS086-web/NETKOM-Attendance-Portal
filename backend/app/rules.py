"""Attendance rules: what proof a person must send and which PPE they must wear.

Set per site (Sites & settings), with company-wide defaults for people without a site or for
sites that leave a rule on "default":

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

from .db import AppSetting, Person, Site

# Gloves and glasses were dropped (too unreliable on real site photos); old settings that still
# list them are filtered through this tuple everywhere.
PPE_ITEMS = ("helmet", "safety_jacket", "blue_shirt", "safety_shoes")
STANDARD_PPE = PPE_ITEMS
PROOFS = ("video", "photo")
KEY = "attendance"
BUILTIN = {"proof": os.getenv("DEFAULT_PROOF", "video"), "ppe_required": list(STANDARD_PPE), "group_photos": True}


def defaults(db: Session) -> dict:
    row = db.get(AppSetting, KEY)
    return {**BUILTIN, **(row.value if row and row.value else {})}


def save_defaults(db: Session, values: dict) -> dict:
    row = db.get(AppSetting, KEY)
    if row is None:
        db.add(AppSetting(key=KEY, value=values))
    else:
        row.value = values
    db.commit()
    return defaults(db)


def for_site(db: Session, site: Site | None, base: dict | None = None) -> dict:
    base = base or defaults(db)
    return {
        "proof": (site.proof if site and site.proof in PROOFS else base["proof"]),
        "ppe_required": [k for k in (site.ppe_required if site and site.ppe_required is not None
                                     else base["ppe_required"]) if k in PPE_ITEMS],
        "group_photos": bool(base["group_photos"]),
        "site": site.name if site else None,
        "needs_location": bool(site and site.lat is not None and site.lon is not None),
    }


def for_person(db: Session, person: Person | None, base: dict | None = None) -> dict:
    site = db.get(Site, person.site_id) if person is not None and person.site_id else None
    return for_site(db, site, base)


def required_ppe(ppe: dict | None, required) -> dict | None:
    """What is stored on the attendance record: only the required items (None = no PPE check)."""
    if not ppe or not required:
        return None
    return {k: bool(ppe.get(k)) for k in required}
