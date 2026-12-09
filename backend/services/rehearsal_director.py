"""
Compass — Week Rehearsal Director (Deterministic Rule Parser + Optional Bounded LLM Fallback).

Parses plain-language user constraints into ``RehearsalConstraints``, producing
human-readable chips, unparsed fragments, and at most one clarifying question when a
referenced task title is ambiguous.

Optional LLM parsing uses the router client/model settings and usage/budget accounting
ONLY for fragments the deterministic parser could not handle, validates output strictly
with Pydantic, restricts task IDs to the caller's own tasks, treats task titles as
untrusted data, and guarantees rules can only be tightened, never loosened.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from backend.services.rehearsal_director_llm import (
    LLMConstraintsPatch,
    LLM_PARSE_TIMEOUT_SECONDS,
    parse_rules_with_director,
)
from backend.services.rehearsal_hours import merge_study_hours, parse_study_hours
from backend.services.rehearsal_search import (
    RehearsalConstraints,
    normalize_constraints,
    parse_hhmm,
)

MAX_RULES_TEXT_CHARS = 1000
_STOPWORDS = frozenset({"the", "my", "a", "an", "task", "tasks", "deadline", "deadlines"})
_ANYTHING_TARGETS = frozenset({
    "anything",
    "any task",
    "any tasks",
    "any deadline",
    "any deadlines",
    "a thing",
    "everything",
    "all tasks",
    "all deadlines",
    "tasks",
    "deadlines",
})

_CLAUSE_CUE_RE = re.compile(
    r"^(?:nothing\s+after|no\s+work\s+after|no\s+tasks?\s+after|not\s+working\s+after|"
    r"can'?t\s+work\s+after|stop\b|finish\b|done\b|work\s+until\b|until\b|before\b|"
    r"cap\s+at\b|latest\b|curfew\b|no\s+weekends?\b|skip\s+weekends?\b|weekends?\s+off\b|"
    r"don'?t\b|do\s+not\b|never\b|keep\b|protect\b|pin\b|lock\b|leave\b|no\s+postpon)",
    re.IGNORECASE,
)

_TIME_RULE_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:nothing|no\s+work|no\s+tasks?|not\s+working|no\s+studying|no\s+coding|"
    r"don'?t\s+work|do\s+not\s+work|can'?t\s+work|never\s+work)\s+after|"
    r"(?:stop|finish|done|wrap\s+up|end)(?:\s+working)?\s+(?:by|at|before)|"
    r"(?:work\s+)?(?:only\s+)?(?:until|till|before)|"
    r"cap\s+(?:work\s+)?at|latest(?:\s+(?:end|finish)(?:\s+time)?)?(?:\s+is|\s+at)?|curfew(?:\s+at)?)"
    r"\s+(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?(?:\s+(?:please|thanks))?$",
    re.IGNORECASE,
)

_NO_WEEKENDS_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"no\s+weekends?(?:\s+(?:work|please))?|"
    r"not?\s+on\s+weekends?|"
    r"no\s+(?:sat|saturday)(?:\s*(?:or|and|/)\s*(?:sun|sunday))?|"
    r"weekends?\s+(?:off|free)|"
    r"(?:keep|leave)\s+weekends?\s+(?:free|off)|"
    r"(?:skip|avoid)\s+weekends?|"
    r"(?:don'?t|do\s+not|never)\s+(?:work|schedule|plan)(?:\s+anything)?\s+on\s+(?:the\s+)?weekends?"
    r")$",
    re.IGNORECASE,
)

_NO_POSTPONE_RE = re.compile(
    r"^(?:please\s+)?(?:"
    r"(?:don'?t|do\s+not|never)\s+(?:postpone|move|push|shift|delay|reschedule)\s+"
    r"(?:anything|any\s+(?:task|tasks|deadline|deadlines)|a\s+thing|everything)|"
    r"no\s+postpon(?:ing|es|ement)?|"
    r"never\s+postpone|"
    r"keep\s+all\s+(?:deadlines|tasks)(?:\s+as\s+is)?"
    r")$",
    re.IGNORECASE,
)

_PROTECT_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:don'?t|do\s+not|never)\s+"
    r"(?:move|touch|postpone|push|shift|reschedule|delay|change)\s+(.+)$",
    re.IGNORECASE,
)
_KEEP_VERB_RE = re.compile(
    r"^(?:please\s+)?(?:keep|protect|pin|lock)\s+(.+?)(?:\s+(?:fixed|in\s+place|as\s+is|alone))?$",
    re.IGNORECASE,
)
_LEAVE_ALONE_RE = re.compile(r"^(?:please\s+)?leave\s+(.+?)\s+alone$", re.IGNORECASE)


@dataclass(frozen=True)
class RuleParseResult:
    """Result of parsing plain-language rehearsal rules into ``RehearsalConstraints``."""

    constraints: RehearsalConstraints
    chips: List[Dict[str, Any]] = field(default_factory=list)
    unparsed_fragments: List[str] = field(default_factory=list)
    question: Optional[str] = None
    question_candidates: List[Dict[str, Any]] = field(default_factory=list)
    question_fragment: Optional[str] = None
    llm_used: bool = False
    # A stated study-hours change ("I study 8pm to 11pm and weekends") offered for confirmation, never applied here.
    hours_proposal: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "constraints": self.constraints.to_dict(),
            "chips": [dict(c) for c in self.chips],
            "unparsed_fragments": list(self.unparsed_fragments),
            "question": self.question,
            "question_candidates": [dict(c) for c in self.question_candidates],
            "question_fragment": self.question_fragment,
            "llm_used": self.llm_used,
            "hours_proposal": dict(self.hours_proposal) if self.hours_proposal else None,
        }


def _norm_text(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", str(raw or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _split_fragments(text: str) -> List[str]:
    clean = str(text or "")[:MAX_RULES_TEXT_CHARS].strip()
    if not clean:
        return []
    raw_parts = re.split(r"(?:[,;\n]+|(?<!\d)\.(?!\d)\s*)", clean)
    fragments: List[str] = []
    for part in raw_parts:
        chunk = part.strip(" .,\t\r\n")
        if not chunk:
            continue
        # Split on " and " / " also " / " plus " when the right side begins a new rule clause.
        tokens = re.split(r"\s+\b(?:and|also|plus)\b\s+", chunk, flags=re.IGNORECASE)
        merged: List[str] = []
        for idx, tok in enumerate(tokens):
            tok_clean = tok.strip()
            if not tok_clean:
                continue
            if idx == 0 or _CLAUSE_CUE_RE.match(tok_clean):
                merged.append(tok_clean)
            elif merged:
                merged[-1] = f"{merged[-1]} and {tok_clean}"
        fragments.extend(merged)
    return fragments


def _parse_clock_match(hour_s: str, min_s: Optional[str], ampm_s: Optional[str]) -> Optional[str]:
    try:
        hour = int(hour_s)
        minute = int(min_s) if min_s is not None else 0
    except ValueError:
        return None
    if minute < 0 or minute > 59:
        return None
    ampm = (ampm_s or "").replace(".", "").lower().strip()
    if ampm:
        if hour < 1 or hour > 12:
            return None
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    else:
        if hour < 0 or hour > 23:
            return None
        # Bare hour like "nothing after 10" or "stop by 9" means evening PM.
        if min_s is None and 1 <= hour <= 11:
            hour += 12
    try:
        parsed = parse_hhmm(f"{hour:02d}:{minute:02d}")
    except ValueError:
        return None
    return f"{parsed.hour:02d}:{parsed.minute:02d}"


# "I have practice in the evenings from 8", "keep me off the clock past eight at night": an evening commitment
# described in passing. Needs an evening word (or pm), an unavailability cue and no availability wording.
_NUMBER_WORDS = {w: i for i, w in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven"), start=1)}
_EVENING_FROM_RE = re.compile(
    r"\b(?:from|after|past)\s+(\d{1,2}|" + "|".join(_NUMBER_WORDS) + r")(?::(\d{2}))?(?:(?=[ap]\.?m\b)|\b)\s*([ap]\.?m\b\.?)?",
    re.IGNORECASE,
)
_UNAVAILABLE_RE = re.compile(
    r"\b(?:i\s+have|i'?ve\s+got|busy|off|practice|training|class|can'?t|cannot|not\s+(?:free|available|working)|"
    r"no\s+(?:work|study|studying|coding)|nothing)\b",
    re.IGNORECASE,
)
_AVAILABLE_RE = re.compile(r"\b(?:i\s+can\s+(?:work|study|code)|i'?m\s+free|(?<!not )(?:free|available)\s+(?:from|after))", re.IGNORECASE)


def _evening_commitment_end(fragment: str) -> Optional[str]:
    match = _EVENING_FROM_RE.search(fragment)
    if not match or not _UNAVAILABLE_RE.search(fragment) or _AVAILABLE_RE.search(fragment):
        return None
    ampm = (match.group(3) or "").replace(".", "").lower()
    if ampm == "am" or not (ampm == "pm" or re.search(r"\b(?:evenings?|nights?|tonight)\b", fragment, re.IGNORECASE)):
        return None
    hour = match.group(1).lower()
    hhmm = _parse_clock_match(str(_NUMBER_WORDS.get(hour, hour)), match.group(2), "pm")
    return hhmm if hhmm is not None and hhmm >= "17:00" else None


def _extract_protect_target(fragment: str) -> Optional[str]:
    for pat in (_PROTECT_VERB_RE, _KEEP_VERB_RE, _LEAVE_ALONE_RE):
        m = pat.match(fragment.strip())
        if m:
            raw = m.group(1).strip(" \"'“”‘’.")
            return raw
    return None


def _clean_task_query(raw_target: str) -> str:
    q = re.sub(r"^(?:the|my|a|an)\s+", "", raw_target.strip(), flags=re.IGNORECASE)
    q = re.sub(r"\s+(?:task|deadline|alone)$", "", q, flags=re.IGNORECASE)
    return q.strip(" \"'“”‘’.")


def _extract_caller_tasks(tasks: Sequence[Mapping[str, Any]]) -> List[Tuple[int, str]]:
    items: List[Tuple[int, str]] = []
    seen: set[int] = set()
    for t in tasks or ():
        if not isinstance(t, Mapping):
            continue
        raw_id = t.get("id") if t.get("id") is not None else t.get("task_id")
        if isinstance(raw_id, bool) or raw_id is None:
            continue
        try:
            tid = int(raw_id)
        except (TypeError, ValueError):
            continue
        if tid in seen:
            continue
        title = " ".join(str(t.get("title") or "").split())
        if not title:
            continue
        seen.add(tid)
        items.append((tid, title))
    return items


def _match_task_title(query: str, caller_tasks: Sequence[Tuple[int, str]]) -> List[Tuple[int, str]]:
    norm_q = _norm_text(query)
    if not norm_q:
        return []
    indexed = [(tid, title, _norm_text(title)) for tid, title in caller_tasks]

    exact = [(tid, title) for tid, title, nt in indexed if nt == norm_q]
    if exact:
        return exact

    wb_re = re.compile(rf"\b{re.escape(norm_q)}\b")
    word_matches = [(tid, title) for tid, title, nt in indexed if wb_re.search(nt)]
    if word_matches:
        return word_matches

    sub_matches = [(tid, title) for tid, title, nt in indexed if norm_q in nt]
    if sub_matches:
        return sub_matches

    q_tokens = [tok for tok in norm_q.split() if tok not in _STOPWORDS]
    if q_tokens:
        q_set = set(q_tokens)
        tok_matches = [(tid, title) for tid, title, nt in indexed if q_set <= set(nt.split())]
        if tok_matches:
            return tok_matches
    return []


def _make_chip(kind: str, label: str, value: Any, *, fragment: Optional[str] = None, task_id: Optional[int] = None, source: str = "deterministic") -> Dict[str, Any]:
    chip: Dict[str, Any] = {
        "id": f"{kind}:{task_id if task_id is not None else value}",
        "kind": kind,
        "label": label,
        "value": value,
        "source": source,
    }
    if task_id is not None:
        chip["task_id"] = task_id
    if fragment:
        chip["fragment"] = fragment
    return chip


def parse_rules(
    text: Optional[str],
    tasks: Sequence[Mapping[str, Any]],
    *,
    base_constraints: Optional[RehearsalConstraints] = None,
) -> RuleParseResult:
    """Deterministically parse plain-language rules into ``RehearsalConstraints``."""
    base = normalize_constraints(base_constraints)
    caller_tasks = _extract_caller_tasks(tasks)
    fragments = _split_fragments(text or "")

    latest_end = base.latest_end_time
    allow_weekends = base.allow_weekends
    allow_postpone = base.allow_postpone
    protected_ids: List[int] = list(base.protected_task_ids)
    protected_set = set(protected_ids)

    chips: List[Dict[str, Any]] = []
    chip_ids: set[str] = set()
    unparsed: List[str] = []
    question: Optional[str] = None
    question_candidates: List[Dict[str, Any]] = []
    question_fragment: Optional[str] = None
    hours_proposal: Optional[Dict[str, Any]] = None

    def _add_chip(chip: Dict[str, Any]) -> None:
        cid = chip["id"]
        if cid not in chip_ids:
            chip_ids.add(cid)
            chips.append(chip)

    for frag in fragments:
        stated_hours = parse_study_hours(frag)
        if stated_hours is not None:
            hours_proposal = merge_study_hours(hours_proposal, stated_hours)
            continue

        m_time = _TIME_RULE_RE.match(frag)
        if m_time:
            hhmm = _parse_clock_match(m_time.group(1), m_time.group(2), m_time.group(3))
            if hhmm is not None:
                latest_end = min(latest_end, hhmm)
                _add_chip(_make_chip("latest_end_time", f"Nothing after {hhmm}", hhmm, fragment=frag))
                continue

        evening_end = _evening_commitment_end(frag)
        if evening_end is not None:
            latest_end = min(latest_end, evening_end)
            _add_chip(_make_chip("latest_end_time", f"Nothing after {evening_end}", evening_end, fragment=frag))
            continue

        if _NO_WEEKENDS_RE.match(frag):
            allow_weekends = False
            _add_chip(_make_chip("allow_weekends", "No weekends", False, fragment=frag))
            continue

        if _NO_POSTPONE_RE.match(frag):
            allow_postpone = False
            _add_chip(_make_chip("allow_postpone", "Don't postpone anything", False, fragment=frag))
            continue

        raw_target = _extract_protect_target(frag)
        if raw_target is not None:
            norm_raw = _norm_text(raw_target)
            if norm_raw in _ANYTHING_TARGETS:
                allow_postpone = False
                _add_chip(_make_chip("allow_postpone", "Don't postpone anything", False, fragment=frag))
                continue
            cleaned_query = _clean_task_query(raw_target)
            matches = _match_task_title(cleaned_query, caller_tasks)
            if len(matches) == 1:
                tid, title = matches[0]
                if tid not in protected_set:
                    protected_set.add(tid)
                    protected_ids.append(tid)
                _add_chip(_make_chip("protected_task", f'Don\'t move "{title}"', tid, fragment=frag, task_id=tid))
                continue
            if len(matches) > 1:
                # Ambiguous task name: ask one clarifying question instead of guessing.
                if question is None:
                    shown = matches[:5]
                    titles_preview = ", ".join(f'"{t}"' for _, t in shown[:-1]) + f' or "{shown[-1][1]}"'
                    question = f'Which task did you mean by "{cleaned_query}" ({titles_preview})?'
                    question_candidates = [{"task_id": tid, "title": title} for tid, title in shown]
                    question_fragment = frag
                continue

        unparsed.append(frag)

    # Keep only the tightest latest_end_time chip if multiple time rules were parsed.
    time_chips = [c for c in chips if c["kind"] == "latest_end_time"]
    if len(time_chips) > 1:
        chips = [c for c in chips if c["kind"] != "latest_end_time"] + [min(time_chips, key=lambda c: str(c["value"]))]

    return RuleParseResult(
        constraints=RehearsalConstraints(
            latest_end_time=latest_end,
            protected_task_ids=tuple(protected_ids),
            allow_weekends=allow_weekends,
            allow_postpone=allow_postpone,
        ),
        chips=chips,
        unparsed_fragments=unparsed,
        question=question,
        question_candidates=question_candidates,
        question_fragment=question_fragment,
        llm_used=False,
        hours_proposal=hours_proposal,
    )


__all__ = [
    "LLMConstraintsPatch",
    "LLM_PARSE_TIMEOUT_SECONDS",
    "MAX_RULES_TEXT_CHARS",
    "RuleParseResult",
    "parse_rules",
    "parse_rules_with_director",
]
