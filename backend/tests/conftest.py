import pytest

from app import connects


@pytest.fixture(autouse=True)
def no_connectsplus(monkeypatch):
    """Tests never call the real ConnectsPlus; a test that needs it sets connects.fetch / connects.mark itself."""
    monkeypatch.setattr(connects, "URL", "")
    connects.forget()
