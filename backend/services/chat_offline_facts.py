"""Offline answer to a current-facts question: no stale version numbers."""
from __future__ import annotations

import re

from backend.services.chat_stream_extras import CURRENT_FACTS_OFFLINE_PREFIX

OFFLINE_VERSION_NOTE = (
    "I can't confirm the current version number without checking online. "
    "The official release page or download site lists the latest one."
)
_VERSION_NUMBER_RE = re.compile(r"\bv?\d{1,4}\.\d{1,4}(?:\.\d{1,4}){0,2}\b|\b(?:version|v)\s?\d{1,4}\b", re.IGNORECASE)


def offline_current_facts_text(text: str) -> str:
    """Offline answer to a 'latest ...' question: drop sentences naming a specific version number
    (it is from the model's memory and likely stale), and say so instead of stating one."""
    body = (text or "").strip()
    if body.startswith(CURRENT_FACTS_OFFLINE_PREFIX):
        body = body[len(CURRENT_FACTS_OFFLINE_PREFIX):].strip()
    if not _VERSION_NUMBER_RE.search(body):
        return f"{CURRENT_FACTS_OFFLINE_PREFIX} {body}".strip()
    kept_lines = []
    for line in body.split("\n"):
        if not _VERSION_NUMBER_RE.search(line):
            kept_lines.append(line)
            continue
        kept = [s for s in re.split(r"(?<=[.!?]) +", line) if s and not _VERSION_NUMBER_RE.search(s)]
        if kept:
            kept_lines.append(" ".join(kept))
    rest = "\n".join(kept_lines).strip()
    return f"{CURRENT_FACTS_OFFLINE_PREFIX} {OFFLINE_VERSION_NOTE}" + (f"\n\n{rest}" if rest else "")
