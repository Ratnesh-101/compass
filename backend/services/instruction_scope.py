"""
Compass - Instruction scope for chat intent parsing.

Preference, edit and delete parsers must read only what the user is instructing,
never text that is data: a task note being added, quoted text, a fenced block or a
pasted block. This module returns the instruction-only part of a message.
"""
from __future__ import annotations

import re

# Start of an add-task instruction: optional politeness, a creation verb, then a task noun
# a short distance later. Every quantifier is bounded, so matching cannot backtrack badly.
_ADD_TASK_RE = re.compile(
    r"^(?:(?:please|pls|hey|ok|okay|can you|could you|would you)[ ,]{1,3}){0,2}"
    r"(?:add|create|new|make|schedule|set up|track|put)\b[^\n]{0,60}?\b(?:tasks?|todos?|to-dos?|deadlines?|reminders?)\b",
    re.IGNORECASE,
)
# "task add karo" / "task banao" style (Hinglish) with the noun first.
_ADD_TASK_HINGLISH_RE = re.compile(
    r"^(?:ek |mera |naya |nayi )?(?:tasks?|todo|deadline|reminder)\b[^\n]{0,40}?\b(?:add|banao|bana|daalo|dalo|jodo)\b",
    re.IGNORECASE,
)
# Where the task's own data starts: "note: ...", "notes = ...", "description: ...", "with note ...".
_DATA_MARKER_RE = re.compile(
    r"\b(?:notes?|description|desc|details|comments?|body|memo)[ \t]{0,2}[:=]"
    r"|\b(?:with|and|plus)[ \t]{1,3}(?:the[ \t]{1,3}|a[ \t]{1,3})?(?:notes?|description|comments?)\b",
    re.IGNORECASE,
)
_PASTE_CUE_RE = re.compile(
    r"\b(?:paste[d]?|below|following|forwarded|email|e-mail|message|text|note|notes|quote[d]?|copied|wrote|says?|said)\b",
    re.IGNORECASE,
)
_CURLY_OR_STRAIGHT_QUOTED_RE = re.compile(r"[\"\u201c][^\"\u201c\u201d\n]{12,}[\"\u201d]")
_MAX_LEN = 4000


def is_add_task_instruction(message: str) -> bool:
    """True when the user is asking to add/create a task, so what follows is task data."""
    if not message or not isinstance(message, str):
        return False
    head = " ".join(message[:300].split())
    return bool(_ADD_TASK_RE.match(head) or _ADD_TASK_HINGLISH_RE.match(head))


def _strip_fenced(text: str) -> str:
    """Drop ``` fenced blocks (an unclosed fence swallows the rest of the message)."""
    out: list[str] = []
    pos = 0
    while True:
        start = text.find("```", pos)
        if start == -1:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        end = text.find("```", start + 3)
        if end == -1:
            break
        pos = end + 3
    return " ".join("".join(out).split())


def _strip_pasted_block(text: str) -> str:
    """Drop what follows a line that introduces pasted text ("here is the email:" then newline)."""
    lines = text.split("\n")
    for i, line in enumerate(lines[:-1]):
        stripped = line.rstrip()
        if stripped.endswith(":") and _PASTE_CUE_RE.search(stripped) and any(x.strip() for x in lines[i + 1:]):
            return "\n".join(lines[: i + 1]).rstrip(" :")
    return text


def split_task_note(message: str) -> tuple[str, str]:
    """Split an add-task message into (instruction, note). The note is plain data, never parsed."""
    if not message or not isinstance(message, str):
        return "", ""
    text = message[:_MAX_LEN]
    if not is_add_task_instruction(text):
        return message, ""
    marker = _DATA_MARKER_RE.search(text)
    if not marker:
        return message, ""
    note = text[marker.end():].strip(" \t\r\n:=-")
    return text[: marker.start()].rstrip(" ,.;-\t\r\n"), note


def instruction_only(message: str, *, strip_quotes: bool = False) -> str:
    """Return only the user's own instruction, with data spans removed.

    - Fenced blocks and pasted blocks are always removed.
    - For an add-task instruction, everything from the note/description marker onward is removed.
    - With strip_quotes, long double-quoted spans are removed (preferences parsing only,
      because a delete or edit target is legitimately quoted).
    """
    if not message or not isinstance(message, str):
        return ""
    text = message[:_MAX_LEN]
    text = _strip_fenced(text) if "```" in text else text
    text = _strip_pasted_block(text)
    if is_add_task_instruction(text):
        marker = _DATA_MARKER_RE.search(text)
        if marker:
            text = text[: marker.start()]
    if strip_quotes:
        text = _CURLY_OR_STRAIGHT_QUOTED_RE.sub(" ", text)
    return " ".join(text.split())
