"""
Compass — Week Rehearsal Router.

Read-only Monte Carlo rehearsal endpoint over the caller's own open/in-progress tasks,
dependencies, saved scheduling preferences, and available calendar windows.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.dependencies import Identity, rate_limit, require_identity
from backend.memory import structured
from backend.memory.db import get_pool
from backend.memory.task_events import list_task_events
from backend.services.calendar import get_calendar_freebusy
from backend.services.cognitive_conflicts import estimate_task_effort_hours
from backend.services.ownership import scope_owner
from backend.services.rehearsal_calibration import calibrate_overrun_priors
from backend.services.rehearsal_sim import (
    DEFAULT_REHEARSAL_RUNS,
    MAX_REHEARSAL_RUNS,
    MAX_REHEARSAL_TASKS,
    run_rehearsal_simulation,
)
from backend.services.scheduler import (
    ceil_to_quarter_hour,
    get_available_windows,
    sort_tasks_for_scheduling,
)
from backend.services.user_timezone import resolve_timezone_name

logger = logging.getLogger("compass.routers.rehearsal")

router = APIRouter(prefix="/api/rehearsal", tags=["rehearsal"])

_REHEARSAL_STATUSES = frozenset({"open", "in_progress"})
_HORIZON_DAYS = 7


class RehearsalRunBody(BaseModel):
    """Validated rehearsal run options. Caller identity always comes from auth/guest credentials."""

    model_config = ConfigDict(extra="forbid")

    runs: int = Field(default=DEFAULT_REHEARSAL_RUNS, ge=1, le=MAX_REHEARSAL_RUNS)
    seed: Union[int, str] = Field(default=42)
    tz: Optional[str] = Field(default=None, max_length=64)
    domain: Optional[str] = Field(default=None, max_length=32)
    include_demo: bool = False


def _prepare_task_for_rehearsal(task: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure every task has a positive duration_minutes without mutating persisted rows."""
    copy_t = dict(task)
    raw_dm = copy_t.get("duration_minutes")
    try:
        has_len = raw_dm is not None and float(raw_dm) > 0
    except (TypeError, ValueError):
        has_len = False
    if not has_len:
        est_hours = estimate_task_effort_hours(copy_t)
        copy_t["duration_minutes"] = max(15, int(round(est_hours * 4)) * 15)
        copy_t["_duration_estimated"] = True
    else:
        copy_t["duration_minutes"] = int(round(float(raw_dm)))
        copy_t["_duration_estimated"] = False
    return copy_t


@router.post("/run", dependencies=[Depends(rate_limit)])
async def run_rehearsal_endpoint(
    body: Optional[RehearsalRunBody] = None,
    tz: Optional[str] = Query(None, max_length=64, description="IANA timezone; unknown values fall back to UTC"),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Run a read-only 7-day Monte Carlo week rehearsal for the authenticated caller."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    req = body or RehearsalRunBody()
    tz_name = resolve_timezone_name(req.tz or tz)
    seed_val: Union[int, str] = req.seed if isinstance(req.seed, int) else str(req.seed)[:64]

    owner = scope_owner(ident.id)
    all_tenants = owner is None and bool(ident.is_admin)

    async with pool.acquire() as conn:
        raw_tasks = await structured.list_tasks(
            conn,
            domain=req.domain,
            user_id=owner,
            include_demo=bool(req.include_demo),
            all_tenants=all_tenants,
        )
        all_deps = await structured.get_all_dependencies_map(conn)
        prefs = await structured.get_scheduling_preferences(conn, user_id=ident.id)
        task_events = await list_task_events(conn, owner)

    calibration = calibrate_overrun_priors(task_events)

    open_tasks = [
        dict(t)
        for t in raw_tasks
        if str(t.get("status") or "open").lower().strip() in _REHEARSAL_STATUSES
    ]

    # Fixed tasks with an existing slot remain immovable busy commitments; movable tasks are simulated.
    movable_tasks = [
        _prepare_task_for_rehearsal(t)
        for t in open_tasks
        if not (t.get("is_fixed") and t.get("scheduled_start") and t.get("scheduled_end"))
    ]

    now_utc = datetime.now(timezone.utc)
    start_dt = ceil_to_quarter_hour(now_utc)
    end_dt = start_dt + timedelta(days=_HORIZON_DAYS)

    total_open_tasks = len(movable_tasks)
    ordered_tasks = sort_tasks_for_scheduling(movable_tasks, now=start_dt, tz_name=tz_name)
    tasks_truncated = total_open_tasks > MAX_REHEARSAL_TASKS
    considered_tasks = ordered_tasks[:MAX_REHEARSAL_TASKS]
    truncation_note = (
        f"Evaluated the top {MAX_REHEARSAL_TASKS} of {total_open_tasks} open tasks "
        f"(prioritized by deadline and priority)."
        if tasks_truncated
        else None
    )

    considered_ids = {int(t["id"]) for t in considered_tasks if t.get("id") is not None}
    scoped_deps: Dict[int, List[int]] = {}
    for tid, prereqs in all_deps.items():
        if tid in considered_ids:
            kept = [pid for pid in prereqs if pid in considered_ids]
            if kept:
                scoped_deps[tid] = kept

    # Read calendar busy blocks without requiring Google OAuth and without injecting simulated demo events.
    calendar_errors: List[str] = []
    busy_blocks = await get_calendar_freebusy(
        start_dt,
        end_dt,
        pool=pool,
        user_id=ident.id,
        include_simulated=False,
        task_user_id=owner,
        calendar_errors=calendar_errors,
        include_demo=bool(req.include_demo),
        all_tenants=all_tenants,
    )
    filtered_busy = [
        b
        for b in busy_blocks
        if not (
            b.get("source") == "compass_task"
            and b.get("task_id") in considered_ids
            and not b.get("is_fixed")
        )
    ]

    raw_buf = prefs.get("buffer_minutes", 15)
    buffer_minutes = int(raw_buf) if isinstance(raw_buf, (int, float, str)) else 15
    work_days = list(prefs.get("work_days") or [1, 2, 3, 4, 5])

    free_windows = get_available_windows(
        filtered_busy,
        start_dt,
        end_dt,
        work_start_time=str(prefs.get("work_start_time", "09:00:00")),
        work_end_time=str(prefs.get("work_end_time", "18:00:00")),
        work_days=work_days,
        buffer_minutes=buffer_minutes,
        tz_name=tz_name,
    )

    sim_result = await asyncio.to_thread(
        run_rehearsal_simulation,
        considered_tasks,
        free_windows,
        dependencies=scoped_deps,
        now=start_dt,
        tz_name=tz_name,
        runs=req.runs,
        seed=seed_val,
        overrun_distributions=calibration.priors,
        calibration_source=calibration.source,
        buffer_minutes=buffer_minutes,
        horizon_days=_HORIZON_DAYS,
    )

    return {
        "status": "ok",
        "total_open_tasks": total_open_tasks,
        "considered_tasks": len(considered_tasks),
        "tasks_truncated": tasks_truncated,
        "max_tasks": MAX_REHEARSAL_TASKS,
        "truncation_note": truncation_note,
        "free_windows_count": len(free_windows),
        "calendar_warning": calendar_errors[0] if calendar_errors else None,
        "calibration": calibration.to_dict(),
        "preferences_used": {
            "work_start_time": str(prefs.get("work_start_time", "09:00:00")),
            "work_end_time": str(prefs.get("work_end_time", "18:00:00")),
            "work_days": work_days,
            "buffer_minutes": buffer_minutes,
        },
        **sim_result,
    }
