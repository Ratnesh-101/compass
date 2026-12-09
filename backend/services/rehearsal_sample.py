"""
Compass — Sample Week Seeder for Week Rehearsal Empty State.

Inserts 6 clearly labelled demo tasks with prerequisite dependencies for the
authenticated caller ONLY when the caller currently has zero open/in-progress tasks.
Marks every row with ``compass://demo-persona/rehearsal-sample/<slug>`` so the
existing demo status, visibility, and clear/reset flows handle them uniformly.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List

from fastapi import HTTPException

from backend.dependencies import Identity
from backend.memory import structured
from backend.services.scheduler import ceil_to_quarter_hour, get_available_windows
from backend.services.task_scope import DEMO_URL_PREFIX
from backend.services.user_timezone import resolve_timezone_name, resolve_zone

SAMPLE_URL_PREFIX = f"{DEMO_URL_PREFIX}rehearsal-sample/"
_ACTIVE_STATUSES = ("open", "in_progress")
SAMPLE_LOAD_FACTOR = 0.72


def _choose_sample_schedule_dates(
    *,
    now_utc: datetime,
    tz_name: str,
    prefs: Dict[str, Any],
) -> Dict[str, Any]:
    """Pick prep, break, and follow-up dates inside the next 7 days using caller preferences."""
    zone = resolve_zone(tz_name)
    start_dt = ceil_to_quarter_hour(now_utc)
    end_dt = start_dt + timedelta(days=7)
    today_local = start_dt.astimezone(zone).date()

    work_days = list(prefs.get("work_days") or [1, 2, 3, 4, 5])
    work_start_time = str(prefs.get("work_start_time", "09:00:00"))
    work_end_time = str(prefs.get("work_end_time", "18:00:00"))
    raw_buf = prefs.get("buffer_minutes", 15)
    buffer_minutes = int(raw_buf) if isinstance(raw_buf, (int, float, str)) else 15

    windows = get_available_windows(
        [],
        start_dt,
        end_dt,
        work_start_time=work_start_time,
        work_end_time=work_end_time,
        work_days=work_days,
        buffer_minutes=buffer_minutes,
        tz_name=tz_name,
    )

    minutes_by_day: Dict[date, int] = {}
    for w in windows:
        d = w.start.astimezone(zone).date()
        minutes_by_day[d] = minutes_by_day.get(d, 0) + int(w.duration_minutes)

    horizon_dates = [today_local + timedelta(days=i) for i in range(7)]
    prep_day = None
    break_day = None
    cum_minutes = 0
    cum_to_break = 0

    for d in horizon_dates:
        day_mins = minutes_by_day.get(d, 0)
        cum_minutes += day_mins
        if prep_day is None and day_mins >= 180:
            prep_day = d
            continue
        if break_day is None and d > today_local and cum_minutes >= 780:
            break_day = d
            cum_to_break = cum_minutes
            break

    if prep_day is None:
        prep_day = horizon_dates[1]
    if break_day is None:
        later_workdays = [d for d in horizon_dates if d > prep_day and d.isoweekday() in set(work_days)]
        break_day = later_workdays[0] if later_workdays else horizon_dates[min(3, len(horizon_dates) - 1)]
        cum_to_break = sum(minutes_by_day.get(d, 0) for d in horizon_dates if d <= break_day)
    if break_day <= prep_day:
        prep_day = max(today_local, break_day - timedelta(days=1))

    after_candidates = [d for d in horizon_dates if d > break_day and minutes_by_day.get(d, 0) > 0]
    if after_candidates:
        after_day = after_candidates[-1] if len(after_candidates) >= 2 else after_candidates[0]
    else:
        after_day = min(break_day + timedelta(days=2), horizon_dates[-1])

    return {
        "prep_day": prep_day,
        "break_day": break_day,
        "after_day": after_day,
        "cum_minutes_to_break": cum_to_break,
    }


def _build_sample_specs(dates: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build 6 realistic tasks with dependency edges so break_day fails in most overrun runs."""
    prep_day = dates["prep_day"]
    break_day = dates["break_day"]
    after_day = dates["after_day"]
    cum_to_break = int(dates.get("cum_minutes_to_break") or 0)
    integration_minutes = 300 if cum_to_break >= 1140 else 240

    specs: List[Dict[str, Any]] = [
        {
            "key": "proto",
            "slug": "api_prototype",
            "domain": "code",
            "title": "Sample: API prototype & data model",
            "due_date": prep_day,
            "priority": "high",
            "duration_minutes": 180,
            "notes": "Sample week task for Week Rehearsal demo. Core backend endpoints and schema.",
            "depends_on": (),
        },
        {
            "key": "draft",
            "slug": "architecture_draft",
            "domain": "coursework",
            "title": "Sample: Architecture & methodology draft",
            "due_date": break_day,
            "priority": "medium",
            "duration_minutes": 180,
            "notes": "Sample week task for Week Rehearsal demo. Flexible write-up that can be postponed if needed.",
            "depends_on": (),
        },
        {
            "key": "tests",
            "slug": "integration_tests",
            "domain": "code",
            "title": "Sample: Integration tests & edge-case fixes",
            "due_date": break_day,
            "priority": "high",
            "duration_minutes": integration_minutes,
            "notes": "Sample week task for Week Rehearsal demo. Depends on API prototype.",
            "depends_on": ("proto",),
        },
        {
            "key": "demo",
            "slug": "demo_rehearsal",
            "domain": "hackathon",
            "title": "Sample: End-to-end demo rehearsal & deck",
            "due_date": break_day,
            "priority": "urgent",
            "duration_minutes": 180,
            "notes": "Sample week task for Week Rehearsal demo. Blocked by prototype and integration tests.",
            "depends_on": ("proto", "tests"),
        },
        {
            "key": "feedback",
            "slug": "review_feedback",
            "domain": "general",
            "title": "Sample: Review feedback & polish notes",
            "due_date": break_day,
            "priority": "medium",
            "duration_minutes": 120,
            "notes": "Sample week task for Week Rehearsal demo. Low-risk candidate to defer past the break day.",
            "depends_on": (),
        },
        {
            "key": "submit",
            "slug": "submission_checklist",
            "domain": "hackathon",
            "title": "Sample: Final submission & README checklist",
            "due_date": after_day,
            "priority": "medium",
            "duration_minutes": 150,
            "notes": "Sample week task for Week Rehearsal demo. Follows the end-to-end demo rehearsal.",
            "depends_on": ("demo",),
        },
    ]

    # Size the work to the caller's free time so the sample is at risk but not hopeless: work due by the break
    # day fills SAMPLE_LOAD_FACTOR of the free minutes (simulated median odds about 40% on default hours).
    due_by_break = sum(s["duration_minutes"] for s in specs if s["due_date"] <= break_day)
    if cum_to_break > 0 and due_by_break > 0:
        scale = cum_to_break * SAMPLE_LOAD_FACTOR / due_by_break
        for spec in specs:
            spec["duration_minutes"] = max(30, int(round(spec["duration_minutes"] * scale / 15)) * 15)
    return specs


async def load_rehearsal_sample_week(
    pool: Any,
    ident: Identity,
    *,
    tz_name: str = "UTC",
) -> Dict[str, Any]:
    """Idempotently load a 6-task sample week for ``ident`` if they have zero open tasks."""
    owner = (ident.id or "").strip()
    if not owner:
        raise HTTPException(status_code=401, detail="Authentication required")

    safe_tz = resolve_timezone_name(tz_name)
    now_utc = datetime.now(timezone.utc)

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext($1))",
                f"rehearsal_sample:{owner.lower()}",
            )
            existing_rows = await conn.fetch(
                """
                SELECT id, trusted_event_url
                FROM tasks
                WHERE LOWER(user_id) = LOWER($1)
                  AND deleted_at IS NULL
                  AND status = ANY($2::text[])
                ORDER BY id ASC
                """,
                owner,
                list(_ACTIVE_STATUSES),
            )
            if existing_rows:
                sample_ids = [
                    int(r["id"])
                    for r in existing_rows
                    if str(r["trusted_event_url"] or "").startswith(SAMPLE_URL_PREFIX)
                ]
                if sample_ids:
                    return {
                        "status": "ok",
                        "created": False,
                        "already_present": True,
                        "tasks_created": 0,
                        "dependencies_created": 0,
                        "task_ids": sample_ids,
                        "message": "Sample week is already loaded for your workspace.",
                    }
                raise HTTPException(
                    status_code=409,
                    detail="You already have open tasks. Complete or clear them before loading a sample week.",
                )

            prefs = await structured.get_scheduling_preferences(conn, user_id=owner)
            dates = _choose_sample_schedule_dates(now_utc=now_utc, tz_name=safe_tz, prefs=prefs)
            specs = _build_sample_specs(dates)

            created_by_key: Dict[str, Dict[str, Any]] = {}
            created_tasks: List[Dict[str, Any]] = []
            for spec in specs:
                row = await structured.create_task(
                    conn,
                    domain=spec["domain"],
                    title=spec["title"],
                    due_date=spec["due_date"],
                    status="open",
                    priority=spec["priority"],
                    notes=spec["notes"],
                    user_id=owner,
                    trusted_event_url=f"{SAMPLE_URL_PREFIX}{spec['slug']}",
                    duration_minutes=spec["duration_minutes"],
                )
                created_by_key[spec["key"]] = row
                created_tasks.append(
                    {
                        "id": int(row["id"]),
                        "title": row["title"],
                        "domain": row["domain"],
                        "priority": row["priority"],
                        "due_date": row["due_date"].isoformat() if hasattr(row["due_date"], "isoformat") else str(row["due_date"]),
                        "duration_minutes": row["duration_minutes"],
                    }
                )

            deps_created = 0
            for spec in specs:
                child_id = int(created_by_key[spec["key"]]["id"])
                for parent_key in spec["depends_on"]:
                    parent_id = int(created_by_key[parent_key]["id"])
                    await structured.add_task_dependency(conn, child_id, parent_id)
                    deps_created += 1

    return {
        "status": "ok",
        "created": True,
        "already_present": False,
        "tasks_created": len(created_tasks),
        "dependencies_created": deps_created,
        "task_ids": [t["id"] for t in created_tasks],
        "expected_break_day": dates["break_day"].isoformat(),
        "tasks": created_tasks,
        "message": "Loaded 6 sample tasks with dependencies for your Week Rehearsal.",
    }
