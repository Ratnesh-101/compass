"""Deterministic detection of a message that starts with an add-task command.

Such a message must reach add_task no matter what the routing model says; the model once sent
"add task: urgent submit DBMS assignment due friday 11pm" to query_tasks. Prefix match on tokens only.
"""

from __future__ import annotations

import re

_PREFIXES = (
    ("add", "task"), ("add", "tasks"), ("add", "a", "task"),
    ("create", "task"), ("create", "tasks"), ("create", "a", "task"),
    ("new", "task"), ("new", "tasks"),
    ("task", "add", "karo"), ("tasks", "add", "karo"), ("ek", "task", "add", "karo"),
)
_WORD = re.compile(r"[a-z]+")


def starts_with_add_task(message: str) -> bool:
    """True when the first words are an add/create/new task command (English or Hinglish)."""
    head = _WORD.findall((message or "")[:60].lower())
    return any(tuple(head[:len(p)]) == p for p in _PREFIXES)


def as_english_add_task(message: str) -> str:
    """'task add karo: X' -> 'add task: X', so the English extractor finds the title. Others unchanged."""
    text = (message or "").strip()
    low = text.lower()
    for lead in ("ek task add karo", "tasks add karo", "task add karo"):
        if low.startswith(lead):
            return "add task" + text[len(lead):]
    return text
