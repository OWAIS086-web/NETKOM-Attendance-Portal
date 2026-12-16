"""Reminders for everyone ConnectsPlus lists as not checked in."""
from datetime import datetime

from bot import app_reminders as AR
from tests.conftest import PHONE


class FakeConnects:
    def __init__(self, people, present=()):
        self.people, self.present, self.calls = people, list(present), 0

    def pending_checkout(self):
        self.calls += 1
        return self.present

    def not_marked(self):
        self.calls += 1
        return self.people


PEOPLE = [{"resourceID": 1, "name": "abdul sattar", "phoneNumber": "0521150452"},
          {"resourceID": 2, "name": "Irfan", "phoneNumber": "559438551"},
          {"resourceID": 3, "name": "Ali", "phoneNumber": "+" + PHONE},          # on the bot's list: portal reminds
          {"resourceID": 4, "name": "Bad", "phoneNumber": "12"}]


def setup(handler, backend, when, people=PEOPLE):
    backend.settings = {**backend.settings, "reminders": True, "app_reminders": True, "app_reminder_rounds": 2,
                        "reminder_times": ["08:00", "09:00", "10:00"], "window_min": 180, "app_name": "ConnectsPlus"}
    handler.connects = FakeConnects(people)
    handler._now = lambda: when.timestamp()
    handler._sleep = lambda s: None
    sent = []
    return sent, lambda phone, text: sent.append((phone, text))


def test_intl_phone():
    assert AR.intl_phone("0521150452", "971") == "971521150452"
    assert AR.intl_phone("559438551", "971") == "971559438551"
    assert AR.intl_phone("+971 54 311 0071", "971") == "971543110071"
    assert AR.intl_phone("00923001234567", "971") == "923001234567"
    assert AR.intl_phone("12", "971") == ""


def test_due_round():
    times = ["08:00", "09:00"]
    assert AR.due_round(datetime(2026, 12, 16, 7, 59), times, 180) is None
    assert AR.due_round(datetime(2026, 12, 16, 8, 30), times, 180)[0] == 0
    assert AR.due_round(datetime(2026, 12, 16, 9, 1), times, 180)[0] == 1
    assert AR.due_round(datetime(2026, 12, 16, 12, 1), times, 180) is None     # 3 h after the last round


def test_reminds_missing_people_once_per_round(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    assert handler.app_reminders(send) == 2
    assert [p for p, _ in sent] == ["971521150452", "971559438551"]
    assert "Hi Abdul" in sent[0][1] and "*ConnectsPlus*" in sent[0][1]
    assert handler.app_reminders(send) == 0 and handler.connects.calls == 1     # round done: not asked again
    handler._now = lambda: datetime(2026, 12, 16, 9, 5).timestamp()
    assert handler.app_reminders(send) == 2 and "Reminder 2 of 2" in sent[-1][1]
    handler._now = lambda: datetime(2026, 12, 16, 10, 5).timestamp()           # only 2 rounds for them
    assert handler.app_reminders(send) == 0


def test_limit_carries_over_to_next_run(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    assert handler.app_reminders(send, limit=1) == 1
    assert handler.app_reminders(send, limit=5) == 1
    assert len({p for p, _ in sent}) == 2


def test_switched_off(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    backend.settings["app_reminders"] = False
    assert handler.app_reminders(send) == 0 and handler.connects.calls == 0


def test_connectsplus_down_sends_nothing(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))

    def boom():
        raise OSError("down")
    handler.connects.not_marked = boom
    assert handler.app_reminders(send) == 0 and sent == []


def test_present_people_get_only_a_checkout_reminder(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 17, 5))
    backend.settings["check_out"] = "17:00"
    handler.connects = FakeConnects(PEOPLE, present=[{"name": "sara x", "phoneNumber": "0501234567"},
                                                     {"name": "Ali", "phoneNumber": "+" + PHONE}])
    assert handler.app_reminders(send) == 1
    assert sent == [("971501234567", "⏰ Sara, don't forget to *check out* on *ConnectsPlus* before you leave.")]
    assert handler.app_reminders(send) == 0          # once a day
