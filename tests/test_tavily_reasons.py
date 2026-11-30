import pytest
from fastapi import HTTPException

from backend.services.tavily_messages import (
    TAVILY_GUEST_BUSY_MESSAGE,
    TAVILY_LIMIT_MESSAGE,
    TAVILY_UNAVAILABLE_MESSAGE,
    message_for_reason,
)
from backend.services.web_answer import _failure_reason, _friendly_check_message
from backend.services.chat_offline_facts import offline_current_facts_text


def test_message_per_reason():
    assert message_for_reason("budget") == TAVILY_LIMIT_MESSAGE
    assert message_for_reason("guest_busy") == TAVILY_GUEST_BUSY_MESSAGE
    assert message_for_reason("unavailable") == TAVILY_UNAVAILABLE_MESSAGE
    assert message_for_reason("error") == TAVILY_UNAVAILABLE_MESSAGE
    assert message_for_reason(None) == TAVILY_UNAVAILABLE_MESSAGE


def test_limit_message_makes_no_false_promise():
    assert "can still answer" not in TAVILY_LIMIT_MESSAGE
    assert "05:30 IST" in TAVILY_LIMIT_MESSAGE
    assert "05:30" not in TAVILY_UNAVAILABLE_MESSAGE


def test_failure_reason_mapping():
    assert _failure_reason(HTTPException(429, detail="Global daily Tavily credit cap (100 credits) reached.")) == "budget"
    assert _failure_reason(
        HTTPException(429, detail="Online searching is busy for guest sessions today. Sign in or try again tomorrow.")
    ) == "guest_busy"
    assert _failure_reason(HTTPException(503, detail={"code": "tavily_budget_error"})) == "unavailable"
    assert _failure_reason(RuntimeError("tavily unconfigured")) == "unavailable"
    assert _failure_reason(ValueError("boom")) == "error"


@pytest.mark.parametrize("reason", ["budget", "guest_busy", "unavailable", "error"])
def test_offline_facts_uses_reason_message(reason):
    assert offline_current_facts_text("anything the model said v3.99.1", reason=reason) == message_for_reason(reason)
    assert _friendly_check_message(reason) == message_for_reason(reason)


@pytest.mark.asyncio
async def test_guest_db_error_is_unavailable_not_a_limit(monkeypatch):
    from backend.services import budget_context, budgets

    class _BoomPool:
        def acquire(self):
            raise OSError("db down")

    ident = budget_context.BudgetIdentity(identity_id="guest:test", is_guest=True)
    token = budget_context.bind_identity(ident)
    try:
        with pytest.raises(HTTPException) as exc:
            await budgets.reserve_tavily_credits(1, pool=_BoomPool())
    finally:
        budget_context.reset_identity(token)
    assert exc.value.status_code == 503
    assert exc.value.detail["message"] == TAVILY_UNAVAILABLE_MESSAGE
