"""Attendance, payroll and PPE reports (JSON for the portal, CSV and Excel for download)."""
import io
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .db import Attendance, Leave, Person
from .worktime import worked_min

from .rules import PPE_ITEMS as PPE_KEYS   # old records may still hold gloves/glasses: ignored
PPE_LABELS = {"helmet": "Helmet", "safety_jacket": "Safety jacket", "blue_shirt": "Blue shirt",
              "safety_shoes": "Safety shoes", "safety_gloves": "Safety gloves", "safety_glasses": "Safety glasses"}


def _check_range(start: date, end: date):
    if end < start:
        raise HTTPException(400, "end is before start")
    if (end - start).days > 731:
        raise HTTPException(400, "Range too long (max 2 years)")


def _people(db: Session, ids):
    q = db.query(Person).order_by(Person.name)
    if ids is not None:
        q = q.filter(Person.id.in_(ids))
    return q.all()


def build_report(db: Session, start: date, end: date, ids=None) -> dict:
    """Per person: days in the range (up to today), present, absent, leave, hours worked, and the
    records. A day is present, leave (approved leave asked for on WhatsApp), absent, or pending
    (today, not over yet)."""
    _check_range(start, end)
    people = _people(db, ids)
    recs = db.query(Attendance).filter(Attendance.day >= start, Attendance.day <= end)
    if ids is not None:
        recs = recs.filter(Attendance.person_id.in_([p.id for p in people]))
    by_person: dict[int, dict] = {}
    for r in recs.order_by(Attendance.day):
        by_person.setdefault(r.person_id, {})[r.day] = r
    leave: dict[int, list[Leave]] = {}
    for lv in db.query(Leave).filter(Leave.start <= end, Leave.end >= start, Leave.status == "approved"):
        leave.setdefault(lv.person_id, []).append(lv)
    today = date.today()
    last = min(end, today)
    days = [start + timedelta(days=i) for i in range((last - start).days + 1)] if last >= start else []

    out = []
    for p in people:
        mine = by_person.get(p.id, {})
        row = {"id": p.id, "name": p.name, "employee_code": p.employee_code,
               "present": 0, "days": len(days), "absent": 0, "leave_days": 0, "worked_min": 0, "records": [],
               "calendar": {}}
        mine_leave = leave.get(p.id, [])
        present_days = 0
        for d in days:
            if d in mine:
                status = "present"
                present_days += 1
            elif any(lv.start <= d <= lv.end for lv in mine_leave):
                status = "leave"
                row["leave_days"] += 1
            else:
                status = "pending" if d == today else "absent"
            row["calendar"][d.isoformat()] = status
            row["absent"] += status == "absent"
        for d, r in sorted(mine.items()):
            worked = worked_min(r.check_in, r.check_out)
            row["records"].append({
                "id": r.id, "proof_in": bool(r.proof_in), "proof_out": bool(r.proof_out),
                "day": d.isoformat(), "check_in": r.check_in.isoformat(timespec="seconds"),
                "check_out": r.check_out.isoformat(timespec="seconds") if r.check_out else None,
                "source": r.source, "check_out_source": r.check_out_source, "ppe": r.ppe,
                "liveness": r.liveness, "location": r.location, "worked_min": worked})
            row["present"] += 1
            row["worked_min"] += worked or 0
        expected = len(days) - row["leave_days"]
        row["percent"] = round(min(100.0, 100 * present_days / expected), 1) if expected > 0 else 0.0
        out.append(row)
    return {"start": start.isoformat(), "end": end.isoformat(), "days": len(days), "people": out}


def ppe_report(db: Session, start: date, end: date) -> dict:
    """PPE at check-in: compliance per day, and every person who was missing something."""
    _check_range(start, end)
    q = (db.query(Attendance, Person).join(Person, Person.id == Attendance.person_id)
         .filter(Attendance.day >= start, Attendance.day <= end).order_by(Attendance.day, Person.name))
    by_day: dict[str, dict] = {}
    violations = []
    totals = {"checked": 0, "compliant": 0, **{k: 0 for k in PPE_KEYS}}
    for a, p in q:
        if not a.ppe:
            continue   # manual entries have no photo to check
        key = a.day.isoformat()
        row = by_day.setdefault(key, {"day": key, "checked": 0, "compliant": 0, **{k: 0 for k in PPE_KEYS}})
        missing = [k for k in PPE_KEYS if k in a.ppe and not a.ppe[k]]
        for agg in (row, totals):
            agg["checked"] += 1
            agg["compliant"] += 0 if missing else 1
            for k in missing:
                agg[k] += 1
        if missing:
            violations.append({"day": key, "person_id": p.id, "name": p.name,
                               "employee_code": p.employee_code, "missing": missing,
                               "check_in": a.check_in.isoformat(timespec="seconds")})
    return {"start": start.isoformat(), "end": end.isoformat(), "totals": totals,
            "by_day": sorted(by_day.values(), key=lambda r: r["day"]), "violations": violations}


# ------------------------------------------------------------------ downloads
def _hours(minutes) -> float:
    return round((minutes or 0) / 60, 2)


def _time(iso):
    return iso[11:16] if iso else ""


def payroll_rows(rep: dict):
    yield ["Employee code", "Name", "Days", "Present", "Absent", "Leave", "Hours worked", "Attendance %"]
    for p in rep["people"]:
        yield [p["employee_code"] or "", p["name"], p["days"], p["present"], p["absent"], p["leave_days"],
               _hours(p["worked_min"]), p["percent"]]


def daily_rows(rep: dict):
    yield ["Date", "Employee code", "Name", "Check-in", "Check-out", "Hours worked", "Source", "Liveness",
           *[PPE_LABELS[k] for k in PPE_KEYS]]
    for p in rep["people"]:
        for r in p["records"]:
            ppe = r["ppe"] or {}
            yield [r["day"], p["employee_code"] or "", p["name"], _time(r["check_in"]), _time(r["check_out"]),
                   _hours(r["worked_min"]) if r["worked_min"] is not None else "", r["source"], r["liveness"] or "",
                   *[("Yes" if ppe[k] else "No") if k in ppe else "" for k in PPE_KEYS]]


def xlsx(sheets: list[tuple[str, list[list]]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in sheets:
        ws = wb.create_sheet(title[:31])
        for row in rows:
            ws.append(row)
        if ws.max_row:
            for cell in ws[1]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="0F766E")
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for i, col in enumerate(ws.columns, 1):
                width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
                ws.column_dimensions[get_column_letter(i)].width = min(40, max(10, width + 2))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def payroll_xlsx(rep: dict, ppe: dict) -> bytes:
    violations = [["Date", "Employee code", "Name", "Check-in", "Missing"]] + [
        [v["day"], v["employee_code"] or "", v["name"], _time(v["check_in"]),
         ", ".join(PPE_LABELS[k] for k in v["missing"])] for v in ppe["violations"]]
    return xlsx([("Payroll summary", list(payroll_rows(rep))), ("Daily log", list(daily_rows(rep))),
                 ("PPE missing", violations)])


def ppe_xlsx(ppe: dict) -> bytes:
    by_day = [["Date", "Checked", "Compliant", *[f"No {PPE_LABELS[k].lower()}" for k in PPE_KEYS]]] + [
        [r["day"], r["checked"], r["compliant"], *[r[k] for k in PPE_KEYS]] for r in ppe["by_day"]]
    violations = [["Date", "Employee code", "Name", "Check-in", "Missing"]] + [
        [v["day"], v["employee_code"] or "", v["name"], _time(v["check_in"]),
         ", ".join(PPE_LABELS[k] for k in v["missing"])] for v in ppe["violations"]]
    return xlsx([("By day", by_day), ("Who was missing PPE", violations)])
