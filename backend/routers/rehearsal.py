"""
Compass — Week Rehearsal Router.

Read-only Monte Carlo rehearsal and greedy fix-options endpoints over the caller's own
open/in-progress tasks, dependencies, saved scheduling preferences, and calendar windows.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from typing_extensions import Annotated

from backend.dependencies import Identity, rate_limit, require_identity
from backend.memory import structured
from backend.memory.db import get_pool
from backend.memory.rehearsals import (
    list_owner_rehearsals,
    resolve_pending_rehearsals,
    upsert_rehearsal_forecast,
)
from backend.memory.task_events import list_task_events
from backend.routers.rehearsal_mutations import (
    RehearsalConstraintsBody,
    router as rehearsal_mutations_router,
)
from backend.services.calendar import get_calendar_freebusy
from backend.services.cognitive_conflicts import estimate_task_effort_hours
from backend.services.ownership import scope_owner
from backend.services.rehearsal_calibration import calibrate_overrun_priors
from backend.services.rehearsal_director import (
    MAX_RULES_TEXT_CHARS,
    RuleParseResult,
    parse_rules_with_director,
)
from backend.services.rehearsal_scoring import summarize_calibration_history
from backend.services.rehearsal_search import (
    RehearsalConstraints,
    search_rehearsal_options,
)
from backend.services.rehearsal_sim import (
    DEFAULT_REHEARSAL_RUNS,
    MAX_REHEARSAL_RUNS,
    MAX_REHEARSAL_TASK_MINUTES,
    MAX_REHEARSAL_TASKS,
    clamp_task_minutes,
    rehearsal_horizon,
    run_rehearsal_simulation,
)
from backend.services.scheduler import (
    INACTIVE_TASK_STATUSES,
    ceil_to_quarter_hour,
    get_available_windows,
    sort_tasks_for_scheduling,
)
from backend.services.user_timezone import resolve_timezone_name, resolve_zone

logger = logging.getLogger("compass.routers.rehearsal")

router = APIRouter(prefix="/api/rehearsal", tags=["rehearsal"])
router.include_router(rehearsal_mutations_router)

_REHEARSAL_STATUSES = frozenset({"open", "in_progress"})
_HORIZON_DAYS = 7
# CPU guard for a small server: at most this many simulations/searches run at once in this process.
MAX_CONCURRENT_REHEARSALS = 2
_REHEARSAL_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_REHEARSALS)
_BUSY_RETRY_AFTER_SECONDS = 5
# Integer seeds are bounded to 64 bits; string seeds are truncated to 64 characters.
SeedValue = Union[Annotated[int, Field(ge=-(2**63), le=2**63 - 1)], str]


async def _run_bounded(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Run CPU-heavy rehearsal work in a thread, or 429 when MAX_CONCURRENT_REHEARSALS are running.

    The slot is released when the thread finishes (not when the request ends), so a client that
    disconnects cannot free a slot while its simulation is still burning CPU.
    """
    if not _REHEARSAL_SLOTS.acquire(blocking=False):
        raise HTTPException(
            status_code=429,
            detail="Week Rehearsal is busy right now. Please try again in a few seconds.",
            headers={"Retry-After": str(_BUSY_RETRY_AFTER_SECONDS)},
        )
    lock, state = threading.Lock(), {"started": False, "abandoned": False}

    def _job() -> Any:
        with lock:
            if state["abandoned"]:
                return None
            state["started"] = True
        try:
            return fn(*args, **kwargs)
        finally:
            _REHEARSAL_SLOTS.release()

    try:
        return await asyncio.to_thread(_job)
    except BaseException:
        with lock:
            if not state["started"]:
                state["abandoned"] = True
                _REHEARSAL_SLOTS.release()
        raise


class RehearsalRunBody(BaseModel):
    """Validated rehearsal run options. Caller identity always comes from auth/guest credentials."""

    model_config = ConfigDict(extra="forbid")

    runs: int = Field(default=DEFAULT_REHEARSAL_RUNS, ge=1, le=MAX_REHEARSAL_RUNS)
    seed: SeedValue = Field(default=42)
    tz: Optional[str] = Field(default=None, max_length=64)
    domain: Optional[str] = Field(default=None, max_length=32)
    include_demo: bool = False


class RehearsalOptionsBody(BaseModel):
    """Validated fix-options search payload. Caller identity always comes from credentials."""

    model_config = ConfigDict(extra="forbid")

    runs: int = Field(default=DEFAULT_REHEARSAL_RUNS, ge=1, le=MAX_REHEARSAL_RUNS)
    seed: SeedValue = Field(default=42)
    tz: Optional[str] = Field(default=None, max_length=64)
    domain: Optional[str] = Field(default=None, max_length=32)
    include_demo: bool = False
    constraints: RehearsalConstraintsBody = Field(default_factory=RehearsalConstraintsBody)
    rules_text: Optional[str] = Field(default=None, max_length=MAX_RULES_TEXT_CHARS)


def _prepare_task_for_rehearsal(task: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure every task has a positive duration_minutes (capped) without mutating persisted rows."""
    copy_t = dict(task)
    minutes = clamp_task_minutes(copy_t.get("duration_minutes"))
    if minutes is None:
        # Title/notes estimates can be huge ("999999999 min") or inf: cap them like stored durations.
        est_hours = estimate_task_effort_hours(copy_t)
        est_minutes = est_hours * 60 if math.isfinite(est_hours) else float(MAX_REHEARSAL_TASK_MINUTES)
        quarters = min(est_minutes, MAX_REHEARSAL_TASK_MINUTES) / 15
        copy_t["duration_minutes"] = max(15, int(round(quarters)) * 15)
        copy_t["_duration_estimated"] = True
    else:
        copy_t["duration_minutes"] = minutes
        copy_t["_duration_estimated"] = False
    return copy_t


async def _load_rehearsal_context(
    ident: Identity,
    *,
    raw_tz: Optional[str],
    domain: Optional[str],
    include_demo: bool,
) -> Dict[str, Any]:
    """Load owner-scoped tasks, dependencies, calibration, preferences, and free windows (read-only)."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    tz_name = resolve_timezone_name(raw_tz)
    owner = scope_owner(ident.id)
    all_tenants = owner is None and bool(ident.is_admin)

    now_utc = datetime.now(timezone.utc)
    start_dt = ceil_to_quarter_hour(now_utc)
    # Free windows stop at local midnight after the 7th horizon date, exactly where the search stops.
    _, end_dt = rehearsal_horizon(start_dt, resolve_zone(tz_name), _HORIZON_DAYS)

    async with pool.acquire() as conn:
        raw_tasks = await structured.list_tasks(
            conn,
            domain=domain,
            user_id=owner,
            include_demo=include_demo,
            all_tenants=all_tenants,
        )
        prefs = await structured.get_scheduling_preferences(conn, user_id=ident.id)
        task_events = await list_task_events(conn, owner)

        open_tasks = [
            dict(t)
            for t in raw_tasks
            if str(t.get("status") or "open").lower().strip() in _REHEARSAL_STATUSES
        ]
        # Fixed tasks with an existing slot stay immovable busy commitments; their slots still
        # order dependency edges (fixed_slots). Movable tasks are simulated.
        fixed_slots = {
            int(t["id"]): {"scheduled_start": t["scheduled_start"], "scheduled_end": t["scheduled_end"]}
            for t in open_tasks
            if t.get("id") is not None and t.get("is_fixed") and t.get("scheduled_start") and t.get("scheduled_end")
        }
        movable_tasks = [
            _prepare_task_for_rehearsal(t)
            for t in open_tasks
            if not (t.get("id") is not None and int(t["id"]) in fixed_slots)
        ]

        total_open_tasks = len(movable_tasks)
        ordered_tasks = sort_tasks_for_scheduling(movable_tasks, now=start_dt, tz_name=tz_name)
        tasks_truncated = total_open_tasks > MAX_REHEARSAL_TASKS
        considered_tasks = ordered_tasks[:MAX_REHEARSAL_TASKS]
        considered_ids = {int(t["id"]) for t in considered_tasks if t.get("id") is not None}
        fixed_ids = set(fixed_slots)
        # Only the caller's own considered/fixed tasks are looked up (never the whole table).
        all_deps = await structured.get_dependencies_for_tasks(conn, considered_ids | fixed_ids)

    calibration = calibrate_overrun_priors(task_events, tz_name=tz_name)
    truncation_note = (
        f"Evaluated the top {MAX_REHEARSAL_TASKS} of {total_open_tasks} open tasks "
        f"(prioritized by deadline and priority)."
        if tasks_truncated
        else None
    )

    # Keep edges between considered tasks, from considered tasks to fixed ones (ordering), and from
    # fixed tasks to considered prerequisites (so search never postpones a fixed task's prerequisite).
    scoped_deps: Dict[int, List[int]] = {}
    for tid, prereqs in all_deps.items():
        if tid in considered_ids:
            kept = [pid for pid in prereqs if pid in considered_ids or pid in fixed_ids]
        elif tid in fixed_ids:
            kept = [pid for pid in prereqs if pid in considered_ids]
        else:
            kept = []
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
        include_demo=include_demo,
        all_tenants=all_tenants,
    )
    # Simulated tasks are re-placed, and done/cancelled tasks no longer occupy their old slot.
    filtered_busy = [
        b
        for b in busy_blocks
        if not (
            b.get("source") == "compass_task"
            and (
                (b.get("task_id") in considered_ids and not b.get("is_fixed"))
                or str(b.get("status") or "").lower().strip() in INACTIVE_TASK_STATUSES
            )
        )
    ]

    raw_buf = prefs.get("buffer_minutes", 15)
    buffer_minutes = int(raw_buf) if isinstance(raw_buf, (int, float, str)) else 15
    work_days = list(prefs.get("work_days") or [1, 2, 3, 4, 5])
    work_start_time = str(prefs.get("work_start_time", "09:00:00"))
    work_end_time = str(prefs.get("work_end_time", "18:00:00"))

    free_windows = get_available_windows(
        filtered_busy,
        start_dt,
        end_dt,
        work_start_time=work_start_time,
        work_end_time=work_end_time,
        work_days=work_days,
        buffer_minutes=buffer_minutes,
        tz_name=tz_name,
    )

    return {
        "tz_name": tz_name,
        "start_dt": start_dt,
        "total_open_tasks": total_open_tasks,
        "considered_tasks": considered_tasks,
        "considered_ids": considered_ids,
        "tasks_truncated": tasks_truncated,
        "truncation_note": truncation_note,
        "scoped_deps": scoped_deps,
        "fixed_slots": fixed_slots,
        "filtered_busy": filtered_busy,
        "free_windows": free_windows,
        "buffer_minutes": buffer_minutes,
        "work_days": work_days,
        "work_start_time": work_start_time,
        "work_end_time": work_end_time,
        "calibration": calibration,
        "calendar_warning": calendar_errors[0] if calendar_errors else None,
        "preferences_used": {
            "work_start_time": work_start_time,
            "work_end_time": work_end_time,
            "work_days": work_days,
            "buffer_minutes": buffer_minutes,
        },
    }


def _common_response_fields(ctx: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": "ok",
        "total_open_tasks": ctx["total_open_tasks"],
        "considered_tasks": len(ctx["considered_tasks"]),
        "tasks_truncated": ctx["tasks_truncated"],
        "max_tasks": MAX_REHEARSAL_TASKS,
        "truncation_note": ctx["truncation_note"],
        "free_windows_count": len(ctx["free_windows"]),
        "calendar_warning": ctx["calendar_warning"],
        "calibration": ctx["calibration"].to_dict(),
        "preferences_used": ctx["preferences_used"],
    }


async def _persist_rehearsal_forecast(ident: Identity, sim_result: Dict[str, Any]) -> None:
    pool = await get_pool()
    if not pool:
        return
    async with pool.acquire() as conn:
        await upsert_rehearsal_forecast(
            conn,
            owner_id=ident.id,
            is_guest=bool(ident.is_guest),
            sim_result=sim_result,
        )


@router.post("/run", dependencies=[Depends(rate_limit)])
async def run_rehearsal_endpoint(
    body: Optional[RehearsalRunBody] = None,
    tz: Optional[str] = Query(None, max_length=64, description="IANA timezone; unknown values fall back to UTC"),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Run a read-only 7-day Monte Carlo week rehearsal for the authenticated caller."""
    req = body or RehearsalRunBody()
    seed_val: Union[int, str] = req.seed if isinstance(req.seed, int) else str(req.seed)[:64]
    ctx = await _load_rehearsal_context(
        ident,
        raw_tz=req.tz or tz,
        domain=req.domain,
        include_demo=bool(req.include_demo),
    )

    sim_result = await _run_bounded(
        run_rehearsal_simulation,
        ctx["considered_tasks"],
        ctx["free_windows"],
        dependencies=ctx["scoped_deps"],
        now=ctx["start_dt"],
        tz_name=ctx["tz_name"],
        runs=req.runs,
        seed=seed_val,
        overrun_distributions=ctx["calibration"].priors,
        calibration_source=ctx["calibration"].source,
        buffer_minutes=ctx["buffer_minutes"],
        horizon_days=_HORIZON_DAYS,
        fixed_slots=ctx["fixed_slots"],
    )

    try:
        await _persist_rehearsal_forecast(ident, sim_result)
    except Exception as exc:
        logger.warning("Failed to store rehearsal forecast for %s: %s", ident.id, exc)

    return {**_common_response_fields(ctx), **sim_result}


@router.get("/history", dependencies=[Depends(rate_limit)])
async def rehearsal_history_endpoint(
    limit: int = Query(default=20, ge=1, le=50),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Return the caller's stored rehearsal forecasts and calibration summary."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    owner_id = ident.id.strip().lower()
    async with pool.acquire() as conn:
        await resolve_pending_rehearsals(conn, owner_id=owner_id, dry_run=False)
        data = await list_owner_rehearsals(conn, owner_id, limit=limit)

    summary = summarize_calibration_history(data["resolved_forecasts"])
    return {
        "status": "ok",
        "forecasts": data["forecasts"],
        "total_forecasts": data["total_forecasts"],
        "calibration_summary": summary,
    }


@router.post("/options", dependencies=[Depends(rate_limit)])
async def search_rehearsal_options_endpoint(
    body: Optional[RehearsalOptionsBody] = None,
    tz: Optional[str] = Query(None, max_length=64, description="IANA timezone; unknown values fall back to UTC"),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Find the fewest constraint-respecting edits that improve deadline odds (read-only)."""
    req = body or RehearsalOptionsBody()
    seed_val: Union[int, str] = req.seed if isinstance(req.seed, int) else str(req.seed)[:64]
    ctx = await _load_rehearsal_context(
        ident,
        raw_tz=req.tz or tz,
        domain=req.domain,
        include_demo=bool(req.include_demo),
    )

    # Ignore protected_task_ids not belonging to the caller's considered tasks (no ID oracle).
    seen_protected: set[int] = set()
    scoped_protected: List[int] = []
    for tid in req.constraints.protected_task_ids:
        if tid in ctx["considered_ids"] and tid not in seen_protected:
            seen_protected.add(tid)
            scoped_protected.append(tid)

    base_constraints = RehearsalConstraints(
        latest_end_time=req.constraints.latest_end_time,
        protected_task_ids=tuple(scoped_protected),
        allow_weekends=req.constraints.allow_weekends,
        allow_postpone=req.constraints.allow_postpone,
    )

    if req.rules_text and req.rules_text.strip():
        parsed_rules = await parse_rules_with_director(
            req.rules_text,
            ctx["considered_tasks"],
            base_constraints=base_constraints,
            identity_id=ident.id,
            is_guest=bool(ident.is_guest),
            is_admin=bool(ident.is_admin),
        )
    else:
        parsed_rules = RuleParseResult(constraints=base_constraints)

    constraints = parsed_rules.constraints

    search_result = await _run_bounded(
        search_rehearsal_options,
        ctx["considered_tasks"],
        ctx["free_windows"],
        busy_blocks=ctx["filtered_busy"],
        work_start_time=ctx["work_start_time"],
        work_end_time=ctx["work_end_time"],
        work_days=ctx["work_days"],
        buffer_minutes=ctx["buffer_minutes"],
        constraints=constraints,
        dependencies=ctx["scoped_deps"],
        now=ctx["start_dt"],
        tz_name=ctx["tz_name"],
        runs=req.runs,
        seed=seed_val,
        overrun_distributions=ctx["calibration"].priors,
        calibration_source=ctx["calibration"].source,
        horizon_days=_HORIZON_DAYS,
        fixed_slots=ctx["fixed_slots"],
    )

    return {
        **_common_response_fields(ctx),
        **search_result,
        "chips": parsed_rules.chips,
        "unparsed_fragments": parsed_rules.unparsed_fragments,
        "question": parsed_rules.question,
        "question_candidates": parsed_rules.question_candidates,
        "question_fragment": parsed_rules.question_fragment,
        "hours_proposal": parsed_rules.hours_proposal,
    }
