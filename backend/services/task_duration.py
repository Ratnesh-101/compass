"""Deterministic task duration extraction ("45m", "1h", "1.5h", "90 min", "for 2 hours").

The model sometimes keeps the duration inside the title ("yoga 45m") and sometimes moves it into a field,
so the same message gave different results. The duration is read from the title text here, whatever the
model returned, and removed from the title. Token based: no regex with adjacent or overlapping quantifiers.
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

_HOUR_UNITS = frozenset({"h", "hr", "hrs", "hour", "hours"})
_MINUTE_UNITS = frozenset({"m", "min", "mins", "minute", "minutes"})
_JOINED = re.compile(r"^(\d{1,3}(?:\.\d{1,2})?)([a-z]{1,7})$")
_NUMBER = re.compile(r"^\d{1,3}(?:\.\d{1,2})?$")
MAX_DURATION_MINUTES = 24 * 60


def _minutes(number: str, unit: str) -> Optional[int]:
    unit = unit.lower()
    if unit in _HOUR_UNITS:
        value = round(float(number) * 60)
    elif unit in _MINUTE_UNITS:
        value = round(float(number))
    else:
        return None
    return value if 0 < value <= MAX_DURATION_MINUTES else None


def split_duration(title: str) -> Tuple[str, Optional[int]]:
    """(title without its duration, minutes). The first duration found wins; (title, None) when there is none."""
    tokens = (title or "").split()
    for i, raw in enumerate(tokens):
        tok = raw.strip(",;:()").lower()
        minutes, span = None, 1
        if m := _JOINED.match(tok):
            minutes = _minutes(m.group(1), m.group(2))
        elif _NUMBER.match(tok) and i + 1 < len(tokens):
            minutes, span = _minutes(tok, tokens[i + 1].strip(",;:().").lower()), 2
        if minutes is None:
            continue
        start = i - 1 if i > 0 and tokens[i - 1].lower() == "for" else i
        rest = tokens[:start] + tokens[i + span:]
        return " ".join(rest).strip(" -\u2013\u2014@,:;"), minutes
    return (title or "").strip(), None
