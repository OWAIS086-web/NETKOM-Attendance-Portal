"""ConnectsPlus: phone matching, reminders that follow the app, check-ins sent to the app."""
from datetime import date, datetime, time

import pytest

from app import botapi, connects
from app import worktime as W
from app.db import BotMessage
from tests.test_bot_features import client, db, people  # noqa: F401  (fixtures)

LISTS = {"success": True, "date": "x",
         "notMarked": [{"resourceID": 7, "name": "Ali Khan", "phoneNumber": "+92 300 111 1111"}],
         "pendingCheckout": [{"resourceID": 9, "name": "Sara Noor", "whatsAppNumber": "03002222222"}]}


@pytest.fixture
def app_lists(monkeypatch):
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_get", lambda path: LISTS)
    connects.forget()


def test_phone_key_matches_formats():
    assert connects.phone_key("+971 52 123 4567") == connects.phone_key("0521234567") == "521234567"
    assert connects.phone_key("971521234567") == "521234567" and connects.phone_key("12") == ""


def test_status_from_lists(app_lists):
    assert connects.status("923001111111") == connects.NOT_MARKED
    assert connects.status("923002222222") == connects.PENDING_CHECKOUT
    assert connects.status("923003333333") == connects.NOT_LISTED
    assert connects.status(None) is None


def test_unreachable_connectsplus_changes_nothing(monkeypatch):
    monkeypatch.setattr(connects, "URL", "https://connects.test")

    def boom(path):
        raise OSError("down")
    monkeypatch.setattr(connects, "_get", boom)
    assert connects.fetch() is None and connects.status("923001111111") is None


def test_reminders_follow_connectsplus(db, people, app_lists, monkeypatch):
    ali, sara, _ = people
    today = date.today()
    botapi.queue_reminders(db, datetime.combine(today, time(8, 5)))
    # Ali has not checked in on ConnectsPlus: reminded. Sara has: no check-in reminder.
    assert sorted(m.person_id for m in db.query(BotMessage) if m.key.startswith("in:")) == [ali.id]
    monkeypatch.setattr(connects, "_get", lambda path: {**LISTS, "notMarked": []})    # Ali not on ConnectsPlus
    connects.forget()
    botapi.queue_reminders(db, datetime.combine(today, time(9, 5)))
    assert sorted(m.person_id for m in db.query(BotMessage) if m.key.startswith("in:")) == [ali.id, ali.id]
    botapi.queue_reminders(db, datetime.combine(today, time(17, 1)))
    out = [m for m in db.query(BotMessage) if m.key.startswith("out:")]
    assert [m.person_id for m in out] == [sara.id] and "ConnectsPlus" in out[0].text


def test_queued_reminder_dropped_once_app_shows_checkin(db, people, app_lists, monkeypatch):
    ali, _, _ = people
    botapi.queue_reminders(db, datetime.combine(date.today(), time(8, 5)))
    monkeypatch.setattr(botapi, "queue_reminders", lambda db: None)
    monkeypatch.setattr(connects, "_get", lambda path: {**LISTS, "notMarked": [],
                                                         "pendingCheckout": LISTS["notMarked"]})
    connects.forget()
    assert client(db, botapi.router).get("/api/bot/outbox").json()["messages"] == []


def test_app_status_endpoint(db, people, app_lists):
    ali, sara, nophone = people
    c = client(db, botapi.router)
    assert c.get(f"/api/bot/app-status/{ali.id}").json() == {"state": "not_marked"}
    assert c.get(f"/api/bot/app-status/{sara.id}").json() == {"state": "pending_checkout"}
    assert c.get(f"/api/bot/app-status/{nophone.id}").json() == {"state": "unknown"}


def test_push_marks_only_what_connectsplus_lacks(app_lists, monkeypatch):
    calls = []
    monkeypatch.setattr(connects, "mark", lambda rid, inn: calls.append((rid, inn)) or True)
    monkeypatch.setattr(connects.threading, "Thread", lambda target, **kw: type("T", (), {"start": lambda s: target()})())
    connects.push("923001111111", "check_in")     # not marked on the app -> CheckedIn
    connects.push("923002222222", "check_out")    # pending checkout -> CheckedOut
    connects.push("923002222222", "check_in")     # already checked in on the app -> nothing
    connects.push("923001111111", "already")
    assert calls == [(7, True), (9, False)]


def test_mark_posts_resource_and_status(monkeypatch):
    sent = []
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_post", lambda path, fields: sent.append((path, fields)) or {"success": True})
    assert connects.mark(7, True) and connects.mark(7, False)
    assert sent == [("/ResourceAttendance/MarkAttendance", {"resourceID": 7, "status": "CheckedIn"}),
                    ("/ResourceAttendance/MarkAttendance", {"resourceID": 7, "status": "CheckedOut"})]


def test_saving_phone_numbers_checks_their_length(db, people, tmp_path, monkeypatch):
    from app import whatsapp_ctl
    monkeypatch.setattr(whatsapp_ctl, "EMPLOYEES", tmp_path / "employees.csv")
    ali, _, _ = people
    c = client(db, whatsapp_ctl.router)
    url = "/api/whatsapp/employees"
    assert c.put(url, json=[{"person_id": ali.id, "phone": "+92 319 123458"}]).status_code == 400   # digit missing
    assert c.put(url, json=[{"person_id": ali.id, "phone": "03191234580"}]).status_code == 400       # no country code
    assert c.put(url, json=[{"person_id": ali.id, "phone": "+92 319 1234580"}]).json() == {"saved": 1}
