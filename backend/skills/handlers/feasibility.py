"""
Compass — Feasibility and Triage Skill Handlers.

This is the single implementation of ``assess_feasibility`` and ``apply_triage_plan``.
Both are tenant-scoped: the caller's ``user_id`` is required.
"""

from typing import Any, Dict, Optional, Union
import logging

from backend.agents.feasibility_balance import normalize_plan
from backend.services.ownership import scope_owner
from backend.skills.registry import register_skill

logger = logging.getLogger("compass.skills.feasibility")


def _missing_user() -> Dict[str, Any]:
    return {"success": False, "data": {}, "summary": "",
            "error": "Authenticated user required."}


def _as_int_ids(raw: Any) -> list:
    ids = []
    for i in raw or []:
        try:
            ids.append(int(i))
        except (TypeError, ValueError):
            continue
    return ids


async def _run_scoped_review(pool: Any, *, days: Union[int, float], hours: float, domain: Optional[str],
                             user_id: str, include_demo: bool,
                             workload_hours: Optional[float] = None):
    """Non-streaming wrapper that, unlike agents.feasibility.assess_feasibility,
    passes the owner through to the task query."""
    from backend.agents.feasibility import run_feasibility_review, TriagePlan
    final: Optional[Dict[str, Any]] = None
    async for ev in run_feasibility_review(
        pool, days=days, hours_per_day=hours, domain=domain,
        user_id=user_id, include_demo=include_demo,
        workload_hours=workload_hours,
    ):
        if ev["type"] == "done":
            final = ev
        elif ev["type"] == "error":
            raise RuntimeError(ev["content"])
    if not final:
        raise RuntimeError("Feasibility review produced no verdict")
    return TriagePlan.model_validate(final["metadata"]["triage_plan"])


@register_skill("assess_feasibility")
async def handle_assess_feasibility(args: Dict[str, Any], pool: Any) -> Dict[str, Any]:
    from backend.agents.feasibility import DEFAULT_HOURS_PER_DAY
    user_id = args.get("user_id")
    if not user_id:
        return _missing_user()
    try:
        raw_days = args.get("days")
        val_days = float(raw_days) if raw_days is not None and str(raw_days).strip() != "" else 5.0
        days = int(val_days) if val_days.is_integer() else val_days
        hours = float(args.get("hours_per_day") or DEFAULT_HOURS_PER_DAY)
    except (TypeError, ValueError):
        days, hours = 5, DEFAULT_HOURS_PER_DAY
    days = min(max(days, 0.5), 90)
    hours = min(max(hours, 0.5), 16.0)

    domain = args.get("domain")
    if domain not in ("hackathon", "coursework", "code", "general"):
        domain = None

    raw_workload = args.get("workload_hours")
    workload_hours: Optional[float] = None
    if raw_workload is not None:
        try:
            val = float(raw_workload)
            workload_hours = min(max(val, 0.0), 2000.0)
        except (TypeError, ValueError):
            workload_hours = None

    raw_days_stated = args.get("days_stated")
    days_stated = raw_days_stated is True or str(raw_days_stated).lower() == "true"

    try:
        plan = await _run_scoped_review(
            pool, days=days, hours=hours, domain=domain,
            user_id=str(user_id), include_demo=bool(args.get("include_demo", False)),
            workload_hours=workload_hours,
        )
    except Exception as e:
        logger.error("Feasibility review failed: %s", e, exc_info=True)
        return {"success": False, "data": {}, "summary": "",
                "error": "Could not complete the feasibility review."}

    retried_all_domains = False
    if domain is not None and not (plan.keep or plan.defer or plan.drop) and not workload_hours:
        try:
            fallback_plan = await _run_scoped_review(
                pool, days=days, hours=hours, domain=None,
                user_id=str(user_id), include_demo=bool(args.get("include_demo", False)),
                workload_hours=workload_hours,
            )
            if fallback_plan.keep or fallback_plan.defer or fallback_plan.drop:
                plan = fallback_plan
                retried_all_domains = True
        except Exception as e:
            logger.warning("Retry without domain filter failed: %s", e)

    normalize_plan(plan, round(max(0.5, float(days) * float(hours)), 2))
    from backend.agents.feasibility_format import format_feasibility_summary
    summary = format_feasibility_summary(
        plan,
        days=days,
        hours_per_day=hours,
        days_stated=days_stated,
        retried_all_domains=retried_all_domains,
        workload_hours=workload_hours,
    )

    return {
        "success": True,
        "data": {
            "triage_plan": plan.model_dump(),
            "artifact_markdown": plan.as_markdown(),
            "rounds_used": plan.rounds_used,
            "degraded": plan.degraded,
        },
        "summary": summary,
        "error": None,
    }


@register_skill("apply_triage_plan")
async def handle_apply_triage_plan(args: Dict[str, Any], pool: Any) -> Dict[str, Any]:
    """Set deferred tasks to 'open' and drop others, only for the caller's own tasks.
    MUTATING — must be confirm-gated."""
    from backend.memory import structured
    user_id = args.get("user_id")
    if not user_id:
        return _missing_user()
    defer_ids = _as_int_ids(args.get("defer_ids"))
    drop_ids = _as_int_ids(args.get("drop_ids"))
    changed = []
    skipped = []
    async with pool.acquire() as conn:
        async with conn.transaction():
            for tid, status, label in (
                [(t, "done", "dropped") for t in drop_ids]
                + [(t, "open", "deferred") for t in defer_ids]
            ):
                # Admin sees all (scope_owner -> None = unscoped), same as routers/tasks.py; users stay scoped.
                row = await structured.update_task(conn, tid, owner_id=scope_owner(user_id), status=status)
                if row:
                    changed.append({"id": tid, "action": label})
                else:
                    skipped.append(tid)
    n_drop = sum(1 for c in changed if c["action"] == "dropped")
    n_defer = len(changed) - n_drop
    summary = f"Applied triage: {n_drop} dropped, {n_defer} deferred."
    if skipped:
        summary += f" Skipped {len(skipped)} task id(s) not found for this user."
    return {
        "success": True,
        "data": {"changed": changed, "skipped_ids": skipped},
        "summary": summary,
        "error": None,
    }
