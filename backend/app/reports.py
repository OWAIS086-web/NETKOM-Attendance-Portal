"""Attendance, payroll and PPE reports (JSON for the portal, CSV and Excel for download)."""
import io
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .db import Attendance, Person
from .worktime import Calendar, ShiftRule, metrics

from .rules import PPE_ITEMS as PPE_KEYS   # old records may still hold gloves/glasses: ignored
PPE_LABELS = {"helmet": "Helmet", "safety_jacket": "Safety jacket", "blue_shirt": "Blue shirt",
              "safety_shoes": "Safety shoes", "safety_gloves": "Safety gloves", "safety_glasses": "Safety glasses"}


def _check_range(start: date, end: date):
    if end < start:
        raise HTTPException(400, "end is before start")
    if (end - start).days > 731:
        raise HTTPException(400, "Range too long (max 2 years)")


def _people(db: Session, ids, site_id):
    q = db.query(Person).order_by(Person.name)
    if ids is not None:
        q = q.filter(Person.id.in_(ids))
    if site_id is not None:
        q = q.filter(Person.site_id == site_id)
    return q.all()


def build_report(db: Session, start: date, end: date, ids=None, site_id: int | None = None) -> dict:
    _check_range(start, end)
    people = _people(db, ids, site_id)
    cal = Calendar(db, start, end)
    recs = db.query(Attendance).filter(Attendance.day >= start, Attendance.day <= end)
    if ids is not None or site_id is not None:
        recs = recs.filter(Attendance.person_id.in_([p.id for p in people]))
    by_person: dict[int, dict] = {}
    for r in recs.order_by(Attendance.day):
        by_person.setdefault(r.person_id, {})[r.day] = r
    today = date.today()
    last = min(end, today)
    days = [start + timedelta(days=i) for i in range((last - start).days + 1)] if last >= start else []

    out = []
    for p in people:
        shift = cal.shift_of(p)
        rule = ShiftRule.of(shift)
        site = cal.sites.get(p.site_id)
        mine = by_person.get(p.id, {})
        row = {"id": p.id, "name": p.name, "employee_code": p.employee_code,
               "site": site.name if site else None, "shift": shift.name if shift else None,
               "present": 0, "days": 0, "absent": 0, "leave_days": 0, "holidays": 0, "off_days": 0,
               "late_days": 0, "late_min": 0, "early_leave_min": 0, "worked_min": 0, "overtime_min": 0,
               "records": [], "calendar": {}}
        present_on_workdays = 0
        for d in days:
            rec = mine.get(d)
            status = cal.status(p.id, rule, d, rec is not None)
            if status == "absent" and d == today:
                status = "pending"   # the day is not over yet
            row["calendar"][d.isoformat()] = status
            scheduled = d not in cal.holidays and (rule is None or rule.is_workday(d))
            if scheduled:
                row["days"] += 1
            if status == "absent":
                row["absent"] += 1
            elif status.startswith("leave:"):
                row["leave_days"] += 1
            elif status == "holiday":
                row["holidays"] += 1
            elif status == "off":
                row["off_days"] += 1
            if rec is not None and scheduled:
                present_on_workdays += 1
        for d, r in sorted(mine.items()):
            scheduled = d not in cal.holidays and (rule is None or rule.is_workday(d))
            m = metrics(d, r.check_in, r.check_out, rule, scheduled)
            site_r = cal.sites.get(r.site_id)
            row["records"].append({
                "id": r.id, "proof_in": bool(r.proof_in), "proof_out": bool(r.proof_out),
                "day": d.isoformat(), "check_in": r.check_in.isoformat(timespec="seconds"),
                "check_out": r.check_out.isoformat(timespec="seconds") if r.check_out else None,
                "source": r.source, "check_out_source": r.check_out_source, "ppe": r.ppe,
                "site": site_r.name if site_r else None, "liveness": r.liveness, "location": r.location,
                "day_type": "workday" if scheduled else ("holiday" if d in cal.holidays else "off"), **m})
            row["present"] += 1
            row["late_days"] += 1 if m["late_min"] else 0
            for k in ("late_min", "early_leave_min", "overtime_min"):
                row[k] += m[k]
            row["worked_min"] += m["worked_min"] or 0
        expected = row["days"] - row["leave_days"]
        row["percent"] = round(min(100.0, 100 * present_on_workdays / expected), 1) if expected > 0 else 0.0
        out.append(row)
    return {"start": start.isoformat(), "end": end.isoformat(), "days": len(days), "people": out}


def ppe_report(db: Session, start: date, end: date, site_id: int | None = None) -> dict:
    """PPE at check-in: compliance per day and site, and every person who was missing something."""
    _check_range(start, end)
    cal = Calendar(db, start, end)
    q = (db.query(Attendance, Person).join(Person, Person.id == Attendance.person_id)
         .filter(Attendance.day >= start, Attendance.day <= end).order_by(Attendance.day, Person.name))
    if site_id is not None:
        q = q.filter((Attendance.site_id == site_id) | ((Attendance.site_id.is_(None)) & (Person.site_id == site_id)))
    by_day: dict[tuple, dict] = {}
    violations = []
    totals = {"checked": 0, "compliant": 0, **{k: 0 for k in PPE_KEYS}}
    for a, p in q:
        if not a.ppe:
            continue   # manual entries have no photo to check
        sid = a.site_id or p.site_id
        site = cal.sites.get(sid)
        key = (a.day.isoformat(), site.name if site else "No site")
        row = by_day.setdefault(key, {"day": key[0], "site": key[1], "checked": 0, "compliant": 0,
                                      **{k: 0 for k in PPE_KEYS}})
        missing = [k for k in PPE_KEYS if k in a.ppe and not a.ppe[k]]
        for agg in (row, totals):
            agg["checked"] += 1
            agg["compliant"] += 0 if missing else 1
            for k in missing:
                agg[k] += 1
        if missing:
            violations.append({"day": key[0], "site": key[1], "person_id": p.id, "name": p.name,
                               "employee_code": p.employee_code, "missing": missing,
                               "check_in": a.check_in.isoformat(timespec="seconds")})
    return {"start": start.isoformat(), "end": end.isoformat(), "totals": totals,
            "by_day": sorted(by_day.values(), key=lambda r: (r["day"], r["site"])), "violations": violations}


# ------------------------------------------------------------------ downloads
def _hours(minutes) -> float:
    return round((minutes or 0) / 60, 2)


def _time(iso):
    return iso[11:16] if iso else ""


def payroll_rows(rep: dict):
    yield ["Employee code", "Name", "Site", "Shift", "Working days", "Present", "Absent", "Leave days",
           "Holidays", "Late days", "Late (min)", "Early leave (min)", "Hours worked", "Overtime hours",
           "Attendance %"]
    for p in rep["people"]:
        yield [p["employee_code"] or "", p["name"], p["site"] or "", p["shift"] or "", p["days"], p["present"],
               p["absent"], p["leave_days"], p["holidays"], p["late_days"], p["late_min"], p["early_leave_min"],
               _hours(p["worked_min"]), _hours(p["overtime_min"]), p["percent"]]


def daily_rows(rep: dict):
    yield ["Date", "Employee code", "Name", "Site", "Day type", "Check-in", "Check-out", "Hours worked",
           "Late (min)", "Early leave (min)", "Overtime hours", "Source", "Liveness",
           *[PPE_LABELS[k] for k in PPE_KEYS]]
    for p in rep["people"]:
        for r in p["records"]:
            ppe = r["ppe"] or {}
            yield [r["day"], p["employee_code"] or "", p["name"], r["site"] or p["site"] or "", r["day_type"],
                   _time(r["check_in"]), _time(r["check_out"]),
                   _hours(r["worked_min"]) if r["worked_min"] is not None else "",
                   r["late_min"], r["early_leave_min"], _hours(r["overtime_min"]), r["source"], r["liveness"] or "",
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
    violations = [["Date", "Site", "Employee code", "Name", "Check-in", "Missing"]] + [
        [v["day"], v["site"], v["employee_code"] or "", v["name"], _time(v["check_in"]),
         ", ".join(PPE_LABELS[k] for k in v["missing"])] for v in ppe["violations"]]
    return xlsx([("Payroll summary", list(payroll_rows(rep))), ("Daily log", list(daily_rows(rep))),
                 ("PPE missing", violations)])


def ppe_xlsx(ppe: dict) -> bytes:
    by_day = [["Date", "Site", "Checked", "Compliant", *[f"No {PPE_LABELS[k].lower()}" for k in PPE_KEYS]]] + [
        [r["day"], r["site"], r["checked"], r["compliant"], *[r[k] for k in PPE_KEYS]] for r in ppe["by_day"]]
    violations = [["Date", "Site", "Employee code", "Name", "Check-in", "Missing"]] + [
        [v["day"], v["site"], v["employee_code"] or "", v["name"], _time(v["check_in"]),
         ", ".join(PPE_LABELS[k] for k in v["missing"])] for v in ppe["violations"]]
    return xlsx([("By day and site", by_day), ("Who was missing PPE", violations)])
