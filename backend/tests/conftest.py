import pytest

from app import connects


@pytest.fixture(autouse=True)
def no_connectsplus(monkeypatch):
    """Tests never call the real ConnectsPlus; a test that needs it sets connects.fetch / connects.mark itself."""
    monkeypatch.setattr(connects, "URL", "")
    connects.forget()


@pytest.fixture(autouse=True)
def eight_oclock_schedule(monkeypatch):
    """The reminder-round tests were written for rounds at 08:00-11:00 and the app name "ConnectsPlus"; the
    company default is now 09:00-11:00 and "Connect" (see test_new_defaults)."""
    from app import botapi
    monkeypatch.setitem(botapi.DEFAULTS, "reminder_times", ["08:00", "09:00", "10:00", "11:00"])
    monkeypatch.setitem(botapi.DEFAULTS, "app_name", "ConnectsPlus")
