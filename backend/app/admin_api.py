"""HR settings: the company-wide attendance rules (proof, required PPE, crew photos).

Sites, shifts, holidays, leave and per-person site/shift assignment were removed; their old
database tables are left untouched but nothing reads them any more."""
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import rules
from .db import get_db
from .security import current_hr

# Old values (gloves, glasses) are still accepted from older pages, then dropped.
PpeItem = Literal["helmet", "safety_jacket", "blue_shirt", "safety_shoes", "safety_gloves", "safety_glasses"]

router = APIRouter(prefix="/api", tags=["settings"], dependencies=[Depends(current_hr)])


class RulesIn(BaseModel):
    proof: Literal["video", "photo"] = "video"
    ppe_required: list[PpeItem] = list(rules.STANDARD_PPE)
    group_photos: bool = True


@router.get("/settings/attendance")
def get_rules(db: Session = Depends(get_db)):
    return {**rules.defaults(db), "ppe_items": list(rules.PPE_ITEMS)}


@router.put("/settings/attendance")
def put_rules(body: RulesIn, db: Session = Depends(get_db)):
    values = body.model_dump()
    values["ppe_required"] = [k for k in rules.PPE_ITEMS if k in values["ppe_required"]]
    return {**rules.save_defaults(db, values), "ppe_items": list(rules.PPE_ITEMS)}
