"""
Compass - extra India internship sources for the Radar (public, no API key, no login).

Sources (found and fetched on 30 Nov 2026, see docs/radar-sources.md):
* Oracle Recruiting Cloud public candidate-site REST API (Honeywell today; any Oracle-Cloud employer can be added).
* Amazon Jobs public search JSON (country=IND).
* A few official programmes with published dates or an always-open page.

Everything here is read-only. Failures never raise: a failing source returns an empty list.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from backend.models_radar import EmployerType, OpportunityStatus
from backend.services.radar_ats import _build_opportunity
from backend.services.security import safe_http_get

logger = logging.getLogger("compass.radar.india_extra")

# (company display name, Oracle HCM host, candidate-site number)
ORACLE_HCM_EMPLOYERS: List[Tuple[str, str, str]] = [
    ("Honeywell", "ibqbjb.fa.ocs.oraclecloud.com", "CX_1"),
]
ORACLE_PAGE_SIZE = 200
ORACLE_MAX_PAGES = 4
_INTERN_RE = re.compile(r"\b(intern|internship|trainee|apprentice|co-?op)\b", re.IGNORECASE)
_HOST_RE = re.compile(r"^[a-z0-9.-]+\.oraclecloud\.com$")
_ID_RE = re.compile(r"^[A-Za-z0-9_]+$")
AMAZON_URL = "https://www.amazon.jobs/en/search.json?country=IND&base_query=intern&result_limit=100"


def _parse_date(raw: Any) -> Optional[datetime]:
    if not raw:
        return None
    text = str(raw).strip()
    for fmt, size in (("%Y-%m-%d", 10), ("%B %d, %Y", 40), ("%b %d, %Y", 40)):
        try:
            return datetime.strptime(text[:size], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def oracle_hcm_url(host: str, site: str, offset: int = 0) -> str:
    return (
        f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
        f"?onlyData=true&expand=requisitionList&finder=findReqs;siteNumber={site},keyword=intern,"
        f"limit={ORACLE_PAGE_SIZE},offset={offset}"
    )


def parse_oracle_hcm(payload: Any, company: str, host: str, site: str, source_url: str = "") -> List[Dict[str, Any]]:
    """India internship requisitions from an Oracle Recruiting Cloud response. Tolerant of missing fields."""
    out: List[Dict[str, Any]] = []
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return out
    reqs = items[0].get("requisitionList")
    if not isinstance(reqs, list):
        return out
    if not _HOST_RE.match(host) or not _ID_RE.match(site):
        return out
    for req in reqs:
        if not isinstance(req, dict):
            continue
        title = str(req.get("Title") or "").strip()
        req_id = str(req.get("Id") or "").strip()
        location = str(req.get("PrimaryLocation") or "").strip()
        country = str(req.get("PrimaryLocationCountry") or "").strip().upper()
        if not title or not _ID_RE.match(req_id) or not _INTERN_RE.search(title):
            continue
        if country != "IN" and "india" not in location.lower():
            continue
        url = f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{req_id}"
        out.append(_build_opportunity(
            company_name=company, role_title=title, location_str=location or "India", official_url=url,
            provider="oracle_hcm", posted_dt=_parse_date(req.get("PostedDate")), source_url=source_url or url,
        ))
    return out


def parse_amazon(payload: Any, source_url: str = AMAZON_URL) -> List[Dict[str, Any]]:
    """India internships from Amazon Jobs search JSON (country=IND). Non-intern titles are dropped."""
    out: List[Dict[str, Any]] = []
    jobs = payload.get("jobs") if isinstance(payload, dict) else None
    if not isinstance(jobs, list):
        return out
    for job in jobs:
        if not isinstance(job, dict):
            continue
        title = str(job.get("title") or "").strip()
        path = str(job.get("job_path") or "").strip()
        location = str(job.get("location") or "").strip()
        if not title or not path.startswith("/en/jobs/") or not _INTERN_RE.search(title):
            continue
        if not location.upper().startswith("IN,"):
            continue
        out.append(_build_opportunity(
            company_name="Amazon", role_title=title, location_str=location.replace("IN, ", "India, ", 1),
            official_url=f"https://www.amazon.jobs{path}", provider="amazon_jobs",
            posted_dt=_parse_date(job.get("posted_date")), source_url=source_url,
        ))
    return out


async def _get_json(url: str, timeout: float) -> Any:
    status, text, _ = await safe_http_get(url, timeout=timeout)
    if status != 200 or not text:
        return None
    return json.loads(text)


async def fetch_oracle_hcm_opportunities(budget_seconds: float = 40.0) -> List[Dict[str, Any]]:
    deadline = time.monotonic() + budget_seconds
    found: List[Dict[str, Any]] = []
    for company, host, site in ORACLE_HCM_EMPLOYERS:
        for page in range(ORACLE_MAX_PAGES):
            remaining = deadline - time.monotonic()
            if remaining <= 1:
                return found
            url = oracle_hcm_url(host, site, offset=page * ORACLE_PAGE_SIZE)
            try:
                data = await _get_json(url, min(15.0, remaining))
            except Exception as exc:
                logger.debug("Oracle HCM %s page %s skipped: %s", company, page, type(exc).__name__)
                break
            if data is None:
                break
            found.extend(parse_oracle_hcm(data, company, host, site, source_url=url))
            reqs = (((data.get("items") or [{}])[0]) or {}).get("requisitionList") or []
            if len(reqs) < ORACLE_PAGE_SIZE:
                break
    return found


async def fetch_amazon_opportunities(timeout: float = 15.0) -> List[Dict[str, Any]]:
    try:
        data = await _get_json(AMAZON_URL, timeout)
    except Exception as exc:
        logger.debug("Amazon Jobs skipped: %s", type(exc).__name__)
        return []
    return parse_amazon(data) if data else []


def programme_opportunities() -> List[Dict[str, Any]]:
    """Official programmes with a published window or an always-open page (dates exactly as published)."""
    base: Dict[str, Any] = {
        "country": "India", "is_india_eligible": True, "category": "research",
        "employer_identity_verified": True, "official_source_confirmed": True, "application_url_checked": False,
        "source_authority": "tier_1", "last_verified_at": None,
        "posted_at": None, "posted_at_precision": "unknown", "posting_datetime_utc": None,
        "requirements": {"eligible_countries": ["India"], "eligible_degree_types": ["B.Tech", "B.E."], "required_skills": []},
    }
    return [
        {**base, "company_name": "Linux Foundation (CNCF)", "role_title": "LFX Mentorship 2027 Term 1 (open source, remote)",
         "employer_type": EmployerType.ENTERPRISE, "opportunity_type": "internship", "category": "software",
         "location": "Remote", "work_arrangement": "remote",
         "official_application_url": "https://mentorship.lfx.linuxfoundation.org/",
         "canonical_url": "https://mentorship.lfx.linuxfoundation.org/",
         "current_status": OpportunityStatus.UPCOMING_CONFIRMED, "confirmed_open_date": date(2027, 2, 3),
         "duration": "Programme 8 Mar to 28 May 2027", "compensation": "Paid stipend",
         "description": "LFX Mentorship 2027 Term 1: mentee applications open 3 to 16 Feb 2027 (published schedule in the CNCF mentoring repository); programme runs 8 Mar to 28 May 2027.",
         "verification_evidence": "Dates from the cncf/mentoring 2027 Term 1 README (Apache-2.0); to be re-checked when applications open.",
         "source_name": "CNCF mentoring schedule", "source_type": "official_programme_calendar",
         "source_url": "https://github.com/cncf/mentoring/tree/main/programs/lfx-mentorship/2027"},
        {**base, "company_name": "ISRO", "role_title": "Internship and Student Project Trainee Scheme (BE/B.Tech, up to 45 days)",
         "employer_type": EmployerType.RESEARCH, "opportunity_type": "research",
         "location": "ISRO centres across India", "work_arrangement": "onsite",
         "official_application_url": "https://www.isro.gov.in/InternshipAndProjects.html",
         "canonical_url": "https://www.isro.gov.in/InternshipAndProjects.html",
         "current_status": OpportunityStatus.NEEDS_VERIFICATION, "confirmed_open_date": None,
         "duration": "Up to 45 days", "compensation": None,
         "description": "Rolling scheme: B.E./B.Tech students after the 6th semester with at least 60% (or CGPA 6.32) who are Indian citizens can apply through individual ISRO centres.",
         "verification_evidence": "Eligibility as stated on the official ISRO page; the nightly check confirms the page is still live.",
         "source_name": "ISRO official website", "source_type": "official_government_portal",
         "source_url": "https://www.isro.gov.in/InternshipAndProjects.html"},
    ]


async def fetch_extra_india_opportunities() -> List[Dict[str, Any]]:
    """All extra sources; never raises."""
    results: List[Dict[str, Any]] = []
    for name, coro in (("oracle", fetch_oracle_hcm_opportunities()), ("amazon", fetch_amazon_opportunities())):
        try:
            results.extend(await coro)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("extra India source %s failed: %s", name, type(exc).__name__)
    results.extend(programme_opportunities())
    return results
