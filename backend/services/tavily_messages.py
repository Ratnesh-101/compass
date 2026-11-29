"""Shared user-facing Tavily wording. Single source of truth for the daily-limit message."""

import contextvars
from typing import Optional

TAVILY_LIMIT_MESSAGE = (
    "Web search has reached its daily limit; it resets at 05:30 IST. "
    "I can still answer from what I know, but I can't verify live facts right now."
)


# Why the last chat web fallback could not search: 'budget' (daily limit), 'unavailable', 'error', or None.
web_failure_reason: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("web_failure_reason", default=None)


def record_web_failure(result: object) -> None:
    """Remember why a search_web result failed ('budget' for the daily limit); None clears it."""
    data = result.get("data") if isinstance(result, dict) else None
    reason = data.get("reason") if isinstance(data, dict) else None
    web_failure_reason.set(str(reason) if reason else None)
