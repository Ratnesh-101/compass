"""
Compass — Internship Radar Database Access Layer.

Handles storage, retrieval, filtering, deduplication, historical cycle tracking,
user application tracking, and sync run telemetry for opportunities.
Supports asyncpg connection pooling with graceful in-memory fallbacks when DB pool is offline.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import asyncpg
from pydantic import ValidationError

from backend.memory.db import get_pool as _raw_get_pool
from backend.services.radar_profile_parse import derive_country, latest_education, parse_grade
from backend.models_radar import (
    ApplicationStatus,
    OpportunityCycleOut,
    OpportunityOut,
    OpportunityRequirementsOut,
    OpportunitySourceOut,
    OpportunityStatus,
    UserOpportunityProfileIn,
)

logger = logging.getLogger("compass.memory.radar")

# In-memory storage fallback for offline / test environments
_in_memory_opportunities: Dict[int, Dict[str, Any]] = {}
_in_memory_user_profiles: Dict[str, Dict[str, Any]] = {}
_in_memory_user_opps: Dict[str, Dict[str, Any]] = {}
_in_memory_sync_runs: List[Dict[str, Any]] = []
_id_seq = 1000

_db_pool_available: bool = True
_last_db_failure_time: float = 0.0
_DB_RETRY_INTERVAL_SEC: float = 5.0

async def get_pool() -> Optional[asyncpg.Pool]:
    """Return database pool with cooldown retry instead of permanent latch."""
    global _db_pool_available, _last_db_failure_time
    import time
    now = time.monotonic()
    if not _db_pool_available:
        if now - _last_db_failure_time < _DB_RETRY_INTERVAL_SEC:
            return None
        _db_pool_available = True
    try:
        pool = await asyncio.wait_for(_raw_get_pool(), timeout=15.0)
        if pool is not None:
            _db_pool_available = True
            return pool
        else:
            _db_pool_available = False
            _last_db_failure_time = now
            return None
    except Exception as e:
        _db_pool_available = False
        _last_db_failure_time = now
        logger.info(f"Database connection pool unavailable ({e}); using radar in-memory storage mode (retry in {_DB_RETRY_INTERVAL_SEC}s).")
        return None


def _parse_row_to_opportunity(row: Dict[str, Any], sources: List[Dict[str, Any]], cycles: List[Dict[str, Any]]) -> OpportunityOut:
    reqs = None
    if row.get("requirements"):
        req_data = row["requirements"]
        reqs = OpportunityRequirementsOut(
            eligible_degree_types=req_data.get("eligible_degree_types") or [],
            eligible_academic_years=req_data.get("eligible_academic_years") or [],
            eligible_graduation_years=req_data.get("eligible_graduation_years") or [],
            eligible_countries=req_data.get("eligible_countries") or [],
            work_auth_required=req_data.get("work_auth_required"),
            sponsorship_available=req_data.get("sponsorship_available"),
            required_skills=req_data.get("required_skills") or [],
            preferred_skills=req_data.get("preferred_skills") or [],
            min_gpa=float(req_data["min_gpa"]) if req_data.get("min_gpa") is not None else None,
            gpa_scale=float(req_data["gpa_scale"]) if req_data.get("gpa_scale") is not None else 10.0,
            no_active_backlogs=bool(req_data.get("no_active_backlogs", False)),
            has_conflicting_requirements=bool(req_data.get("has_conflicting_requirements", False)),
            other_mandatory_requirements=req_data.get("other_mandatory_requirements"),
            unknown_requirements=req_data.get("unknown_requirements") or [],
        )
    elif row.get("eligible_academic_years") is not None or row.get("eligible_degree_types") is not None or row.get("min_gpa") is not None:
        reqs = OpportunityRequirementsOut(
            eligible_degree_types=row.get("eligible_degree_types") or [],
            eligible_academic_years=row.get("eligible_academic_years") or [],
            eligible_graduation_years=row.get("eligible_graduation_years") or [],
            eligible_countries=row.get("eligible_countries") or [],
            work_auth_required=row.get("work_auth_required"),
            sponsorship_available=row.get("sponsorship_available"),
            required_skills=row.get("required_skills") or [],
            preferred_skills=row.get("preferred_skills") or [],
            min_gpa=float(row["min_gpa"]) if row.get("min_gpa") is not None else None,
            gpa_scale=float(row["gpa_scale"]) if row.get("gpa_scale") is not None else 10.0,
            no_active_backlogs=bool(row.get("no_active_backlogs", False)),
            has_conflicting_requirements=bool(row.get("has_conflicting_requirements", False)),
            other_mandatory_requirements=row.get("other_mandatory_requirements"),
            unknown_requirements=row.get("unknown_requirements") or [],
        )

    src_models = [
        OpportunitySourceOut(
            id=s.get("id"),
            source_name=s.get("source_name", ""),
            source_type=s.get("source_type", ""),
            source_url=s.get("source_url", ""),
            source_authority=s.get("source_authority", "tier_2"),
            discovered_at=s.get("discovered_at"),
            last_checked_at=s.get("last_checked_at"),
            verification_result=s.get("verification_result"),
            is_official_source=bool(s.get("is_official_source", False)),
        )
        for s in sources
    ]

    cycle_models = [
        OpportunityCycleOut(
            id=c.get("id"),
            cycle_year=c.get("cycle_year", 2025),
            observed_open_date=c.get("observed_open_date"),
            observed_close_date=c.get("observed_close_date"),
            date_precision=c.get("date_precision", "day"),
            verification_status=c.get("verification_status", "verified"),
            observation_type=c.get("observation_type", "confirmed"),
            notes=c.get("notes"),
        )
        for c in cycles
    ]

    return OpportunityOut(
        id=row["id"],
        company_name=row["company_name"],
        normalized_company=row.get("normalized_company") or row["company_name"],
        role_title=row["role_title"],
        employer_type=row.get("employer_type") or "enterprise",
        opportunity_type=row.get("opportunity_type", "internship"),
        category=row.get("category", "general"),
        location=row.get("location"),
        work_arrangement=row.get("work_arrangement", "unknown"),
        country=row.get("country", "India"),
        is_india_eligible=bool(row.get("is_india_eligible", True)),
        compensation=row.get("compensation"),
        duration=row.get("duration"),
        official_application_url=row.get("official_application_url"),
        canonical_url=row.get("canonical_url", ""),
        current_status=row.get("current_status", OpportunityStatus.DISCOVERED),
        confirmed_open_date=row.get("confirmed_open_date"),
        confirmed_close_date=row.get("confirmed_close_date"),
        description=row.get("description"),
        last_verified_at=row.get("last_verified_at"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
        verification_evidence=row.get("verification_evidence"),
        employer_identity_verified=bool(row.get("employer_identity_verified", False)),
        official_source_confirmed=bool(row.get("official_source_confirmed", False)),
        application_url_checked=bool(row.get("application_url_checked", False)),
        posted_at=row.get("posted_at"),
        posted_at_precision=row.get("posted_at_precision") or "unknown",
        requirements=reqs,
        sources=src_models,
        cycles=cycle_models,
        is_saved=bool(row.get("is_saved", False)),
        is_dismissed=bool(row.get("is_dismissed", False)),
        application_status=row.get("application_status"),
        application_date=row.get("application_date"),
        personal_deadline=row.get("personal_deadline"),
        private_notes=row.get("private_notes"),
        career_application_id=row.get("career_application_id"),
        career_application_status=row.get("career_application_status"),
        career_application_opportunity_id=row.get("career_application_opportunity_id"),
    )


async def upsert_opportunity(
    company_name: str,
    role_title: str,
    canonical_url: str,
    official_application_url: Optional[str] = None,
    current_status: str = OpportunityStatus.DISCOVERED,
    opportunity_type: str = "internship",
    employer_type: str = "enterprise",
    category: str = "general",
    location: Optional[str] = None,
    work_arrangement: str = "unknown",
    country: str = "India",
    is_india_eligible: bool = True,
    compensation: Optional[str] = None,
    duration: Optional[str] = None,
    confirmed_open_date: Optional[date] = None,
    confirmed_close_date: Optional[date] = None,
    description: Optional[str] = None,
    last_verified_at: Optional[datetime] = None,
    verification_evidence: Optional[str] = None,
    employer_identity_verified: bool = False,
    official_source_confirmed: bool = False,
    application_url_checked: bool = False,
    posted_at: Optional[datetime] = None,
    posted_at_precision: Optional[str] = None,
) -> int:
    """Insert or update an opportunity idempotently using canonical_url."""
    global _id_seq
    pool = await get_pool()
    norm_co = re.sub(r"[^\w\s-]", "", company_name.strip().lower())
    norm_co = re.sub(r"\b(inc|incorporated|llc|ltd|limited|corp|corporation|technologies|tech|solutions|group|services|software)\b", "", norm_co).strip()
    norm_loc = (location or "remote").strip().lower()

    if not pool:
        # In-memory fallback
        for opp_id, opp in _in_memory_opportunities.items():
            same_canon = opp.get("canonical_url") == canonical_url
            same_dedup_key = (
                opp.get("normalized_company") == norm_co
                and opp.get("role_title", "").strip().lower() == role_title.strip().lower()
                and (opp.get("location") or "remote").strip().lower() == norm_loc
            )
            if same_canon or same_dedup_key:
                # Status precedence & protection rules:
                existing_st = opp.get("current_status")
                new_st = current_status
                if existing_st in ("CLOSED_CONFIRMED", "CANCELLED_CONFIRMED"):
                    if current_status not in ("CLOSED_CONFIRMED", "CANCELLED_CONFIRMED"):
                        new_st = existing_st
                elif existing_st == "OPEN_CONFIRMED":
                    if current_status in ("DISCOVERED", "NEEDS_VERIFICATION"):
                        new_st = existing_st
                elif existing_st == "UPCOMING_CONFIRMED":
                    if current_status in ("DISCOVERED", "NEEDS_VERIFICATION"):
                        new_st = existing_st

                # Evidence protection
                has_verified_evidence = opp.get("employer_identity_verified") or opp.get("official_source_confirmed")
                if has_verified_evidence and not (employer_identity_verified or official_source_confirmed):
                    eff_evidence = opp.get("verification_evidence") or verification_evidence
                else:
                    eff_evidence = verification_evidence or opp.get("verification_evidence")

                pref_url = official_application_url or opp.get("official_application_url")
                if opp.get("official_application_url") and not official_application_url:
                    pref_url = opp.get("official_application_url")
                elif official_application_url and any(ats in official_application_url for ats in ["greenhouse", "lever", "workday", "smartrecruiters", "ashby"]):
                    pref_url = official_application_url

                opp.update({
                    "company_name": company_name,
                    "role_title": role_title,
                    "employer_type": employer_type or opp.get("employer_type", "enterprise"),
                    "category": category or opp.get("category", "general"),
                    "location": location or opp.get("location"),
                    "work_arrangement": work_arrangement if work_arrangement != "unknown" else opp.get("work_arrangement", "unknown"),
                    "compensation": compensation or opp.get("compensation"),
                    "duration": duration or opp.get("duration"),
                    "official_application_url": pref_url,
                    "current_status": new_st,
                    "last_verified_at": last_verified_at or opp.get("last_verified_at"),
                    "verification_evidence": eff_evidence,
                    "employer_identity_verified": employer_identity_verified or opp.get("employer_identity_verified", False),
                    "official_source_confirmed": official_source_confirmed or opp.get("official_source_confirmed", False),
                    "application_url_checked": application_url_checked or opp.get("application_url_checked", False),
                    "posted_at": posted_at or opp.get("posted_at"),
                    "posted_at_precision": posted_at_precision or opp.get("posted_at_precision", "unknown"),
                })
                return opp_id
        _id_seq += 1
        _in_memory_opportunities[_id_seq] = {
            "id": _id_seq,
            "company_name": company_name,
            "normalized_company": norm_co,
            "role_title": role_title,
            "employer_type": employer_type,
            "opportunity_type": opportunity_type,
            "category": category,
            "location": location,
            "work_arrangement": work_arrangement,
            "country": country,
            "is_india_eligible": is_india_eligible,
            "compensation": compensation,
            "duration": duration,
            "official_application_url": official_application_url,
            "canonical_url": canonical_url,
            "current_status": current_status,
            "confirmed_open_date": confirmed_open_date,
            "confirmed_close_date": confirmed_close_date,
            "description": description,
            "last_verified_at": last_verified_at,
            "verification_evidence": verification_evidence,
            "employer_identity_verified": employer_identity_verified,
            "official_source_confirmed": official_source_confirmed,
            "application_url_checked": application_url_checked,
            "posted_at": posted_at,
            "posted_at_precision": posted_at_precision or "unknown",
            "sources": [],
            "cycles": [],
            "requirements": {},
        }
        return _id_seq
    eff_posted_precision = posted_at_precision or "unknown"

    async with pool.acquire() as conn:
        existing = await conn.fetchrow(
            """
            SELECT id, canonical_url, official_application_url, current_status,
                   employer_identity_verified, official_source_confirmed, verification_evidence,
                   posted_at, posted_at_precision
            FROM opportunities
            WHERE canonical_url = $1
               OR (normalized_company = $2 AND LOWER(role_title) = LOWER($3) AND LOWER(COALESCE(location, 'remote')) = $4)
            LIMIT 1;
            """,
            canonical_url, norm_co, role_title.strip(), norm_loc
        )

        if existing:
            opp_id = existing["id"]
            pref_url = official_application_url or existing["official_application_url"]
            if existing["official_application_url"] and not official_application_url:
                pref_url = existing["official_application_url"]
            elif official_application_url and any(ats in official_application_url for ats in ["greenhouse", "lever", "workday", "smartrecruiters", "ashby"]):
                pref_url = official_application_url

            update_q = """
            UPDATE opportunities SET
                company_name = $1,
                role_title = $2,
                employer_type = COALESCE(NULLIF($3, 'enterprise'), employer_type),
                category = $4,
                location = COALESCE($5, location),
                work_arrangement = CASE WHEN $6 != 'unknown' THEN $6 ELSE work_arrangement END,
                country = $7,
                is_india_eligible = $8,
                compensation = COALESCE($9, compensation),
                duration = COALESCE($10, duration),
                official_application_url = COALESCE($11, official_application_url),
                current_status = CASE
                    WHEN opportunities.current_status IN ('CLOSED_CONFIRMED', 'CANCELLED_CONFIRMED') THEN
                        CASE WHEN $12 IN ('CLOSED_CONFIRMED', 'CANCELLED_CONFIRMED') THEN $12 ELSE opportunities.current_status END
                    WHEN opportunities.current_status = 'OPEN_CONFIRMED' AND $12 IN ('DISCOVERED', 'NEEDS_VERIFICATION') THEN opportunities.current_status
                    WHEN opportunities.current_status = 'OPEN_CONFIRMED' AND $12 IN ('UPCOMING_CONFIRMED','ANNOUNCED') THEN opportunities.current_status
                    WHEN opportunities.current_status = 'UPCOMING_CONFIRMED' AND $12 IN ('DISCOVERED', 'NEEDS_VERIFICATION') THEN opportunities.current_status
                    ELSE $12
                END,
                confirmed_open_date = COALESCE($13, confirmed_open_date),
                confirmed_close_date = COALESCE($14, confirmed_close_date),
                description = COALESCE($15, description),
                last_verified_at = COALESCE($16, last_verified_at),
                verification_evidence = CASE
                    WHEN (opportunities.employer_identity_verified OR opportunities.official_source_confirmed)
                         AND NOT ($17 OR $18)
                         THEN COALESCE(opportunities.verification_evidence, $19)
                    ELSE COALESCE($19, opportunities.verification_evidence)
                END,
                employer_identity_verified = $17 OR opportunities.employer_identity_verified,
                official_source_confirmed = $18 OR opportunities.official_source_confirmed,
                application_url_checked = $20 OR opportunities.application_url_checked,
                posted_at = COALESCE($21, opportunities.posted_at),
                posted_at_precision = COALESCE($22, opportunities.posted_at_precision),
                updated_at = now()
            WHERE id = $23
            RETURNING id;
            """
            await conn.execute(
                update_q,
                company_name.strip(), role_title.strip(), employer_type, category, location,
                work_arrangement, country, is_india_eligible, compensation, duration,
                pref_url, current_status, confirmed_open_date, confirmed_close_date,
                description, last_verified_at, employer_identity_verified,
                official_source_confirmed, verification_evidence, application_url_checked,
                posted_at, eff_posted_precision,
                opp_id
            )
            return opp_id

        insert_q = """
        INSERT INTO opportunities (
            company_name, normalized_company, role_title, opportunity_type, employer_type, category,
            location, work_arrangement, country, is_india_eligible, compensation, duration,
            official_application_url, canonical_url, current_status, confirmed_open_date,
            confirmed_close_date, description, last_verified_at, verification_evidence,
            employer_identity_verified, official_source_confirmed, application_url_checked,
            posted_at, posted_at_precision,
            created_at, updated_at
        ) VALUES (
            $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, $21, $22, $23, $24, $25, now(), now()
        )
        ON CONFLICT (canonical_url) DO UPDATE SET
            company_name = EXCLUDED.company_name,
            normalized_company = EXCLUDED.normalized_company,
            role_title = EXCLUDED.role_title,
            opportunity_type = EXCLUDED.opportunity_type,
            employer_type = COALESCE(NULLIF(EXCLUDED.employer_type, 'enterprise'), opportunities.employer_type),
            category = EXCLUDED.category,
            location = COALESCE(EXCLUDED.location, opportunities.location),
            work_arrangement = CASE WHEN EXCLUDED.work_arrangement != 'unknown' THEN EXCLUDED.work_arrangement ELSE opportunities.work_arrangement END,
            country = EXCLUDED.country,
            is_india_eligible = EXCLUDED.is_india_eligible,
            compensation = COALESCE(EXCLUDED.compensation, opportunities.compensation),
            duration = COALESCE(EXCLUDED.duration, opportunities.duration),
            official_application_url = COALESCE(EXCLUDED.official_application_url, opportunities.official_application_url),
            current_status = CASE
                WHEN opportunities.current_status IN ('CLOSED_CONFIRMED', 'CANCELLED_CONFIRMED') THEN
                    CASE WHEN EXCLUDED.current_status IN ('CLOSED_CONFIRMED', 'CANCELLED_CONFIRMED') THEN EXCLUDED.current_status ELSE opportunities.current_status END
                WHEN opportunities.current_status = 'OPEN_CONFIRMED' AND EXCLUDED.current_status IN ('DISCOVERED', 'NEEDS_VERIFICATION') THEN opportunities.current_status
                WHEN opportunities.current_status = 'OPEN_CONFIRMED' AND EXCLUDED.current_status IN ('UPCOMING_CONFIRMED','ANNOUNCED') THEN opportunities.current_status
                WHEN opportunities.current_status = 'UPCOMING_CONFIRMED' AND EXCLUDED.current_status IN ('DISCOVERED', 'NEEDS_VERIFICATION') THEN opportunities.current_status
                ELSE EXCLUDED.current_status
            END,
            confirmed_open_date = COALESCE(EXCLUDED.confirmed_open_date, opportunities.confirmed_open_date),
            confirmed_close_date = COALESCE(EXCLUDED.confirmed_close_date, opportunities.confirmed_close_date),
            description = COALESCE(EXCLUDED.description, opportunities.description),
            last_verified_at = COALESCE(EXCLUDED.last_verified_at, opportunities.last_verified_at),
            verification_evidence = CASE
                WHEN (opportunities.employer_identity_verified OR opportunities.official_source_confirmed)
                     AND NOT (EXCLUDED.employer_identity_verified OR EXCLUDED.official_source_confirmed)
                     THEN COALESCE(opportunities.verification_evidence, EXCLUDED.verification_evidence)
                ELSE COALESCE(EXCLUDED.verification_evidence, opportunities.verification_evidence)
            END,
            employer_identity_verified = EXCLUDED.employer_identity_verified OR opportunities.employer_identity_verified,
            official_source_confirmed = EXCLUDED.official_source_confirmed OR opportunities.official_source_confirmed,
            application_url_checked = EXCLUDED.application_url_checked OR opportunities.application_url_checked,
            posted_at = COALESCE(EXCLUDED.posted_at, opportunities.posted_at),
            posted_at_precision = COALESCE(EXCLUDED.posted_at_precision, opportunities.posted_at_precision),
            updated_at = now()
        RETURNING id;
        """
        row = await conn.fetchrow(
            insert_q,
            company_name.strip(),
            norm_co,
            role_title.strip(),
            opportunity_type,
            employer_type,
            category,
            location,
            work_arrangement,
            country,
            is_india_eligible,
            compensation,
            duration,
            official_application_url,
            canonical_url,
            current_status,
            confirmed_open_date,
            confirmed_close_date,
            description,
            last_verified_at,
            verification_evidence,
            employer_identity_verified,
            official_source_confirmed,
            application_url_checked,
            posted_at,
            eff_posted_precision,
        )
        return row["id"]


async def upsert_opportunity_requirements(opp_id: int, reqs: Dict[str, Any]) -> None:
    pool = await get_pool()
    if not pool:
        if opp_id in _in_memory_opportunities:
            _in_memory_opportunities[opp_id]["requirements"] = reqs
        return

    query = """
    INSERT INTO opportunity_requirements (
        opportunity_id, eligible_degree_types, eligible_academic_years, eligible_graduation_years,
        eligible_countries, work_auth_required, sponsorship_available, required_skills,
        preferred_skills, min_gpa, gpa_scale, no_active_backlogs, has_conflicting_requirements,
        other_mandatory_requirements, unknown_requirements, last_updated_at
    ) VALUES (
        $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, now()
    )
    ON CONFLICT (opportunity_id) DO UPDATE SET
        eligible_degree_types = EXCLUDED.eligible_degree_types,
        eligible_academic_years = EXCLUDED.eligible_academic_years,
        eligible_graduation_years = EXCLUDED.eligible_graduation_years,
        eligible_countries = EXCLUDED.eligible_countries,
        work_auth_required = EXCLUDED.work_auth_required,
        sponsorship_available = EXCLUDED.sponsorship_available,
        required_skills = EXCLUDED.required_skills,
        preferred_skills = EXCLUDED.preferred_skills,
        min_gpa = EXCLUDED.min_gpa,
        gpa_scale = EXCLUDED.gpa_scale,
        no_active_backlogs = EXCLUDED.no_active_backlogs,
        has_conflicting_requirements = EXCLUDED.has_conflicting_requirements,
        other_mandatory_requirements = EXCLUDED.other_mandatory_requirements,
        unknown_requirements = EXCLUDED.unknown_requirements,
        last_updated_at = now();
    """
    async with pool.acquire() as conn:
        await conn.execute(
            query,
            opp_id,
            reqs.get("eligible_degree_types") or [],
            reqs.get("eligible_academic_years") or [],
            reqs.get("eligible_graduation_years") or [],
            reqs.get("eligible_countries") or [],
            reqs.get("work_auth_required"),
            reqs.get("sponsorship_available"),
            reqs.get("required_skills") or [],
            reqs.get("preferred_skills") or [],
            reqs.get("min_gpa"),
            reqs.get("gpa_scale", 10.0),
            bool(reqs.get("no_active_backlogs", False)),
            bool(reqs.get("has_conflicting_requirements", False)),
            reqs.get("other_mandatory_requirements"),
            reqs.get("unknown_requirements") or [],
        )


async def upsert_opportunity_cycle(
    opportunity_id: int,
    cycle_year: int,
    observed_open_date: Optional[date] = None,
    observed_close_date: Optional[date] = None,
    observation_type: str = "confirmed",
    notes: Optional[str] = None,
) -> None:
    pool = await get_pool()
    if not pool:
        if opportunity_id in _in_memory_opportunities:
            _in_memory_opportunities[opportunity_id]["cycles"].append({
                "cycle_year": cycle_year,
                "observed_open_date": observed_open_date,
                "observed_close_date": observed_close_date,
                "observation_type": observation_type,
                "notes": notes,
            })
        return

    query = """
    INSERT INTO opportunity_cycles (
        opportunity_id, cycle_year, observed_open_date, observed_close_date,
        date_precision, verification_status, observation_type, notes, created_at
    ) VALUES (
        $1, $2, $3, $4, 'day', 'verified', $5, $6, now()
    )
    ON CONFLICT (opportunity_id, cycle_year) DO UPDATE SET
        observed_open_date = COALESCE(EXCLUDED.observed_open_date, opportunity_cycles.observed_open_date),
        observed_close_date = COALESCE(EXCLUDED.observed_close_date, opportunity_cycles.observed_close_date),
        observation_type = EXCLUDED.observation_type,
        notes = COALESCE(EXCLUDED.notes, opportunity_cycles.notes);
    """
    async with pool.acquire() as conn:
        await conn.execute(query, opportunity_id, cycle_year, observed_open_date, observed_close_date, observation_type, notes)


async def add_opportunity_source(
    opportunity_id: int,
    source_name: str,
    source_type: str,
    source_url: str,
    source_authority: str = "tier_2",
    verification_result: Optional[str] = None,
) -> int:
    pool = await get_pool()
    if not pool:
        if opportunity_id in _in_memory_opportunities:
            _in_memory_opportunities[opportunity_id].setdefault("sources", []).append({
                "id": len(_in_memory_opportunities[opportunity_id].get("sources", [])) + 1,
                "source_name": source_name,
                "source_type": source_type,
                "source_url": source_url,
                "source_authority": source_authority,
                "verification_result": verification_result,
            })
        return 1

    query = """
    INSERT INTO opportunity_sources (
        opportunity_id, source_name, source_type, source_url, source_authority,
        discovered_at, last_checked_at, verification_result
    ) VALUES ($1, $2, $3, $4, $5, now(), now(), $6)
    RETURNING id;
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, opportunity_id, source_name, source_type, source_url, source_authority, verification_result)
        return row["id"]


async def get_all_opportunities(
    user_id: Optional[str] = None,
    status: Optional[str] = None,
    category: Optional[str] = None,
    employer_type: Optional[str] = None,
    work_arrangement: Optional[str] = None,
    country: Optional[str] = None,
    search: Optional[str] = None,
    india_only: bool = False,
    verified_only: bool = False,
    saved_only: bool = False,
    applied_only: bool = False,
    recent_24h: bool = False,
    page: int = 1,
    page_size: int = 25,
    statuses: Optional[Sequence[str]] = None,
) -> Tuple[List[OpportunityOut], int]:
    pool = await get_pool()
    today = date.today()
    if not pool:
        items = list(_in_memory_opportunities.values())
        if status:
            items = [i for i in items if i.get("current_status") == status]
            if status == "OPEN_CONFIRMED":
                items = [i for i in items if not i.get("confirmed_close_date") or i.get("confirmed_close_date") >= today]
        if statuses:
            items = [
                i for i in items
                if i.get("current_status") in statuses
                and (not i.get("confirmed_close_date") or i.get("confirmed_close_date") >= today)
            ]
        if verified_only:
            items = [
                i for i in items
                if i.get("current_status") == "OPEN_CONFIRMED"
                and (not i.get("confirmed_close_date") or i.get("confirmed_close_date") >= today)
            ]
        if category:
            items = [i for i in items if i.get("category") == category]
        if employer_type:
            items = [i for i in items if i.get("employer_type") == employer_type]
        if work_arrangement:
            items = [i for i in items if (i.get("work_arrangement") or "").lower() == work_arrangement.lower()]
        if country:
            items = [i for i in items if (i.get("country") or "").lower() == country.lower()]
        if india_only:
            items = [i for i in items if i.get("is_india_eligible") is True]
        if search:
            q = search.strip().lower()
            items = [i for i in items if q in i.get("company_name", "").lower() or q in i.get("role_title", "").lower()]
        if recent_24h:
            now_utc = datetime.now(timezone.utc)
            filtered_24h = []
            for i in items:
                p_at = i.get("posted_at")
                p_prec = (i.get("posted_at_precision") or "").strip().lower()
                if p_at and p_prec in ("exact", "exact_timestamp", "date_only"):
                    if isinstance(p_at, str):
                        try:
                            p_at = datetime.fromisoformat(p_at)
                        except Exception:
                            continue
                    if p_at.tzinfo is None:
                        p_at = p_at.replace(tzinfo=timezone.utc)
                    age = now_utc - p_at
                    if p_prec == "date_only":
                        # Calendar date only: accept today and yesterday (UTC)
                        if age.total_seconds() >= 0 and p_at.date() >= now_utc.date() - timedelta(days=1):
                            filtered_24h.append(i)
                    elif 0 <= age.total_seconds() <= 86400:
                        filtered_24h.append(i)
            items = filtered_24h

        out_models = []
        for i in items:
            opp_copy = dict(i)
            if user_id:
                user_state = _in_memory_user_opps.get(f"{user_id}:{i['id']}", {})
                opp_copy["is_saved"] = bool(user_state.get("is_saved", False))
                opp_copy["application_status"] = user_state.get("application_status")
                opp_copy["private_notes"] = user_state.get("private_notes")
            if saved_only and not opp_copy.get("is_saved"):
                continue
            if applied_only and not opp_copy.get("application_status"):
                continue
            out_models.append(
                _parse_row_to_opportunity(opp_copy, opp_copy.get("sources", []), opp_copy.get("cycles", []))
            )
        total = len(out_models)
        offset = (page - 1) * page_size
        return out_models[offset : offset + page_size], total

    conditions = ["1=1"]
    args: List[Any] = [user_id or "default_user"]

    if status:
        args.append(status)
        conditions.append(f"o.current_status = ${len(args)}")
        if status == "OPEN_CONFIRMED":
            conditions.append("(o.confirmed_close_date IS NULL OR o.confirmed_close_date >= CURRENT_DATE)")
    if statuses:
        args.append(list(statuses))
        conditions.append(f"o.current_status = ANY(${len(args)}::text[])")
        conditions.append("(o.confirmed_close_date IS NULL OR o.confirmed_close_date >= CURRENT_DATE)")
    if verified_only:
        conditions.append("o.current_status = 'OPEN_CONFIRMED'")
        conditions.append("(o.confirmed_close_date IS NULL OR o.confirmed_close_date >= CURRENT_DATE)")
    if category:
        args.append(category)
        conditions.append(f"o.category = ${len(args)}")
    if employer_type:
        args.append(employer_type)
        conditions.append(f"o.employer_type = ${len(args)}")
    if work_arrangement:
        args.append(work_arrangement)
        conditions.append(f"o.work_arrangement = ${len(args)}")
    if country:
        args.append(country)
        conditions.append(f"LOWER(o.country) = LOWER(${len(args)})")
    if india_only:
        conditions.append("o.is_india_eligible IS TRUE")
    if saved_only:
        conditions.append("uo.is_saved IS TRUE")
    if applied_only:
        conditions.append("(uo.application_status IS NOT NULL AND uo.application_status <> '')")
    if search:
        args.append(f"%{search.strip().lower()}%")
        conditions.append(f"(LOWER(o.company_name) LIKE ${len(args)} OR LOWER(o.role_title) LIKE ${len(args)})")
    if recent_24h:
        conditions.append(
            "(o.posted_at IS NOT NULL AND o.posted_at <= now() AND ("
            "(LOWER(o.posted_at_precision) IN ('exact', 'exact_timestamp') AND o.posted_at >= now() - INTERVAL '24 hours')"
            " OR (LOWER(o.posted_at_precision) = 'date_only' AND o.posted_at >= (now() AT TIME ZONE 'UTC')::date - 1)"
            "))"
        )

    where_sql = " AND ".join(conditions)

    count_sql = f"""
    SELECT COUNT(*) FROM opportunities o
    LEFT JOIN user_opportunities uo ON o.id = uo.opportunity_id AND uo.user_id = $1
    WHERE {where_sql}
    """  # nosec B608
    offset = (page - 1) * page_size
    args.extend([page_size, offset])

    data_sql = f"""
    SELECT o.*,
           uo.is_saved, uo.is_dismissed, uo.application_status, uo.application_date,
           uo.personal_deadline, uo.private_notes,
           ca.id AS career_application_id, ca.status AS career_application_status,
           ca.opportunity_id AS career_application_opportunity_id,
           r.eligible_degree_types, r.eligible_academic_years, r.eligible_graduation_years,
           r.eligible_countries, r.work_auth_required, r.sponsorship_available, r.required_skills,
           r.preferred_skills, r.gpa_scale, r.no_active_backlogs, r.has_conflicting_requirements,
           r.min_gpa, r.other_mandatory_requirements, r.unknown_requirements
    FROM opportunities o
    LEFT JOIN user_opportunities uo ON o.id = uo.opportunity_id AND uo.user_id = $1
    LEFT JOIN career_applications ca ON o.id = ca.opportunity_id AND ca.user_id = $1
    LEFT JOIN opportunity_requirements r ON o.id = r.opportunity_id
    WHERE {where_sql}
    ORDER BY
        CASE o.current_status
            WHEN 'OPEN_CONFIRMED' THEN 1
            WHEN 'UPCOMING_CONFIRMED' THEN 2
            WHEN 'ANNOUNCED' THEN 3
            ELSE 4
        END ASC,
        o.confirmed_close_date ASC NULLS LAST,
        o.id DESC
    LIMIT ${len(args)-1} OFFSET ${len(args)};
    """  # nosec B608

    async with pool.acquire() as conn:
        total = await conn.fetchval(count_sql, *args[:-2]) or 0
        rows = await conn.fetch(data_sql, *args)

        opp_ids = [r["id"] for r in rows]
        sources_map: Dict[int, list] = {}
        cycles_map: Dict[int, list] = {}

        if opp_ids:
            all_srcs = await conn.fetch("SELECT * FROM opportunity_sources WHERE opportunity_id = ANY($1::int[])", opp_ids)
            for s in all_srcs:
                sources_map.setdefault(s["opportunity_id"], []).append(dict(s))

            all_cycles = await conn.fetch("SELECT * FROM opportunity_cycles WHERE opportunity_id = ANY($1::int[]) ORDER BY cycle_year ASC", opp_ids)
            for c in all_cycles:
                cycles_map.setdefault(c["opportunity_id"], []).append(dict(c))

        results: List[OpportunityOut] = [
            _parse_row_to_opportunity(dict(r), sources_map.get(r["id"], []), cycles_map.get(r["id"], []))
            for r in rows
        ]

        return results, total


async def get_opportunity_by_id(opportunity_id: int, user_id: Optional[str] = None) -> Optional[OpportunityOut]:
    pool = await get_pool()
    if not pool:
        opp = _in_memory_opportunities.get(opportunity_id)
        if opp:
            opp_copy = dict(opp)
            if user_id:
                user_state = _in_memory_user_opps.get(f"{user_id}:{opportunity_id}", {})
                opp_copy["is_saved"] = bool(user_state.get("is_saved", False))
                opp_copy["application_status"] = user_state.get("application_status")
                opp_copy["private_notes"] = user_state.get("private_notes")
            return _parse_row_to_opportunity(opp_copy, opp_copy.get("sources", []), opp_copy.get("cycles", []))
        return None

    query = """
    SELECT o.*,
           uo.is_saved, uo.is_dismissed, uo.application_status, uo.application_date,
           uo.personal_deadline, uo.private_notes,
           ca.id AS career_application_id, ca.status AS career_application_status,
           ca.opportunity_id AS career_application_opportunity_id,
           r.eligible_degree_types, r.eligible_academic_years, r.eligible_graduation_years,
           r.eligible_countries, r.work_auth_required, r.sponsorship_available, r.required_skills,
           r.preferred_skills, r.gpa_scale, r.no_active_backlogs, r.has_conflicting_requirements,
           r.min_gpa, r.other_mandatory_requirements, r.unknown_requirements
    FROM opportunities o
    LEFT JOIN user_opportunities uo ON o.id = uo.opportunity_id AND uo.user_id = $2
    LEFT JOIN career_applications ca ON o.id = ca.opportunity_id AND ca.user_id = $2
    LEFT JOIN opportunity_requirements r ON o.id = r.opportunity_id
    WHERE o.id = $1
    """
    async with pool.acquire() as conn:
        row = await conn.fetchrow(query, opportunity_id, user_id or "default_user")
        if not row:
            return None
        src_rows = await conn.fetch("SELECT * FROM opportunity_sources WHERE opportunity_id = $1", opportunity_id)
        cycle_rows = await conn.fetch("SELECT * FROM opportunity_cycles WHERE opportunity_id = $1 ORDER BY cycle_year ASC", opportunity_id)
        return _parse_row_to_opportunity(dict(row), [dict(s) for s in src_rows], [dict(c) for c in cycle_rows])


async def update_opportunity_status(opportunity_id: int, new_status: str, verified_at: datetime) -> None:
    pool = await get_pool()
    if not pool:
        if opportunity_id in _in_memory_opportunities:
            _in_memory_opportunities[opportunity_id]["current_status"] = new_status
            _in_memory_opportunities[opportunity_id]["last_verified_at"] = verified_at
        return

    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE opportunities SET current_status = $1, last_verified_at = $2, updated_at = now() WHERE id = $3",
            new_status, verified_at, opportunity_id,
        )


async def update_opportunity_verification(
    opportunity_id: int,
    current_status: str,
    verification_evidence: Optional[str],
    last_verified_at: datetime,
) -> None:
    """Update status, verification evidence, and verification timestamp for an opportunity."""
    pool = await get_pool()
    if last_verified_at is None:
        eff_dt = datetime.now(timezone.utc)
    elif isinstance(last_verified_at, str):
        eff_dt = datetime.fromisoformat(last_verified_at.replace("Z", "+00:00"))
        if eff_dt.tzinfo is None:
            eff_dt = eff_dt.replace(tzinfo=timezone.utc)
    elif isinstance(last_verified_at, date) and not isinstance(last_verified_at, datetime):
        eff_dt = datetime.combine(last_verified_at, datetime.min.time(), tzinfo=timezone.utc)
    elif isinstance(last_verified_at, datetime) and last_verified_at.tzinfo is None:
        eff_dt = last_verified_at.replace(tzinfo=timezone.utc)
    else:
        eff_dt = last_verified_at

    if not pool:
        target = _in_memory_opportunities.get(opportunity_id)
        if target is None and isinstance(opportunity_id, str) and opportunity_id.isdigit():
            target = _in_memory_opportunities.get(int(opportunity_id))
        elif target is None:
            for k, v in _in_memory_opportunities.items():
                if str(k) == str(opportunity_id):
                    target = v
                    break
        if target is not None:
            target["current_status"] = current_status
            target["verification_evidence"] = verification_evidence
            target["last_verified_at"] = eff_dt
            target["application_url_checked"] = True
            target["updated_at"] = datetime.now(timezone.utc)
        return

    async with pool.acquire() as conn:
        opp_id = int(opportunity_id) if isinstance(opportunity_id, str) and opportunity_id.isdigit() else opportunity_id
        await conn.execute(
            """
            UPDATE opportunities
            SET current_status = $1,
                verification_evidence = $2,
                last_verified_at = $3,
                application_url_checked = TRUE,
                updated_at = now()
            WHERE id = $4
            """,
            current_status,
            verification_evidence,
            eff_dt,
            opp_id,
        )


async def add_status_history(
    opportunity_id: int,
    prev_status: str,
    new_status: str,
    evidence_source: str,
    reason: str,
) -> None:
    pool = await get_pool()
    if not pool:
        return
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO opportunity_status_history (
                opportunity_id, previous_status, new_status, evidence_source, reason_for_change, observed_at
            ) VALUES ($1, $2, $3, $4, $5, now());
            """,
            opportunity_id, prev_status, new_status, evidence_source, reason,
        )


def derive_profile_from_master_resume(content: Any) -> Optional[UserOpportunityProfileIn]:
    """Extracts candidate profile directly from ResumeContent maintained by Resume Studio."""
    if not content:
        return None

    if isinstance(content, dict):
        if "content" in content and isinstance(content["content"], (dict, object)):
            content = content["content"]
        if isinstance(content, dict):
            edu_list = content.get("education", []) or []
            skills = list(content.get("skills", []) or [])
            location = str(content.get("location", "") or "").strip()
        else:
            edu_list = getattr(content, "education", []) or []
            skills = list(getattr(content, "skills", []) or [])
            location = str(getattr(content, "location", "") or "").strip()
    else:
        edu_list = getattr(content, "education", []) or []
        skills = list(getattr(content, "skills", []) or [])
        location = str(getattr(content, "location", "") or "").strip()

    # If no education and no skills -> candidate profile has not been configured in Resume Studio
    if not edu_list and not skills:
        return None

    from backend.services.career_profile_derive import pick_education

    first_edu = pick_education(list(edu_list))
    grade_str = ""
    if isinstance(first_edu, dict):
        degree = first_edu.get("degree")
        specialization = first_edu.get("field_of_study")
        university = first_edu.get("institution")
        grad_year = first_edu.get("end_year")
        if first_edu.get("cgpa_or_grade"):
            grade_str = str(first_edu.get("cgpa_or_grade")).strip()
    elif first_edu:
        degree = getattr(first_edu, "degree", None)
        specialization = getattr(first_edu, "field_of_study", None)
        university = getattr(first_edu, "institution", None)
        grad_year = getattr(first_edu, "end_year", None)
        if getattr(first_edu, "cgpa_or_grade", None):
            grade_str = str(first_edu.cgpa_or_grade).strip()
    else:
        degree = specialization = university = grad_year = None

    cgpa, parsed_scale = parse_grade(grade_str)
    country = derive_country(location)
    from backend.services.career_profile_derive import resume_facts

    stated_month = resume_facts(content).get("grad_month")
    if isinstance(degree, str):
        from backend.services.education_normalize import split_degree_and_branch

        degree, specialization = split_degree_and_branch(degree, specialization if isinstance(specialization, str) else None)
    # No month is invented: June is assumed only when a graduation year is known and no month is stated.
    grad_month = stated_month or (6 if grad_year else None)

    try:
        return UserOpportunityProfileIn(
            degree=degree,
            degree_specialization=specialization,
            university=university,
            academic_year=None,
            grad_month=grad_month,
            grad_year=grad_year,
            cgpa=cgpa,
            cgpa_scale=parsed_scale if cgpa is not None else 10.0,
            active_backlogs=None,
            country_of_study=country,
            country_of_residence=country,
            skills=skills,
        )
    except ValidationError as exc:
        logger.warning("Resume-derived radar profile rejected (%s); dropping grade and year facts", exc.error_count())
        return UserOpportunityProfileIn(
            degree=degree if isinstance(degree, str) else None,
            degree_specialization=specialization if isinstance(specialization, str) else None,
            university=university if isinstance(university, str) else None,
            grad_month=None,
            country_of_study=country,
            country_of_residence=country,
            skills=[s for s in skills if isinstance(s, str)],
        )


async def sync_candidate_profile_from_master(user_id: str, content: Any) -> None:
    """Synchronizes candidate profile updates from Resume Studio into radar storage."""
    try:
        derived = derive_profile_from_master_resume(content)
    except Exception as exc:
        logger.warning("Could not derive radar profile from master resume: %s", type(exc).__name__)
        return
    if not derived:
        return
    existing = await get_user_opportunity_profile(user_id)
    if existing:
        if derived.degree:
            existing.degree = derived.degree
        if derived.university:
            existing.university = derived.university
        if derived.degree_specialization:
            existing.degree_specialization = derived.degree_specialization
        if derived.grad_year:
            existing.grad_year = derived.grad_year
        if derived.grad_month and existing.grad_month is None:
            existing.grad_month = derived.grad_month
        if derived.skills:
            existing.skills = derived.skills
        if derived.cgpa is not None:
            existing.cgpa = derived.cgpa
            existing.cgpa_scale = derived.cgpa_scale
        await upsert_user_opportunity_profile(user_id, existing)
    else:
        await upsert_user_opportunity_profile(user_id, derived)


async def get_user_opportunity_profile(user_id: str) -> Optional[UserOpportunityProfileIn]:
    profile, _master = await get_user_opportunity_profile_and_master(user_id)
    return profile


async def get_user_opportunity_profile_and_master(user_id: str) -> Tuple[Optional[UserOpportunityProfileIn], Any]:
    """Same as get_user_opportunity_profile, but also returns the master resume it read (or None),
    so a caller that needs both does a single resume read."""
    pool = await get_pool()
    existing_profile = None

    if not pool:
        data = _in_memory_user_profiles.get(user_id)
        if data:
            existing_profile = UserOpportunityProfileIn(**data)
    else:
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM user_opportunity_profiles WHERE user_id = $1", user_id)
            if row:
                existing_profile = UserOpportunityProfileIn(
                    degree=row["degree"],
                    degree_specialization=row["degree_specialization"],
                    university=row["university"],
                    academic_year=row["academic_year"],
                    grad_month=row["grad_month"],
                    grad_year=row["grad_year"],
                    cgpa=float(row["cgpa"]) if row.get("cgpa") is not None else None,
                    cgpa_scale=float(row["cgpa_scale"]) if row.get("cgpa_scale") is not None else 10.0,
                    active_backlogs=row.get("active_backlogs"),
                    work_authorization=row.get("work_authorization") or None,
                    requires_sponsorship=bool(row.get("requires_sponsorship", False)),
                    country_of_study=row["country_of_study"],
                    country_of_residence=row["country_of_residence"],
                    preferred_locations=row["preferred_locations"] or ["India", "Remote"],
                    preferred_work_arrangements=row["preferred_work_arrangements"] or [],
                    preferred_roles=row["preferred_roles"] or [],
                    skills=row["skills"] or [],
                    min_compensation=row["min_compensation"],
                    resume_url=row["resume_url"],
                )

    # Bridge with Resume Studio: Check candidate's master resume
    try:
        from backend.memory.career import get_master_resume
        master = await get_master_resume(user_id)
    except Exception:
        master = None

    if master and master.content:
        try:
            derived = derive_profile_from_master_resume(master.content)
        except Exception as exc:  # a malformed resume must never break every radar endpoint
            logger.warning("Could not derive radar profile from master resume: %s", type(exc).__name__)
            derived = None
        if derived:
            if not existing_profile:
                return derived, master
            if not existing_profile.degree and derived.degree:
                existing_profile.degree = derived.degree
            if not existing_profile.university and derived.university:
                existing_profile.university = derived.university
            if not existing_profile.degree_specialization and derived.degree_specialization:
                existing_profile.degree_specialization = derived.degree_specialization
            if not existing_profile.grad_year and derived.grad_year:
                existing_profile.grad_year = derived.grad_year
            if not existing_profile.skills and derived.skills:
                existing_profile.skills = derived.skills
            if existing_profile.cgpa is None and derived.cgpa is not None:
                existing_profile.cgpa = derived.cgpa
                existing_profile.cgpa_scale = derived.cgpa_scale
            return existing_profile, master

    return existing_profile, master


async def upsert_user_opportunity_profile(user_id: str, p: UserOpportunityProfileIn) -> None:
    # Backend Validation: Ensure profile constraints are met to prevent eligibility engine drift
    if p.academic_year is not None and not (1 <= p.academic_year <= 5):
        raise ValueError(f"Academic year must be between 1 and 5 (received {p.academic_year})")
    if p.grad_year is not None and not (2024 <= p.grad_year <= 2035):
        raise ValueError(f"Graduation year must be between 2024 and 2035 (received {p.grad_year})")

    pool = await get_pool()
    if not pool:
        _in_memory_user_profiles[user_id] = p.model_dump()
        return

    query = """
    INSERT INTO user_opportunity_profiles (
        user_id, degree, degree_specialization, university, academic_year, grad_month, grad_year,
        cgpa, cgpa_scale, active_backlogs, work_authorization, requires_sponsorship,
        country_of_study, country_of_residence, preferred_locations, preferred_work_arrangements,
        preferred_roles, skills, min_compensation, resume_url, created_at, updated_at
    ) VALUES (
        $1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, $17, $18, $19, $20, now(), now()
    )
    ON CONFLICT (user_id) DO UPDATE SET
        degree = EXCLUDED.degree,
        degree_specialization = EXCLUDED.degree_specialization,
        university = EXCLUDED.university,
        academic_year = EXCLUDED.academic_year,
        grad_month = EXCLUDED.grad_month,
        grad_year = EXCLUDED.grad_year,
        cgpa = EXCLUDED.cgpa,
        cgpa_scale = EXCLUDED.cgpa_scale,
        active_backlogs = EXCLUDED.active_backlogs,
        work_authorization = EXCLUDED.work_authorization,
        requires_sponsorship = EXCLUDED.requires_sponsorship,
        country_of_study = EXCLUDED.country_of_study,
        country_of_residence = EXCLUDED.country_of_residence,
        preferred_locations = EXCLUDED.preferred_locations,
        preferred_work_arrangements = EXCLUDED.preferred_work_arrangements,
        preferred_roles = EXCLUDED.preferred_roles,
        skills = EXCLUDED.skills,
        min_compensation = EXCLUDED.min_compensation,
        resume_url = EXCLUDED.resume_url,
        updated_at = now();
    """
    async with pool.acquire() as conn:
        await conn.execute(
            query,
            user_id,
            p.degree,
            p.degree_specialization,
            p.university,
            p.academic_year,
            p.grad_month,
            p.grad_year,
            p.cgpa,
            p.cgpa_scale,
            p.active_backlogs,
            p.work_authorization,
            p.requires_sponsorship,
            p.country_of_study,
            p.country_of_residence,
            p.preferred_locations,
            p.preferred_work_arrangements,
            p.preferred_roles,
            p.skills,
            p.min_compensation,
            p.resume_url,
        )


async def upsert_user_saved_opportunity(user_id: str, opportunity_id: int, is_saved: bool = True) -> None:
    pool = await get_pool()
    if not pool:
        key = f"{user_id}:{opportunity_id}"
        if key not in _in_memory_user_opps:
            _in_memory_user_opps[key] = {}
        _in_memory_user_opps[key]["is_saved"] = is_saved
        return

    query = """
    INSERT INTO user_opportunities (user_id, opportunity_id, is_saved, created_at, updated_at)
    VALUES ($1, $2, $3, now(), now())
    ON CONFLICT (user_id, opportunity_id) DO UPDATE SET is_saved = EXCLUDED.is_saved, updated_at = now();
    """
    async with pool.acquire() as conn:
        await conn.execute(query, user_id, opportunity_id, is_saved)


async def delete_user_saved_opportunity(user_id: str, opportunity_id: int) -> None:
    await upsert_user_saved_opportunity(user_id, opportunity_id, is_saved=False)


async def _get_all_user_opportunities(user_id: str, **filters: bool) -> List[OpportunityOut]:
    """Page through every row matching the SQL-side user filters (no truncation)."""
    page_size = 100
    collected: List[OpportunityOut] = []
    page = 1
    while True:
        opps, total = await get_all_opportunities(user_id=user_id, page=page, page_size=page_size, **filters)
        collected.extend(opps)
        if not opps or len(collected) >= total or len(opps) < page_size:
            return collected
        page += 1


RECOMMENDABLE_STATUSES = (
    OpportunityStatus.OPEN_CONFIRMED,
    OpportunityStatus.UPCOMING_CONFIRMED,
    OpportunityStatus.ANNOUNCED,
)
OPENING_SOON_STATUSES = (OpportunityStatus.UPCOMING_CONFIRMED, OpportunityStatus.ANNOUNCED)


async def get_recommendation_candidates(
    user_id: str,
    employer_type: Optional[str] = None,
    india_only: bool = True,
) -> List[OpportunityOut]:
    """Every listing the Recommended list and the ELIGIBLE MATCHES stat may draw from (one shared filter set)."""
    candidates = await _get_all_user_opportunities(
        user_id,
        statuses=RECOMMENDABLE_STATUSES,
        employer_type=employer_type,
        india_only=india_only,
    )
    today = date.today()
    return [c for c in candidates if not (c.confirmed_close_date and c.confirmed_close_date < today)]


async def get_user_saved_opportunities(user_id: str) -> List[OpportunityOut]:
    return await _get_all_user_opportunities(user_id, saved_only=True)


async def upsert_user_application_status(
    user_id: str,
    opportunity_id: int,
    status: str,
    app_date: Optional[date] = None,
    personal_deadline: Optional[date] = None,
    notes: Optional[str] = None,
) -> None:
    pool = await get_pool()
    if not pool:
        key = f"{user_id}:{opportunity_id}"
        if key not in _in_memory_user_opps:
            _in_memory_user_opps[key] = {}
        _in_memory_user_opps[key].update({
            "application_status": status,
            "application_date": app_date,
            "personal_deadline": personal_deadline,
            "private_notes": notes,
        })
        return

    query = """
    INSERT INTO user_opportunities (
        user_id, opportunity_id, application_status, application_date, personal_deadline, private_notes, created_at, updated_at
    ) VALUES ($1, $2, $3, $4, $5, $6, now(), now())
    ON CONFLICT (user_id, opportunity_id) DO UPDATE SET
        application_status = EXCLUDED.application_status,
        application_date = COALESCE(EXCLUDED.application_date, user_opportunities.application_date),
        personal_deadline = COALESCE(EXCLUDED.personal_deadline, user_opportunities.personal_deadline),
        private_notes = COALESCE(EXCLUDED.private_notes, user_opportunities.private_notes),
        updated_at = now();
    """
    async with pool.acquire() as conn:
        await conn.execute(query, user_id, opportunity_id, status, app_date, personal_deadline, notes)


async def get_user_application_tracking(user_id: str) -> List[OpportunityOut]:
    return await _get_all_user_opportunities(user_id, applied_only=True)


def compute_is_verified_within_24h(
    posted_at: Optional[Any],
    precision: Optional[str] = None,
    now_utc: Optional[datetime] = None,
) -> bool:
    if not posted_at or (precision or "").strip().lower() not in ("exact", "exact_timestamp"):
        return False
    if isinstance(posted_at, str):
        try:
            posted_at = datetime.fromisoformat(posted_at)
        except Exception:
            return False
    now = now_utc or datetime.now(timezone.utc)
    if posted_at.tzinfo is None:
        posted_at = posted_at.replace(tzinfo=timezone.utc)
    age = now - posted_at
    return 0 <= age.total_seconds() <= 86400


def _enrich_opportunity(opp: OpportunityOut, profile: Optional[UserOpportunityProfileIn]) -> OpportunityOut:
    """Enriches an opportunity with predictive cycle estimates and personal eligibility."""
    if opp.compensation and any(k in str(opp.compensation).lower() for k in ("nan", "null", "undefined")):
        opp.compensation = None
    if opp.location and str(opp.location).lower() in ("nan", "null", "undefined", "none"):
        opp.location = None
    if opp.description and str(opp.description).lower() in ("nan", "null", "undefined", "none"):
        opp.description = None

    today = datetime.now(timezone.utc).date()
    if opp.confirmed_close_date and opp.confirmed_close_date < today:
        if opp.current_status in (
            OpportunityStatus.OPEN_CONFIRMED,
            OpportunityStatus.UPCOMING_CONFIRMED,
            OpportunityStatus.ANNOUNCED,
            OpportunityStatus.DISCOVERED,
            OpportunityStatus.NEEDS_VERIFICATION,
        ):
            opp.current_status = OpportunityStatus.CLOSED_CONFIRMED
            if not opp.verification_evidence or "closed" not in opp.verification_evidence.lower():
                opp.verification_evidence = f"Application deadline closed on {opp.confirmed_close_date.isoformat()}."

    from backend.services.radar_prediction import estimate_recruitment_cycle
    opp.prediction = estimate_recruitment_cycle(opp.cycles)

    from backend.services.radar_eligibility import evaluate_eligibility
    cls, explanation, reasons = evaluate_eligibility(opp, profile)
    from backend.services.radar_quality import apply_role_relevance
    cls, explanation = apply_role_relevance(cls, explanation, opp.role_title or "", profile)
    opp.eligibility_classification = cls
    opp.eligibility_explanation = explanation
    opp.eligibility_reasons = reasons
    opp.is_verified_within_24h = compute_is_verified_within_24h(opp.posted_at, opp.posted_at_precision)
    return opp


async def list_open_opportunities(
    user_id: str,
    category: Optional[str] = None,
    employer_type: Optional[str] = None,
    work_arrangement: Optional[str] = None,
    india_only: bool = True,
    limit: Optional[int] = None,
    profile: Optional[UserOpportunityProfileIn] = None,
    offset: int = 0,
) -> List[OpportunityOut]:
    """Return strictly verified open opportunities matching the /opportunities/open route.

    ``offset`` skips rows of the filtered, ranked list (stable order), then ``limit`` truncates.
    """
    from backend.services.radar_quality import refine_listings, profile_country_of, recommendation_rank_key
    from backend.models_radar import EligibilityClassification

    if profile is None:
        profile = await get_user_opportunity_profile(user_id)

    raw_items, _ = await get_all_opportunities(
        user_id=user_id,
        status=OpportunityStatus.OPEN_CONFIRMED,
        category=category,
        employer_type=employer_type,
        work_arrangement=work_arrangement,
        india_only=india_only,
        page=1,
        # Over-fetch: refinement/eligibility drop rows, so truncate only afterwards.
        page_size=min(max((limit or 0) * 2, 600), 1000),
    )
    profile_country = profile_country_of(profile)
    refined = refine_listings(raw_items, profile_country, country_filter=india_only)
    enriched = [_enrich_opportunity(item, profile) for item in refined]
    enriched = [o for o in enriched if o.eligibility_classification != EligibilityClassification.INELIGIBLE]
    enriched.sort(key=lambda o: recommendation_rank_key(o, profile, profile_country))
    offset = max(offset, 0)
    return enriched[offset:offset + limit] if limit is not None else enriched[offset:]


async def get_radar_overview_stats(user_id: str, india_only: bool = False) -> Dict[str, Any]:
    from backend.services.radar_freshness import is_fresh_open, needs_recheck

    profile = await get_user_opportunity_profile(user_id)
    strong_candidates: List[Any] = []
    if profile:
        from backend.services.radar_quality import profile_country_of, refine_listings
        candidates = await get_recommendation_candidates(user_id, india_only=india_only)
        # Same dedupe/filter/enrich steps as the Recommended list, so the number matches the cards.
        refined = refine_listings(candidates, profile_country_of(profile), country_filter=india_only)
        strong_candidates = [_enrich_opportunity(o, profile) for o in refined]

    verified_open_opps = await list_open_opportunities(user_id, india_only=india_only, limit=None, profile=profile)
    from backend.services.radar_quality import count_eligible_matches
    strong_matches_count = count_eligible_matches(strong_candidates, verified_open_opps, profile=profile) if profile else 0
    verified_open_cnt = sum(1 for o in verified_open_opps if is_fresh_open(o))

    pool = await get_pool()
    today = datetime.now(timezone.utc).date()  # UTC, like every stored timestamp
    if not pool:
        all_opps = [o for o in _in_memory_opportunities.values() if not india_only or o.get("is_india_eligible")]
        stale_open_opps = [
            o for o in all_opps
            if needs_recheck(o, today=today)
        ]
        opening_soon = [
            o for o in all_opps
            if o.get("current_status") in ("UPCOMING_CONFIRMED", "ANNOUNCED")
            and (not o.get("confirmed_close_date") or o.get("confirmed_close_date") >= today)
        ]
        upcoming_deadlines = [
            o for o in all_opps
            if o.get("current_status") == "OPEN_CONFIRMED"
            and o.get("confirmed_close_date")
            and today <= o.get("confirmed_close_date") <= today + timedelta(days=14)
        ]
        last_sync = None
        for sr in reversed(_in_memory_sync_runs):
            if sr.get("status") == "completed" and sr.get("run_completed_at"):
                last_sync = sr.get("run_completed_at")
                break
        if not last_sync and _in_memory_sync_runs:
            last_sync = _in_memory_sync_runs[-1].get("run_completed_at") or _in_memory_sync_runs[-1].get("run_started_at")

        user_prefix = f"{user_id}:"
        return {
            "verified_open_count": verified_open_cnt,
            "stale_open_count": len(stale_open_opps),
            "strong_matches_count": strong_matches_count,
            "opening_soon_count": len(opening_soon),
            "upcoming_deadlines_count": len(upcoming_deadlines),
            "saved_count": sum(1 for k, v in _in_memory_user_opps.items() if k.startswith(user_prefix) and v.get("is_saved")),
            "applications_in_progress_count": sum(1 for k, v in _in_memory_user_opps.items() if k.startswith(user_prefix) and v.get("application_status")),
            "last_sync_at": last_sync,
            "total_tracked_opportunities": len(all_opps),
            "startups_count": sum(1 for o in all_opps if o.get("employer_type") == "startup"),
            "research_count": sum(1 for o in all_opps if o.get("employer_type") == "research"),
            "government_count": sum(1 for o in all_opps if o.get("employer_type") == "government"),
            "open_source_count": sum(1 for o in all_opps if o.get("employer_type") == "open_source"),
            "enterprise_count": sum(1 for o in all_opps if o.get("employer_type") in ("enterprise", None, "")),
        }

    async with pool.acquire() as conn:
        india_filter = " AND is_india_eligible IS TRUE" if india_only else ""
        where_india = " WHERE is_india_eligible IS TRUE" if india_only else ""
        total = await conn.fetchval(f"SELECT COUNT(*) FROM opportunities{where_india}") or 0  # nosec B608
        counts_row = await conn.fetchrow(
            f"""
            SELECT
                COUNT(CASE
                    WHEN current_status = 'OPEN_CONFIRMED'
                     AND (confirmed_close_date IS NULL OR confirmed_close_date >= CURRENT_DATE)
                     AND COALESCE(
                         last_verified_at,
                         (SELECT MAX(s.last_checked_at) FROM opportunity_sources s WHERE s.opportunity_id = opportunities.id)
                     ) >= CURRENT_DATE - INTERVAL '14 days'
                    THEN 1 END) AS verified_open_cnt,
                COUNT(CASE
                    WHEN current_status = 'OPEN_CONFIRMED'
                     AND (confirmed_close_date IS NULL OR confirmed_close_date >= CURRENT_DATE)
                     AND (
                         COALESCE(
                             last_verified_at,
                             (SELECT MAX(s.last_checked_at) FROM opportunity_sources s WHERE s.opportunity_id = opportunities.id)
                         ) IS NULL
                         OR COALESCE(
                             last_verified_at,
                             (SELECT MAX(s.last_checked_at) FROM opportunity_sources s WHERE s.opportunity_id = opportunities.id)
                         ) < CURRENT_DATE - INTERVAL '14 days'
                     )
                    THEN 1 END) AS stale_open_cnt
            FROM opportunities{where_india}
            """  # nosec B608
        )
        open_cnt = (counts_row["verified_open_cnt"] if counts_row else 0) or 0
        stale_cnt = (counts_row["stale_open_cnt"] if counts_row else 0) or 0
        upcoming_cnt = await conn.fetchval(
            f"SELECT COUNT(*) FROM opportunities WHERE current_status = ANY($1::text[]) AND (confirmed_close_date IS NULL OR confirmed_close_date >= CURRENT_DATE){india_filter}",  # nosec B608
            list(OPENING_SOON_STATUSES),
        ) or 0
        upcoming_deadlines_cnt = await conn.fetchval(
            f"SELECT COUNT(*) FROM opportunities WHERE current_status = 'OPEN_CONFIRMED' AND confirmed_close_date >= CURRENT_DATE AND confirmed_close_date <= CURRENT_DATE + INTERVAL '14 days'{india_filter}",  # nosec B608
        ) or 0
        saved_cnt = await conn.fetchval("SELECT COUNT(*) FROM user_opportunities WHERE user_id = $1 AND is_saved IS TRUE", user_id) or 0
        apps_cnt = await conn.fetchval(
            "SELECT COUNT(*) FROM user_opportunities WHERE user_id = $1 AND application_status IS NOT NULL AND application_status <> ''",
            user_id,
        ) or 0
        last_sync = await conn.fetchval(
            "SELECT run_completed_at FROM opportunity_sync_runs WHERE status = 'completed' ORDER BY run_completed_at DESC LIMIT 1"
        )
        type_rows = await conn.fetch(f"SELECT employer_type, COUNT(*) as cnt FROM opportunities{where_india} GROUP BY employer_type")  # nosec B608
        type_counts = {r["employer_type"]: r["cnt"] for r in type_rows}

        return {
            "verified_open_count": verified_open_cnt,
            "stale_open_count": stale_cnt,
            "strong_matches_count": strong_matches_count,
            "opening_soon_count": upcoming_cnt,
            "upcoming_deadlines_count": upcoming_deadlines_cnt,
            "saved_count": saved_cnt,
            "applications_in_progress_count": apps_cnt,
            "last_sync_at": last_sync,
            "total_tracked_opportunities": total,
            "startups_count": type_counts.get("startup", 0),
            "research_count": type_counts.get("research", 0),
            "government_count": type_counts.get("government", 0),
            "open_source_count": type_counts.get("open_source", 0),
            "enterprise_count": type_counts.get("enterprise", 0),
        }


async def create_sync_run(source_id: str, source_type: str = "multi_source_radar") -> int:
    pool = await get_pool()
    if not pool:
        run_id = len(_in_memory_sync_runs) + 1
        _in_memory_sync_runs.append({
            "id": run_id,
            "source_id": source_id,
            "source_type": source_type,
            "status": "running",
            "run_started_at": datetime.now(timezone.utc),
            "run_completed_at": None,
        })
        return run_id
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO opportunity_sync_runs (source_id, source_type, status, run_started_at) VALUES ($1, $2, 'running', now()) RETURNING id",
            source_id,
            source_type,
        )
        return row["id"]


async def finish_sync_run(
    run_id: int,
    status: str,
    records_discovered: int,
    records_updated: int,
    records_skipped: int,
    failures: int,
    error_summary: str,
) -> None:
    pool = await get_pool()
    if not pool:
        for r in _in_memory_sync_runs:
            if r.get("id") == run_id:
                r.update({
                    "status": status,
                    "records_discovered": records_discovered,
                    "records_updated": records_updated,
                    "records_skipped": records_skipped,
                    "verification_failures": failures,
                    "error_summary": error_summary,
                    "run_completed_at": datetime.now(timezone.utc),
                })
                break
        return
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE opportunity_sync_runs SET
                status = $1,
                records_discovered = $2,
                records_updated = $3,
                records_skipped = $4,
                verification_failures = $5,
                error_summary = $6,
                run_completed_at = now()
            WHERE id = $7
            """,
            status, records_discovered, records_updated, records_skipped, failures, error_summary, run_id,
        )


async def get_last_sync_run() -> Optional[Dict[str, Any]]:
    pool = await get_pool()
    if not pool:
        return _in_memory_sync_runs[-1] if _in_memory_sync_runs else None
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM opportunity_sync_runs ORDER BY id DESC LIMIT 1"
        )
        return dict(row) if row else None
