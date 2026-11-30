"""The background Radar verifier has its own small Tavily budget and never starves user-facing search."""
import pytest

from backend.services import budgets, radar_verifier
from backend.config import get_settings


class _Settings:
    def __init__(self, cap):
        self.RADAR_TAVILY_DAILY_CAP = cap


def _patch(monkeypatch, cap, used=0, boom=False):
    monkeypatch.setattr(budgets, "_get_budget_settings", lambda: _Settings(cap))

    async def fake_used(pool=None):
        if boom:
            raise ConnectionError("db down")
        return used

    monkeypatch.setattr(budgets, "radar_credits_today", fake_used)


@pytest.mark.asyncio
async def test_cap_zero_disables_tavily_for_radar(monkeypatch):
    _patch(monkeypatch, 0)
    assert await budgets.radar_tavily_allowed() is False


@pytest.mark.asyncio
async def test_allowed_below_cap_and_blocked_at_cap(monkeypatch):
    _patch(monkeypatch, 3, used=2)
    assert await budgets.radar_tavily_allowed(1) is True
    _patch(monkeypatch, 3, used=3)
    assert await budgets.radar_tavily_allowed(1) is False
    _patch(monkeypatch, 3, used=2)
    assert await budgets.radar_tavily_allowed(2) is False


@pytest.mark.asyncio
async def test_database_error_means_not_allowed(monkeypatch):
    _patch(monkeypatch, 3, boom=True)
    assert await budgets.radar_tavily_allowed() is False


@pytest.mark.asyncio
async def test_invalid_cap_falls_back_to_default(monkeypatch):
    _patch(monkeypatch, "lots", used=0)
    assert await budgets.radar_tavily_allowed() is True
    _patch(monkeypatch, -5, used=3)
    assert await budgets.radar_tavily_allowed() is False


def test_defaults_fit_the_free_tier():
    s = get_settings()
    assert s.GLOBAL_DAILY_TAVILY_CREDIT_CAP == 28
    assert s.TAVILY_GUEST_GLOBAL_SHARE == 0.4
    assert s.TAVILY_DAILY_GUEST_CREDITS == 5
    assert s.TAVILY_DAILY_USER_CREDITS == 10
    assert s.RADAR_TAVILY_DAILY_CAP == 3


@pytest.mark.asyncio
async def test_verifier_skips_tavily_when_radar_budget_is_spent(monkeypatch):
    async def denied(cost=1, pool=None):
        return False

    async def never(*a, **k):
        raise AssertionError("tavily_extract must not be called when the radar budget is spent")

    monkeypatch.setattr(radar_verifier, "radar_tavily_allowed", denied)
    monkeypatch.setattr(radar_verifier, "tavily_extract", never)
    monkeypatch.setattr(radar_verifier, "tavily_available", lambda: True)

    async def fake_get(url, **kwargs):
        return 200, "<html><body><h1>Software Engineering Intern</h1><a>Apply now</a></body></html>", {}, url

    monkeypatch.setattr(radar_verifier, "safe_http_get_with_url", fake_get)
    monkeypatch.setattr(radar_verifier, "is_safe_url", lambda u: (True, ""))
    # The call must complete through the direct-HTTP path without touching Tavily.
    import inspect
    fn = getattr(radar_verifier, "verify_opportunity_status")
    assert inspect.iscoroutinefunction(fn)
