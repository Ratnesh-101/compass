"""Detects keyboard-mash tokens in a task clause so they are reported instead of merged into a neighbour."""
from __future__ import annotations

import re

# Short or common vowelless abbreviations that are legitimate in task titles.
_VOWELLESS_OK = frozenset({"dbms", "html", "http", "https", "xhtml", "xml", "ppts", "pptx", "docx", "xlsx", "bhk"})
_WORD = re.compile(r"[a-z]+")


def has_gibberish(tokens: list[str]) -> bool:
    """True when a token of 4+ letters has no vowel (y counts) and is not a known abbreviation ("qwzx")."""
    for tok in tokens:
        w = tok.lower().strip(",.;:()!?\"'")
        if len(w) >= 4 and _WORD.fullmatch(w) and w not in _VOWELLESS_OK and not any(c in "aeiouy" for c in w):
            return True
    return False
