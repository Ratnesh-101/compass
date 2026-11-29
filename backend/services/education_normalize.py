"""
Compass — Degree level / branch normalisation.

A resume line such as "B.Tech in Computer Science and Engineering" is stored as two facts:
the degree level ("B.Tech") and the branch ("Computer Science and Engineering"). The same branch
written as "CSE" or "Computer Science & Engineering" always normalises to the same string, so the
saved profile is consistent and the combined text can be shown once.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

# Branch aliases (compared after lower-casing and collapsing punctuation) -> canonical branch name.
_BRANCH_ALIASES = {
    "cse": "Computer Science and Engineering",
    "cs": "Computer Science",
    "computer science": "Computer Science",
    "computer science engineering": "Computer Science and Engineering",
    "computer science and engineering": "Computer Science and Engineering",
    "ece": "Electronics and Communication Engineering",
    "electronics and communication engineering": "Electronics and Communication Engineering",
    "eee": "Electrical and Electronics Engineering",
    "electrical and electronics engineering": "Electrical and Electronics Engineering",
    "it": "Information Technology",
    "information technology": "Information Technology",
    "aiml": "Artificial Intelligence and Machine Learning",
    "ai ml": "Artificial Intelligence and Machine Learning",
    "mechanical engineering": "Mechanical Engineering",
    "civil engineering": "Civil Engineering",
}

# (degree level regex, canonical level). Order matters: longer / more specific forms first.
_LEVELS = (
    (re.compile(r"^(?:b\.?\s?tech|bachelors?\s+of\s+technology|bachelor\s+of\s+technology)\b", re.IGNORECASE), "B.Tech"),
    (re.compile(r"^(?:b\.?\s?e\.?|bachelors?\s+of\s+engineering|bachelor\s+of\s+engineering)(?=$|[\s,.(-])", re.IGNORECASE), "B.E."),
    (re.compile(r"^(?:m\.?\s?tech|masters?\s+of\s+technology|master\s+of\s+technology)\b", re.IGNORECASE), "M.Tech"),
    (re.compile(r"^(?:b\.?\s?sc\.?|bachelors?\s+of\s+science|bachelor\s+of\s+science)(?=$|[\s,.(-])", re.IGNORECASE), "B.Sc"),
    (re.compile(r"^(?:m\.?\s?sc\.?|masters?\s+of\s+science|master\s+of\s+science)(?=$|[\s,.(-])", re.IGNORECASE), "M.Sc"),
    (re.compile(r"^(?:b\.?\s?c\.?\s?a\.?|bachelors?\s+of\s+computer\s+applications?)(?=$|[\s,.(-])", re.IGNORECASE), "BCA"),
    (re.compile(r"^(?:m\.?\s?c\.?\s?a\.?|masters?\s+of\s+computer\s+applications?)(?=$|[\s,.(-])", re.IGNORECASE), "MCA"),
    (re.compile(r"^(?:mba|master\s+of\s+business\s+administration)(?=$|[\s,.(-])", re.IGNORECASE), "MBA"),
    (re.compile(r"^(?:ph\.?\s?d\.?|doctorate)(?=$|[\s,.(-])", re.IGNORECASE), "Ph.D"),
)
_SEPARATOR = re.compile(r"^[\s,.:;-]+")
_IN_PREFIX = re.compile(r"^(?:in|of|-)\s+", re.IGNORECASE)


def _branch_key(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower().replace("&", " and ")).split())


def normalize_specialization(text: Optional[str]) -> Optional[str]:
    """Canonical branch name ("CSE" and "Computer Science & Engineering" agree); unknown text is kept tidy."""
    raw = " ".join((text or "").split()).strip(" ,.;-")
    if not raw:
        return None
    known = _BRANCH_ALIASES.get(_branch_key(raw))
    return known or raw.replace("&", "and")


def split_degree_and_branch(degree: Optional[str], specialization: Optional[str] = None) -> Tuple[Optional[str], Optional[str]]:
    """(degree level, branch) from a degree line plus any separate field of study.

    "B.Tech in Computer Science and Engineering" + "Computer Science" -> ("B.Tech", "Computer Science and Engineering").
    A branch written in the degree line wins over a shorter field value that it contains.
    """
    text = " ".join((degree or "").split())
    level: Optional[str] = None
    rest = text
    for pattern, canonical in _LEVELS:
        m = pattern.match(text)
        if m:
            level = canonical
            rest = _SEPARATOR.sub("", text[m.end():])
            rest = _IN_PREFIX.sub("", rest).strip(" ,.;-")
            break
    in_line = normalize_specialization(rest) if level else None
    given = normalize_specialization(specialization)
    if in_line and given:
        branch = in_line if _branch_key(given) in _branch_key(in_line) else (given if _branch_key(in_line) in _branch_key(given) else in_line)
    else:
        branch = in_line or given
    if level is None:
        return (text or None), branch
    return level, branch
