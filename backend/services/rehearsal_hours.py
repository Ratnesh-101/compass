"""
Compass — Recognise "I study 8pm to 11pm and weekends" as a proposed study-hours change.

Rules in the rehearsal only ever restrict the week. A sentence that states WHEN the student
works is different: it is turned into a proposal for the saved scheduling preferences that the
student must confirm (it is never applied silently). The scheduler plans one window per day
that must end before midnight, so a range past midnight is capped at 23:59 and said so.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_AMPM = r"([ap]\.?m\.?)"
_CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*" + _AMPM + r"?"

_WHO = (
    r"(?:i\s+(?:usually\s+|mostly\s+|normally\s+|only\s+|can\s+|tend\s+to\s+)?(?:study|work|code|revise|do\s+homework)|"
    r"i\s*(?:am|'m)\s+(?:free|available)|my\s+(?:study|work)\s+hours\s+are|study\s+hours(?:\s+are)?|"
    r"(?:i\s+can\s+)?work\s+hours(?:\s+are)?)"
)
_HOURS_RE = re.compile(
    r"^(?:please\s+)?" + _WHO + r"\s+(?:from\s+|between\s+)?" + _CLOCK + r"\s*(?:to|-|–|until|till|and)\s*" + _CLOCK + r"(?P<rest>.*)$",
    re.IGNORECASE,
)
_ALL_DAYS_RE = re.compile(
    r"^(?:,?\s*(?:and|plus|also|including|incl\.?)\s+(?:on\s+)?(?:the\s+)?weekends?(?:\s+too|\s+as\s+well)?|"
    r",?\s*(?:on\s+)?(?:the\s+)?weekends?\s+(?:too|as\s+well)|"
    r"\s*(?:every\s*day|daily|all\s+week|7\s+days(?:\s+a\s+week)?)|"
    r"\s*(?:on\s+)?weekdays\s+(?:and|plus)\s+weekends?)$",
    re.IGNORECASE,
)
_WEEKENDS_ONLY_RE = re.compile(r"^\s*(?:only\s+)?(?:on\s+)?(?:the\s+)?weekends?(?:\s+only)?$", re.IGNORECASE)
_WEEKDAYS_RE = re.compile(r"^\s*(?:on\s+)?(?:weekdays|mon(?:day)?\s*(?:to|-|–)\s*fri(?:day)?)$", re.IGNORECASE)
_WEEKENDS_TOO_RE = re.compile(
    r"^(?:and\s+|also\s+|plus\s+)?(?:i\s+(?:also\s+)?(?:study|work)\s+)?(?:on\s+)?(?:the\s+)?weekends?(?:\s+too|\s+as\s+well)?$"
    r"|^(?:i\s+)?(?:also\s+)?(?:study|work)\s+(?:on\s+)?(?:the\s+)?weekends?(?:\s+too|\s+as\s+well)?$",
    re.IGNORECASE,
)

PAST_MIDNIGHT_NOTE = "Compass can't plan past midnight yet, so this stops at 23:59."
WEEKDAYS = [1, 2, 3, 4, 5]
ALL_DAYS = [1, 2, 3, 4, 5, 6, 7]


def _to_minutes(hour_s: str, min_s: Optional[str], ampm_s: Optional[str]) -> Optional[int]:
    hour, minute = int(hour_s), int(min_s) if min_s else 0
    if minute > 59:
        return None
    ampm = (ampm_s or "").replace(".", "").lower()
    if ampm:
        if not 1 <= hour <= 12:
            return None
        hour = (hour % 12) + (12 if ampm == "pm" else 0)
    elif hour > 24:
        return None
    return (hour % 24) * 60 + minute


def _hhmm(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def _days_from_rest(rest: str) -> Tuple[bool, Optional[List[int]]]:
    """(understood, work_days or None to keep the current days)."""
    clean = rest.strip(" .!,")
    if not clean:
        return True, None
    if _ALL_DAYS_RE.match(" " + clean) or _ALL_DAYS_RE.match(clean):
        return True, list(ALL_DAYS)
    if _WEEKENDS_ONLY_RE.match(clean):
        return True, [6, 7]
    if _WEEKDAYS_RE.match(clean):
        return True, list(WEEKDAYS)
    return False, None


def parse_study_hours(fragment: str) -> Optional[Dict[str, Any]]:
    """A study-hours proposal for one rule fragment, or None when it is not a statement of hours."""
    text = str(fragment or "").strip()
    if _WEEKENDS_TOO_RE.match(text):
        return {"work_start_time": None, "work_end_time": None, "add_days": [6, 7], "work_days": None,
                "label": "Add Saturday and Sunday to your study days", "note": None, "fragment": text}
    m = _HOURS_RE.match(re.sub(r"\bmidnight\b", "12am", text, flags=re.IGNORECASE))
    if not m:
        return None
    h1, m1, a1, h2, m2, a2 = m.group(1, 2, 3, 4, 5, 6)
    # One am/pm applies to both ends ("8 to 11pm"); with none, read the range as written ("9 to 5" = 09:00-17:00).
    a1, a2 = a1 or a2, a2 or a1
    start, end = _to_minutes(h1, m1, a1), _to_minutes(h2, m2, a2)
    if start is None or end is None:
        return None
    if start == end:
        return None
    if not a1 and not a2 and end <= start and end + 720 > start:
        end += 720
    understood, days = _days_from_rest(m.group("rest"))
    if not understood:
        return None
    note = None
    if end in (0, 24 * 60):  # ending at midnight: the last plannable minute is 23:59
        end = 23 * 60 + 59
    elif end <= start:
        note, end = PAST_MIDNIGHT_NOTE, 23 * 60 + 59
        if start >= end:
            return None
    start_s, end_s = _hhmm(start), _hhmm(end)
    days_label = {None: "on your current study days", 7: "every day"}.get(None if days is None else len(days))
    if days_label is None:
        days_label = "on weekends" if days == [6, 7] else "Monday to Friday"
    return {
        "work_start_time": start_s, "work_end_time": end_s, "work_days": days, "add_days": None,
        "label": f"Study {start_s}–{end_s}, {days_label}", "note": note, "fragment": text,
    }


def merge_study_hours(current: Optional[Dict[str, Any]], new: Dict[str, Any]) -> Dict[str, Any]:
    """Combine two proposals from one rules text ("I study 8pm to 11pm" + "weekends too")."""
    if current is None:
        return dict(new)
    merged = dict(current)
    if new.get("work_start_time"):
        for key in ("work_start_time", "work_end_time", "work_days", "note"):
            merged[key] = new.get(key)
    add = sorted(set(merged.get("add_days") or []) | set(new.get("add_days") or []))
    merged["add_days"] = add or None
    if merged.get("work_days") and add:
        merged["work_days"], merged["add_days"] = sorted(set(merged["work_days"]) | set(add)), None
    if merged.get("work_start_time"):
        times = f"Study {merged['work_start_time']}–{merged['work_end_time']}"
        if merged.get("work_days"):
            days = merged["work_days"]
            merged["label"] = f"{times}, " + ("every day" if len(days) == 7 else "on weekends" if days == [6, 7] else
                                            "Monday to Friday" if days == WEEKDAYS else "on the chosen days")
        else:
            merged["label"] = times + (", plus Saturday and Sunday" if add else ", on your current study days")
    merged["fragment"] = "; ".join(f for f in (current.get("fragment"), new.get("fragment")) if f)
    return merged


__all__ = ["PAST_MIDNIGHT_NOTE", "merge_study_hours", "parse_study_hours"]
