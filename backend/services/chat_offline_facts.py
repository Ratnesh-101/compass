"""Offline answer to a current-facts question: only the honest fallback, never model-generated facts."""
from __future__ import annotations

import re
from typing import Optional

from backend.services.chat_stream_extras import CURRENT_FACTS_OFFLINE_PREFIX
from backend.services.tavily_messages import message_for_reason

OFFLINE_VERSION_NOTE = (
    "I can't confirm the current version number without checking online. "
    "The official release page or download site lists the latest one."
)
OFFLINE_HEAD = "I can't check online right now, so I can't confirm the latest."
OFFLINE_WHERE_TO_LOOK = "The official website or release page lists the current answer."
_VERSION_NUMBER_RE = re.compile(r"\bv?\d{1,4}\.\d{1,4}(?:\.\d{1,4}){0,2}\b|\b(?:version|v)\s?\d{1,4}\b", re.IGNORECASE)


def offline_current_facts_text(text: str, reason: Optional[str] = None) -> str:
    """Offline answer to a 'latest ...' question. Nothing could be checked, so the reply is only the honest
    fallback (the daily-limit message when `reason == 'budget'`, otherwise a plain offline line) plus where to
    look. Model-generated content is dropped: it is from memory, may be stale, and may be invented."""
    if reason in ("budget", "guest_busy", "unavailable", "error"):
        return message_for_reason(reason)
    body = (text or "").strip()
    had_version = bool(_VERSION_NUMBER_RE.search(body))
    where = OFFLINE_VERSION_NOTE if had_version else OFFLINE_WHERE_TO_LOOK
    return f"{OFFLINE_HEAD} {where}"
