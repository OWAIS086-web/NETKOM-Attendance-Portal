"""Authorized sender phone -> employee (person_id in the attendance database)."""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path


class EmployeeFileError(ValueError):
    pass


@dataclass(frozen=True)
class Employee:
    phone: str
    person_id: int
    name: str


def normalize_phone(raw: str) -> str:
    """Digits only, international format without '+' or '00' prefix."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    return digits


def mask_phone(phone: str) -> str:
    return phone if len(phone) < 7 else f"{phone[:3]}****{phone[-3:]}"


def _tails(employees: list[Employee]) -> dict[str, Employee]:
    """Last 9 digits -> employee, leaving out endings two employees share."""
    out: dict[str, Employee | None] = {}
    for e in employees:
        t = e.phone[-9:]
        out[t] = None if t in out else e
    return {t: e for t, e in out.items() if e is not None}


class EmployeeDirectory:
    def __init__(self, employees: list[Employee], path: Path | None = None):
        self._by_phone = {e.phone: e for e in employees}
        self._by_tail = _tails(employees)
        self._path = path
        self._mtime = path.stat().st_mtime if path and path.exists() else 0.0

    def reload_if_changed(self) -> None:
        """Pick up edits made from the portal without restarting the bot."""
        if not self._path:
            return
        try:
            m = self._path.stat().st_mtime
            if m != self._mtime:
                fresh = EmployeeDirectory.from_csv(self._path)
                self._by_phone, self._by_tail = fresh._by_phone, fresh._by_tail
                self._mtime = m
        except (OSError, EmployeeFileError):
            pass  # keep the last good list

    def reload(self) -> None:
        """Read the file again now (after a self-registration), even within the same second."""
        self._mtime = -1.0
        self.reload_if_changed()

    def lookup(self, phone: str) -> Employee | None:
        """By the full number, else by its last 9 digits (a number saved as 0300..., 300... or +92 300...
        is the same phone) when exactly one employee has them."""
        p = normalize_phone(phone)
        return self._by_phone.get(p) or (self._by_tail.get(p[-9:]) if len(p) >= 9 else None)

    def __len__(self) -> int:
        return len(self._by_phone)

    @classmethod
    def from_csv(cls, path: Path) -> "EmployeeDirectory":
        """CSV columns: phone,person_id,name (header required). Phone in international format."""
        try:
            f = open(path, newline="", encoding="utf-8-sig")
        except OSError as exc:
            raise EmployeeFileError(f"Cannot read employees file {path}: {exc}") from exc
        out: list[Employee] = []
        seen_phone: set[str] = set()
        seen_pid: set[int] = set()
        with f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or not {"phone", "person_id"} <= {h.strip() for h in reader.fieldnames}:
                raise EmployeeFileError("Employees file needs columns: phone,person_id[,name]")
            for n, row in enumerate(reader, start=2):
                row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
                phone = normalize_phone(row["phone"])
                if len(phone) < 8:
                    raise EmployeeFileError(f"Line {n}: invalid phone {row['phone']!r}")
                try:
                    pid = int(row["person_id"])
                except ValueError as exc:
                    raise EmployeeFileError(f"Line {n}: person_id must be a number") from exc
                if phone in seen_phone or pid in seen_pid:
                    raise EmployeeFileError(f"Line {n}: duplicate phone or person_id")
                seen_phone.add(phone)
                seen_pid.add(pid)
                out.append(Employee(phone, pid, row.get("name", "")))
        return cls(out, path)

