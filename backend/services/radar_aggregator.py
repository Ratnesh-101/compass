"""
Compass — Internship Radar: detect job-board, search-result and social-media pages stored as listings.

Pure functions. URLs are parsed (hostname and path segments), never matched by substring.
"""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

# Pages on these hosts are never a single job posting.
_SOCIAL_DOMAINS = ("instagram.com", "facebook.com", "fb.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "reddit.com")
# Job boards: a single posting is fine, a search or category page is not.
_BOARD_DOMAINS = (
    "linkedin.com", "indeed.com", "glassdoor.com", "glassdoor.co.in", "ziprecruiter.com", "simplyhired.com",
    "monster.com", "naukri.com", "foundit.in", "shine.com", "timesjobs.com", "internshala.com", "wellfound.com",
)
_SEARCH_SEGMENTS = {"search", "jobs", "internships", "jobs-search", "job-search", "browse", "explore", "hashtag", "explore"}
_POSTING_SEGMENTS = {"view", "viewjob", "job-listing", "jobdetail", "job-detail", "detail", "apply", "rc"}

_BOARD_TITLE_RE = re.compile(
    r"^(?:glassdoor|linkedin|indeed|ziprecruiter|naukri|monster|internshala|simplyhired|instagram|facebook)\b[^|]{0,40}\|",
    re.IGNORECASE,
)
_COUNT_JOBS_RE = re.compile(r"\b\d[\d,]*\+?\s(?:[\w-]+\s){0,3}(?:jobs|internships)\b", re.IGNORECASE)
_PIPE_INTERNSHIPS_RE = re.compile(r"\|\s?(?:internships?|jobs)\s*$", re.IGNORECASE)
_JOBS_IN_RE = re.compile(r"\b(?:jobs|internships) in\b", re.IGNORECASE)


def _host_matches(host: str, domains: tuple) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def is_aggregator_url(url: Optional[str]) -> bool:
    """True for social pages and for search/category pages on a job board."""
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if _host_matches(host, _SOCIAL_DOMAINS):
        return True
    if not _host_matches(host, _BOARD_DOMAINS):
        return False
    segments = [s.lower() for s in parsed.path.split("/") if s]
    if any(s in _POSTING_SEGMENTS for s in segments):
        return False
    if not segments:
        return True  # the board's home page
    return any(
        s in _SEARCH_SEGMENTS or s.endswith("-jobs") or s.endswith("-internships") or s.startswith("jobs-in")
        or "-jobs-" in s or s.startswith("internships-in")
        for s in segments
    )


def is_aggregator_title(title: Optional[str]) -> bool:
    """True for titles that describe a result page ('453 startup internships jobs', 'Jobs in India')."""
    t = (title or "").strip()
    if not t:
        return False
    return bool(_BOARD_TITLE_RE.search(t) or _COUNT_JOBS_RE.search(t) or _PIPE_INTERNSHIPS_RE.search(t) or _JOBS_IN_RE.search(t))


def is_aggregator_listing(opp) -> bool:
    """A listing whose title or application URL shows it is a board, search or social page."""
    if is_aggregator_title(getattr(opp, "role_title", None)):
        return True
    if is_aggregator_url(getattr(opp, "official_application_url", None)):
        return True
    return not getattr(opp, "official_application_url", None) and is_aggregator_url(getattr(opp, "canonical_url", None))
