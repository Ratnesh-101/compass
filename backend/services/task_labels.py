"""Deterministic priority and domain labels for tasks added through chat.

The model used to guess both, so the same input got different labels on different runs and
"Finish report ... due tomorrow 5pm" came back "urgent" although urgency was never stated.

Priority: urgent/high only when the text has urgency words, low only for "low priority" or
"whenever", otherwise medium. Domain: keyword rules (hackathon, coursework, code); the model's
value is used only when no rule matches and never overrides a rule or an explicit label.
Token matching only, so no backtracking-prone regexes.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

VALID_PRIORITIES = ("low", "medium", "high", "urgent")
VALID_DOMAINS = ("hackathon", "coursework", "code", "general")

_TOKEN = re.compile(r"[a-z0-9]+")
_NEGATORS = frozenset({"not", "non", "isnt", "never"})

_URGENT_WORDS = frozenset({"urgent", "urgently", "asap", "immediately", "critical", "jaldi"})
_HIGH_WORDS = frozenset({"important", "zaroori", "zaruri", "zarori"})
_HIGH_PHRASES = (("high", "priority"), ("top", "priority"))
_LOW_WORDS = frozenset({"whenever"})
_LOW_PHRASES = (("low", "priority"),)


def _forms(*bases: str) -> frozenset:
    return frozenset(list(bases) + [b + "s" for b in bases])


_COURSEWORK = _forms(
    "assignment", "lab", "exam", "study", "course", "dbms", "report", "homework", "quiz", "midterm",
    "lecture", "syllabus", "class", "coursework",
) | frozenset({"studying", "studied"})
_HACKATHON = _forms("hackathon")
_CODE = _forms("code", "bug", "pr", "deploy", "repo", "repository") | frozenset({"coding", "deployment", "deploying", "debug"})

_EXPLICIT_PRIORITY = re.compile(r"\bpriority\s{0,3}[:=]\s{0,3}(low|medium|high|urgent)\b", re.IGNORECASE)
_EXPLICIT_DOMAIN = re.compile(r"\b(?:domain|category)\s{0,3}[:=]\s{0,3}(hackathon|coursework|code|general)\b", re.IGNORECASE)
_PAREN = re.compile(r"\(([^()]{1,80})\)")


def _tokens(text: Optional[str]) -> list:
    return _TOKEN.findall((text or "").lower().replace("'", ""))


def _has_phrase(tokens: list, phrases: Iterable[tuple]) -> bool:
    for phrase in phrases:
        n = len(phrase)
        for i in range(len(tokens) - n + 1):
            if tuple(tokens[i:i + n]) == phrase:
                return True
    return False


def _word_hit(tokens: list, words: frozenset) -> bool:
    for i, tok in enumerate(tokens):
        if tok in words and not (i > 0 and tokens[i - 1] in _NEGATORS):
            return True
    return False


def priority_from_text(text: Optional[str]) -> Optional[str]:
    """'urgent', 'high' or 'low' when the text says so; None when it states no priority."""
    tokens = _tokens(text)
    if _word_hit(tokens, _URGENT_WORDS):
        return "urgent"
    if _word_hit(tokens, _HIGH_WORDS) or _has_phrase(tokens, _HIGH_PHRASES):
        return "high"
    if _word_hit(tokens, _LOW_WORDS) or _has_phrase(tokens, _LOW_PHRASES):
        return "low"
    return None


def explicit_priority(text: Optional[str]) -> Optional[str]:
    """A priority written as a field ("priority: high") or a parenthesised word ("(low)")."""
    raw = (text or "")[:4000]
    m = _EXPLICIT_PRIORITY.search(raw)
    if m:
        return m.group(1).lower()
    for p in _PAREN.finditer(raw):
        for part in re.split(r"[,;]", p.group(1)):
            words = part.lower().split()
            if len(words) == 1 and words[0] in VALID_PRIORITIES:
                return words[0]
    return None


def explicit_domain(text: Optional[str]) -> Optional[str]:
    """A domain written as a field ("domain: code") or a parenthesised word ("(coursework)")."""
    raw = (text or "")[:4000]
    m = _EXPLICIT_DOMAIN.search(raw)
    if m:
        return m.group(1).lower()
    for p in _PAREN.finditer(raw):
        for part in re.split(r"[,;]", p.group(1)):
            word = part.strip().lower()
            if word in VALID_DOMAINS:
                return word
    return None


def domain_from_text(text: Optional[str]) -> Optional[str]:
    """Domain chosen by keyword rules, or None when no rule matches."""
    tokens = set(_tokens(text))
    if tokens & _HACKATHON:
        return "hackathon"
    if tokens & _COURSEWORK:
        return "coursework"
    if tokens & _CODE:
        return "code"
    return None


def resolve_priority(text: Optional[str], explicit: Optional[str] = None) -> str:
    """Final priority: an explicit label, else the urgency words in `text`, else medium. Never the model's guess."""
    if explicit in VALID_PRIORITIES:
        return explicit
    return explicit_priority(text) or priority_from_text(text) or "medium"


def relabel_single(item: dict, message: str, batch: bool = False) -> dict:
    """Copy of a model-built task dict with deterministic priority and domain.

    One task: the whole message is the scope. Several tasks (`batch`): each item is labelled from its own
    title only, so "lab report" in one item never makes "yoga" in another item coursework."""
    out = dict(item)
    scope = str(item.get("title") or "") if batch else f"{message} {item.get('title') or ''}"
    out["priority"] = resolve_priority(scope)
    out["domain"] = resolve_domain(scope, item.get("domain") if not batch else None)
    return out


def resolve_domain(text: Optional[str], model_domain: Optional[str] = None, explicit: Optional[str] = None) -> str:
    """Final domain: explicit label, else keyword rules, else the model's value, else general."""
    if explicit in VALID_DOMAINS:
        return explicit
    found = explicit_domain(text) or domain_from_text(text)
    if found:
        return found
    return model_domain if model_domain in VALID_DOMAINS else "general"
