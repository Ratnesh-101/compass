"""Shared user-facing Tavily wording. Single source of truth for the daily-limit message."""

import contextvars
from typing import Optional

TAVILY_LIMIT_MESSAGE = (
    "Web search has reached its daily limit; it resets at 05:30 IST. "
    "I can't verify live facts right now."
)
TAVILY_GUEST_BUSY_MESSAGE = (
    "Web search is busy for guest sessions today. Signing in, or trying again after 05:30 IST, helps."
)
TAVILY_UNAVAILABLE_MESSAGE = "Web search is temporarily unavailable. Please try again in a few minutes."


def message_for_reason(reason: Optional[str]) -> str:
    """User-facing wording for a web-search failure reason ('budget', 'guest_busy', anything else = unavailable)."""
    if reason == "budget":
        return TAVILY_LIMIT_MESSAGE
    if reason == "guest_busy":
        return TAVILY_GUEST_BUSY_MESSAGE
    return TAVILY_UNAVAILABLE_MESSAGE


# Why the last chat web fallback could not search: 'budget' (daily limit), 'unavailable', 'error', or None.
web_failure_reason: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("web_failure_reason", default=None)


def record_web_failure(result: object) -> None:
    """Remember why a search_web result failed ('budget' for the daily limit); None clears it."""
    data = result.get("data") if isinstance(result, dict) else None
    reason = data.get("reason") if isinstance(data, dict) else None
    web_failure_reason.set(str(reason) if reason else None)
