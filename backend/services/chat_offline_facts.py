"""Offline answer to a current-facts question: no stale version numbers, no offers of actions nothing ran."""
from __future__ import annotations

import re
from typing import Optional

from backend.services.chat_stream_extras import CURRENT_FACTS_OFFLINE_PREFIX
from backend.services.tavily_messages import TAVILY_LIMIT_MESSAGE

OFFLINE_VERSION_NOTE = (
    "I can't confirm the current version number without checking online. "
    "The official release page or download site lists the latest one."
)
OFFLINE_WHERE_TO_LOOK = "The official website or release page lists the current answer."
_VERSION_NUMBER_RE = re.compile(r"\bv?\d{1,4}\.\d{1,4}(?:\.\d{1,4}){0,2}\b|\b(?:version|v)\s?\d{1,4}\b", re.IGNORECASE)
# A sentence that offers to do something (note, remind, schedule, track) is dropped: no tool ran in this reply.
_OFFER_RE = re.compile(
    r"\b(?:i'?ll|i will|i can|i could|i'd|let me|want me to|would you like|shall i|happy to|if you'd like|if you like)\b",
    re.IGNORECASE,
)
_ACTION_RE = re.compile(
    r"\b(?:watch ?list|check-?ins?|remind(?:er)?s?|schedul\w*|follow-?ups?|notify|notif\w*|calendar|"
    r"keep track|track (?:it|this|that)|note (?:it|this|that)|add (?:it|this|that) to|set (?:up )?an? )",
    re.IGNORECASE,
)


def _offers_action(sentence: str) -> bool:
    return bool(_ACTION_RE.search(sentence) and (_OFFER_RE.search(sentence) or re.search(r"watch ?list|check-?in", sentence, re.IGNORECASE)))


def _clean_body(body: str) -> str:
    """Drop sentences naming a specific version (stale model memory) and sentences offering actions."""
    kept_lines = []
    for line in body.split("\n"):
        kept = [
            s for s in re.split(r"(?<=[.!?]) +", line)
            if s and not _VERSION_NUMBER_RE.search(s) and not _offers_action(s)
        ]
        if kept:
            kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines).strip()


def offline_current_facts_text(text: str, reason: Optional[str] = None) -> str:
    """Offline answer to a 'latest ...' question: drop sentences naming a specific version number
    (it is from the model's memory and likely stale) and sentences offering actions nothing ran, and say
    plainly that the web could not be checked. `reason='budget'` means the daily Tavily limit was hit."""
    body = (text or "").strip()
    if body.startswith(CURRENT_FACTS_OFFLINE_PREFIX):
        body = body[len(CURRENT_FACTS_OFFLINE_PREFIX):].strip()
    if body.startswith(TAVILY_LIMIT_MESSAGE):
        body = body[len(TAVILY_LIMIT_MESSAGE):].strip()
    had_version = bool(_VERSION_NUMBER_RE.search(body))
    rest = _clean_body(body)
    if reason == "budget":
        head = f"{TAVILY_LIMIT_MESSAGE} {OFFLINE_VERSION_NOTE if had_version else OFFLINE_WHERE_TO_LOOK}"
    elif had_version:
        head = f"{CURRENT_FACTS_OFFLINE_PREFIX} {OFFLINE_VERSION_NOTE}"
    elif not rest:
        head = f"{CURRENT_FACTS_OFFLINE_PREFIX} {OFFLINE_WHERE_TO_LOOK}"
    else:
        return f"{CURRENT_FACTS_OFFLINE_PREFIX} {rest}".strip()
    return head + (f"\n\n{rest}" if rest else "")
