"""
Compass — Internship Radar: detect pages stored as listings that are not a single job posting.

Covers job-board search pages, social and Q&A posts, blogs, dictionary, university and government
apply-help pages, and cards with a junk title ("?", "Page 5 of 6").

Pure functions. URLs are parsed (hostname and path segments), never matched by substring.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

# Pages on these hosts are never a single job posting: social, Q&A, blog and reference sites.
_SOCIAL_DOMAINS = (
    "instagram.com", "facebook.com", "fb.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "reddit.com",
    "quora.com", "stackoverflow.com", "stackexchange.com", "medium.com", "substack.com", "blogspot.com",
    "wordpress.com", "dev.to", "hashnode.dev", "tumblr.com", "pinterest.com", "brainly.in", "brainly.com",
    "merriam-webster.com", "dictionary.com", "thefreedictionary.com", "collinsdictionary.com",
    "oxfordlearnersdictionaries.com", "vocabulary.com", "wiktionary.org", "wikipedia.org", "wikihow.com",
)
# Job boards: a single posting is fine, a search or category page is not.
_BOARD_DOMAINS = (
    "linkedin.com", "indeed.com", "glassdoor.com", "glassdoor.co.in", "ziprecruiter.com", "simplyhired.com",
    "monster.com", "naukri.com", "foundit.in", "shine.com", "timesjobs.com", "internshala.com", "wellfound.com",
)
# LinkedIn paths that are people, company pages or posts rather than jobs.
_LINKEDIN_NON_JOB = {"posts", "pulse", "feed", "in", "company", "school", "groups", "showcase", "learning", "events", "advice"}
# Universities and governments: only their admission/benefit "how to apply" pages are excluded.
_INSTITUTION_SUFFIXES = (".edu", ".gov", ".ac.in", ".edu.in", ".gov.in", ".ac.uk", ".gov.uk", ".edu.au", ".gov.au")
_APPLY_HELP_SEGMENTS = {
    "apply", "how-to-apply", "apply-now", "admissions", "admission", "undergraduate-admissions", "financial-aid",
    "education", "students", "prospective-students",
}
_SEARCH_SEGMENTS = {"search", "jobs", "internships", "jobs-search", "job-search", "browse", "explore", "hashtag"}
_POSTING_SEGMENTS = {"view", "viewjob", "job-listing", "jobdetail", "job-detail", "detail", "apply", "rc"}

_BOARD_TITLE_RE = re.compile(
    r"^(?:glassdoor|linkedin|indeed|ziprecruiter|naukri|monster|internshala|simplyhired|instagram|facebook)\b[^|]{0,40}\|",
    re.IGNORECASE,
)
_COUNT_JOBS_RE = re.compile(r"\b\d[\d,]*\+?\s(?:[\w-]+\s){0,3}(?:jobs|internships)\b", re.IGNORECASE)
_PIPE_INTERNSHIPS_RE = re.compile(r"\|\s?(?:internships?|jobs)\s*$", re.IGNORECASE)
_JOBS_IN_RE = re.compile(r"\b(?:jobs|internships) in\b", re.IGNORECASE)
_PAGE_N_OF_M_RE = re.compile(r"^\s*page \d+ of \d+", re.IGNORECASE)


def _host_matches(host: str, domains: tuple) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def _is_board_search_segment(s: str) -> bool:
    return (
        s in _SEARCH_SEGMENTS or s.endswith("-jobs") or s.endswith("-internships") or s.startswith("jobs-in")
        or "-jobs-" in s or s.startswith("internships-in") or s.endswith("-jobs.html") or s.endswith("-internships.html")
        or (s.startswith("q-") and s.endswith(".html"))
    )


def is_aggregator_url(url: Optional[str]) -> bool:
    """True for social/Q&A/reference pages, apply-help pages and search or category pages on a job board."""
    try:
        parsed = urlparse((url or "").strip())
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    segments = [s.lower() for s in parsed.path.split("/") if s]
    if _host_matches(host, _SOCIAL_DOMAINS):
        return True
    if any(host.endswith(suffix) for suffix in _INSTITUTION_SUFFIXES):
        # depaul.edu/apply, va.gov/education/how-to-apply: short help pages, not a posting.
        return 0 < len(segments) <= 3 and any(s in _APPLY_HELP_SEGMENTS for s in segments)
    if not _host_matches(host, _BOARD_DOMAINS):
        return False
    if _host_matches(host, ("linkedin.com",)) and segments and segments[0] in _LINKEDIN_NON_JOB:
        return True
    if any(s in _POSTING_SEGMENTS for s in segments):
        return False
    if not segments:
        return True  # the board's home page
    return any(_is_board_search_segment(s) for s in segments)


def is_junk_title(title: Optional[str]) -> bool:
    """True for an empty title, one with no letters or digits ('?', '...'), or a pagination label."""
    t = (title or "").strip()
    if not t or not any(ch.isalnum() for ch in t):
        return True
    return bool(_PAGE_N_OF_M_RE.match(t))


def is_aggregator_title(title: Optional[str]) -> bool:
    """True for titles that describe a result page ('453 startup internships jobs', 'Jobs in India')."""
    t = (title or "").strip()
    if not t:
        return False
    return bool(
        _BOARD_TITLE_RE.search(t) or _COUNT_JOBS_RE.search(t) or _PIPE_INTERNSHIPS_RE.search(t)
        or _JOBS_IN_RE.search(t) or is_junk_title(t)
    )


def is_junk_page(role_title: Optional[str], *urls: Optional[str]) -> bool:
    """True when a discovered page should not become a listing (checked before it is stored)."""
    return is_aggregator_title(role_title) or is_junk_title(role_title) or any(is_aggregator_url(u) for u in urls)


def is_aggregator_listing(opp) -> bool:
    """A listing whose title or application URL shows it is a board, search, social or help page."""
    if is_aggregator_title(getattr(opp, "role_title", None)) or is_junk_title(getattr(opp, "role_title", None)):
        return True
    if is_aggregator_url(getattr(opp, "official_application_url", None)):
        return True
    return not getattr(opp, "official_application_url", None) and is_aggregator_url(getattr(opp, "canonical_url", None))
