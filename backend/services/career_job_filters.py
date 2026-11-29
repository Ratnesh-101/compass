"""
Compass - boilerplate filters for job-posting skill extraction.

Job pages mix the real requirements with equal-opportunity/legal text, social links, eligibility
rules and section headings. These helpers keep that text out of the required and nice-to-have
skill lists built by `career_job_match`. Plain string checks only (no regex).
"""
from __future__ import annotations

from typing import Optional, Tuple

# A line containing any of these is legal/EEO, social-link or eligibility text, never a skill list.
_LEGAL_PHRASES: Tuple[str, ...] = (
    # equal opportunity / legal
    "equal opportunity", "equal employment", "affirmative action", "without regard", "regardless of",
    "religion", "sexual orientation", "gender identity", "gender expression", "national origin",
    "veteran status", "protected veteran", "disability status", "marital status", "genetic information",
    "pregnancy", "ancestry", "applicable law", "reasonable accommodation", "e-verify", "privacy notice",
    "privacy policy", "race, color",
    # social links
    "follow us", "formerly twitter", "instagram", "facebook", "youtube", "glassdoor",
)
_ELIGIBILITY_PHRASES: Tuple[str, ...] = (
    "eligibility", "eligible", "cgpa", "gpa", "backlog", "percentage", "batch of", "graduating in",
    "year of graduation", "passout", "pass-out",
)
_BOILERPLATE_LINE_PHRASES = _LEGAL_PHRASES + _ELIGIBILITY_PHRASES
_MAX_SECTION_END_HEADER = 40

# Words that are a heading or a generic noun on their own, not a skill.
_GENERIC_ITEMS = frozenset({
    "tools", "tool", "technologies", "technology", "skills", "skill", "frameworks", "framework",
    "languages", "language", "libraries", "concepts", "fundamentals", "basics", "etc", "others",
    "other", "more", "similar", "related", "related fields", "equivalent", "experience", "knowledge",
    "ability", "understanding", "familiarity", "exposure", "proficiency", "platforms", "systems",
    "requirements", "qualifications", "responsibilities", "criteria", "preferred", "required",
    "nice to have", "must have", "bonus", "plus", "a plus", "good to have", "minimum", "about us",
    "linkedin", "twitter", "x", "instagram", "facebook", "youtube", "careers", "apply", "apply now",
    # verbs and gerunds cut off from their object ("... experience developing"), never a skill
    "developing", "building", "designing", "writing", "working", "using", "creating", "implementing",
    "maintaining", "testing", "deploying", "managing", "supporting", "delivering", "learning",
})

# A requirement cannot end on one of these: the sentence was cut mid-phrase.
_DANGLING_ENDINGS = frozenset({
    "and", "or", "with", "in", "of", "to", "for", "the", "a", "an", "on", "at", "by", "as", "from",
    "including", "such", "like", "using", "etc", "&", "plus", "than", "that", "which", "into",
})
_FRAGMENT_STOPWORDS = frozenset({
    "and", "or", "with", "in", "of", "to", "for", "the", "a", "an", "on", "at", "by", "as", "from",
    "is", "are", "be", "any", "all", "such", "like", "etc", "&", "good", "strong", "basic", "related",
    "other", "similar", "various", "experience", "knowledge", "understanding", "ability", "skills",
})
_MIN_MEANINGFUL_WORDS = 2

# Heading endings: "Minimum eligibility criteria", "Basic qualifications", ...
_HEADING_ENDINGS: Tuple[str, ...] = (
    "criteria", "requirements", "qualifications", "responsibilities", "eligibility", "skills required",
    "what you'll do", "what you will do", "about the role", "about you", "who you are",
)

# Leading filler removed from an item: "including data structures" -> "data structures".
_LEADING_FILLER: Tuple[str, ...] = (
    "including ", "include ", "includes ", "such as ", "e.g. ", "e.g ", "eg. ", "like ", "especially ",
    "preferably ", "ideally ", "knowledge of ", "experience with ", "experience in ", "proficiency in ",
    "proficiency with ", "familiarity with ", "exposure to ", "understanding of ", "strong ", "solid ",
    "fluency in ", "fluent in ", "fluency with ", "expertise in ", "competence in ", "command of ",
    "good ", "basic ", "working knowledge of ", "hands-on ", "and ", "or ",
)

_URL_MARKERS: Tuple[str, ...] = ("http:", "https:", "www.", "://", "@")
# ".io" and ".net" are left out on purpose: Socket.io, ASP.NET.
_DOMAIN_SUFFIXES: Tuple[str, ...] = (".com", ".org", ".co", ".in", ".jobs")
_BRACKETS = "[]{}<>"


def is_boilerplate_line(line: str) -> bool:
    """True for legal/EEO, social-link and eligibility lines, which never hold a skill list."""
    low = " ".join((line or "").lower().split())
    return any(phrase in low for phrase in _BOILERPLATE_LINE_PHRASES)


def ends_skill_section(line: str) -> bool:
    """Legal/social text, or a short eligibility heading: nothing after it belongs to the skill lists."""
    low = " ".join((line or "").lower().split())
    if any(phrase in low for phrase in _LEGAL_PHRASES):
        return True
    return len(low) <= _MAX_SECTION_END_HEADER and any(phrase in low for phrase in _ELIGIBILITY_PHRASES)


def _looks_like_url(item: str) -> bool:
    low = item.lower()
    if any(m in low for m in _URL_MARKERS):
        return True
    word = low.split()[-1] if low.split() else ""
    return any(word.endswith(sfx) for sfx in _DOMAIN_SUFFIXES)


def clean_skill_item(item: str) -> Optional[str]:
    """The item as a skill name, or None when it is a URL, bracket fragment, heading or generic word."""
    text = " ".join((item or "").split())
    if not text or any(ch in text for ch in _BRACKETS) or text.count("(") != text.count(")"):
        return None
    if _looks_like_url(text):
        return None
    changed = True
    while changed:
        changed = False
        low = text.lower()
        for filler in _LEADING_FILLER:
            if low.startswith(filler) and len(text) > len(filler):
                text = text[len(filler):].strip()
                changed = True
                break
    text = text.strip(" .,:;-*")
    low = text.lower()
    if not text or low in _GENERIC_ITEMS or is_boilerplate_line(low):
        return None
    if any(low == end or low.endswith(" " + end) for end in _HEADING_ENDINGS):
        return None
    words = low.split()
    # "related web technologies" / "similar tools": a vague pointer, not a named skill
    if words[0] in ("related", "similar", "equivalent", "relevant") or words[-1] in _DANGLING_ENDINGS:
        return None
    return text


def ends_mid_phrase(item: str) -> bool:
    """True when the text stops on a connector or open bracket, so it was cut off."""
    text = " ".join((item or "").split()).strip(" .:;-*")
    if not text:
        return True
    return text.split()[-1].strip(".,:;()-*").lower() in _DANGLING_ENDINGS or text.endswith(("(", ",", "&"))


def is_requirement_fragment(item: str) -> bool:
    """True for a requirement line that is too short to mean anything or stops mid-phrase."""
    text = " ".join((item or "").split()).strip(" .,:;-*")
    if ends_mid_phrase(text):
        return True
    words = [w.strip(".,:;()-*").lower() for w in text.split()]
    meaningful = [w for w in words if len(w) > 1 and w not in _FRAGMENT_STOPWORDS]
    return len(meaningful) < _MIN_MEANINGFUL_WORDS


def display_percent(value: float) -> int:
    """Whole percent rounded half up, the same as the badge's Math.round (Python's round(12.5) is 12)."""
    return int(max(0.0, min(100.0, float(value))) + 0.5)


__all__ = [
    "clean_skill_item", "display_percent", "ends_mid_phrase", "ends_skill_section", "is_boilerplate_line",
    "is_requirement_fragment",
]
