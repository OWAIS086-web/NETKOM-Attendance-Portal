"""Chat parsing: leave dates and reminder times. Pure parsing, easy to test.

Leave dates may be written freely ("I am sick today", "15/12 to 17/12 family function",
"aaj chutti", "kal se 3 din"):
  15/12 sick fever                 one day
  15-12 to 17-12 annual family     a range (to / till / until / - between the dates)
  today | tomorrow | aaj | kal     (kal = tomorrow)
  for 3 days / 3 din               a range starting on the date found (default today)
  remind 07:30 17:00   remind in 7:30   remind out 5pm   remind off   remind on   remind
"""
from __future__ import annotations

import re
from datetime import date, timedelta

LEAVE_KINDS = ("annual", "sick", "casual", "unpaid", "other")
KIND_WORDS = {"annual": "annual", "vacation": "annual", "holiday": "annual", "sick": "sick", "ill": "sick",
              "medical": "sick", "fever": "sick", "bimar": "sick", "beemar": "sick", "bukhar": "sick",
              "hospital": "sick", "doctor": "sick", "casual": "casual", "unpaid": "unpaid",
              "emergency": "other", "other": "other", "family": "casual", "shadi": "casual", "wedding": "casual",
              "funeral": "other", "personal": "casual"}
MONTHS = {m: i + 1 for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}

LEAVE_HELP = ("📝 Send the date(s) and the reason, for example:\n"
              "• *today sick*\n• *20/12 to 24/12 family visit*\n• *tomorrow for 2 days*")
REMIND_HELP = ("⏰ Reminder commands:\n• *remind 07:30 17:00* (check-in and check-out times)\n"
               "• *remind in 07:30* or *remind out 17:30*\n• *remind off* to stop, *remind on* for the company times\n"
               "• *remind* to see your times")

_DATE = re.compile(
    r"\b(today|tomorrow|tmrw|aaj|kal|"
    r"(\d{4})-(\d{1,2})-(\d{1,2})|"
    r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?|"
    r"(\d{1,2})\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+(\d{4}))?)\b", re.I)


def _make(y: int | None, m: int, d: int, today: date) -> date | None:
    try:
        if y is not None:
            return date(y + 2000 if y < 100 else y, m, d)
        out = date(today.year, m, d)
        return date(today.year + 1, m, d) if out < today - timedelta(days=60) else out
    except ValueError:
        return None


def _to_date(mt: re.Match, today: date) -> date | None:
    word = mt.group(1).lower()
    if word in ("today", "aaj"):
        return today
    if word in ("tomorrow", "tmrw", "kal"):
        return today + timedelta(days=1)
    if mt.group(2):
        return _make(int(mt.group(2)), int(mt.group(3)), int(mt.group(4)), today)
    if mt.group(5):
        return _make(int(mt.group(7)) if mt.group(7) else None, int(mt.group(6)), int(mt.group(5)), today)
    return _make(int(mt.group(10)) if mt.group(10) else None, MONTHS[mt.group(9).lower()[:3]],
                 int(mt.group(8)), today)


_DAYS = re.compile(r"\b(\d{1,2})\s*(days?|din)\b", re.I)


def parse_leave(text: str, today: date) -> dict | str:
    """{"start", "end", "kind", "note"} or an error message for the employee."""
    body = re.sub(r"^\s*(leave|chutti|chhutti)\b", "", text.strip(), flags=re.I)
    found = list(_DATE.finditer(body))
    span = _DAYS.search(body)
    if not found and not span:
        return "❓ I could not find the date.\n\n" + LEAVE_HELP
    dates = [_to_date(m, today) for m in found[:2]] or [today]
    if any(d is None for d in dates):
        return "❓ That date does not exist. Please check it.\n\n" + LEAVE_HELP
    start, end = dates[0], dates[-1]
    if span and len(found) < 2 and 1 <= int(span.group(1)) <= 60:
        end = start + timedelta(days=int(span.group(1)) - 1)
        body = body[:span.start()] + " " + body[span.end():]
    if end < start:
        return "❓ The leave ends before it starts. Please check the dates."
    if (end - start).days > 60:
        return "❓ That is more than 60 days. Please contact HR for long leave."
    rest = body
    for m in reversed(found[:2]):
        rest = rest[:m.start()] + " " + rest[m.end():]
    words = rest.split()
    kind = "other"
    for w in words:
        k = KIND_WORDS.get(re.sub(r"\W", "", w.lower()))
        if k:
            kind = k
            words.remove(w)
            break
    filler = ("to", "till", "until", "from", "-", "leave", "for", "i", "am", "on", "se", "tak", "hai", "hoon", "me",
              "chutti", "chhutti", "off", "need", "want", "please", "pls", "a", "the", "will", "be", "my")
    note = " ".join(w for w in words if w.lower().strip(".,!") not in filler)
    return {"start": start, "end": end, "kind": kind, "note": note[:200] or None}


_TIME = re.compile(r"^(\d{1,2})(?::|\.)?(\d{2})?\s*(am|pm)?$", re.I)


def parse_time(word: str) -> str | None:
    m = _TIME.match(word.strip())
    if not m:
        return None
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if not m.group(2) and not ap:
        return None            # a bare number is not a time
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None


def parse_remind(text: str) -> dict | str | None:
    """None = just show the times; {"check_in": .., "check_out": ..} (None = keep, "" = default,
    "off"); or an error message."""
    words = re.sub(r"^\s*(remind(er)?s?)\b", "", text.strip(), flags=re.I).split()
    low = [w.lower() for w in words]
    if not words:
        return None
    if low[0] in ("off", "stop", "no"):
        return {"check_in": "off", "check_out": "off"}
    if low[0] in ("on", "default", "start", "yes"):
        return {"check_in": "", "check_out": ""}
    if low[0] in ("in", "out") and len(words) >= 2:
        t = "off" if low[1] == "off" else parse_time("".join(words[1:3]) if len(words) > 2 and low[2] in ("am", "pm")
                                                     else words[1])
        if t is None:
            return "❓ I did not understand the time. Use for example *remind in 07:30*."
        return {"check_in": t, "check_out": None} if low[0] == "in" else {"check_in": None, "check_out": t}
    joined = re.sub(r"\s+(am|pm)\b", r"\1", " ".join(low)).split()
    times = [parse_time(w) for w in joined if w not in ("and", "to", "-")]
    if not times or any(t is None for t in times) or len(times) > 2:
        return "❓ I did not understand.\n\n" + REMIND_HELP
    return {"check_in": times[0], "check_out": times[1] if len(times) > 1 else None}
