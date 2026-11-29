"""Plan-my-week helpers: stored task lengths win, unplaced tasks are named with a reason, week heading."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger("compass.schedule_plan_fixes")

_KEY_PAIRS = (("scheduled_start", "scheduled_end"), ("start", "end"))


def _parse(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def enforce_stored_durations(blocks: Sequence[Dict[str, Any]], tasks: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return blocks whose length equals the task's stored duration_minutes (blocks of tasks with no stored
    duration are untouched). Start times never move."""
    out: List[Dict[str, Any]] = []
    for b in blocks or []:
        b = dict(b)
        try:
            task = tasks.get(int(b.get("task_id"))) or {}
            minutes = int(task.get("duration_minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes > 0:
            for ks, ke in _KEY_PAIRS:
                start = _parse(b.get(ks)) if b.get(ks) else None
                if start is not None:
                    b[ke] = (start + timedelta(minutes=minutes)).isoformat()
                    if "duration_minutes" in b:
                        b["duration_minutes"] = minutes
                    break
        out.append(b)
    return out


async def normalize_commit_args(pool: Any, user_id: Optional[str], tool_args: Dict[str, Any]) -> Dict[str, Any]:
    """commit_schedule args proposed by the model: apply stored task lengths. Never raises."""
    try:
        items = [a for a in (tool_args.get("assignments") or []) if isinstance(a, dict)]
        if not pool or not items:
            return tool_args
        from backend.agents.schedule_deterministic import fetch_real_tasks_for_schedule

        ids = [int(a["task_id"]) for a in items if a.get("task_id") is not None]
        real = await fetch_real_tasks_for_schedule(pool, user_id, ids)
        return {**tool_args, "assignments": enforce_stored_durations(items, real)}
    except Exception as e:
        logger.debug("normalize_commit_args skipped: %s", e)
        return tool_args


def _clock(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def describe_unplaced_line(u: Dict[str, Any], zone: Any, work_start: str = "09:00") -> str:
    """'Could not place: yoga (45 min, due Mon 7:00 AM) - <reason>' for one unplaced task."""
    from backend.services.scheduler import normalize_task_deadline

    mins = int(u.get("duration_minutes") or 0)
    length = f"{mins // 60} h" if mins and mins % 60 == 0 else f"{mins} min"
    due = normalize_task_deadline(u.get("due_date"), zone=zone)
    due_loc = due.astimezone(zone) if due else None
    due_txt = f", due {due_loc.strftime('%a')} {_clock(due_loc.hour * 60 + due_loc.minute)}" if due_loc else ""
    try:
        h, m = (str(work_start).split(":") + ["0"])[:2]
        start_min = int(h) * 60 + int(m)
    except ValueError:
        start_min = 540
    if due_loc and due_loc.hour * 60 + due_loc.minute <= start_min:
        why = (f"due before your working hours start at {_clock(start_min)}. "
               "Move its due time or tell me to allow early hours.")
    elif due_loc:
        why = f"no free {length} slot fits in your working hours before its due time."
    else:
        why = "no free slot fits in your working hours."
    return f"Could not place: {u.get('title')} ({length}{due_txt}) - {why}"


def append_unplaced(reply: str, unplaced: Sequence[Dict[str, Any]], zone: Any, work_start: str = "09:00") -> str:
    """Add one 'Could not place' line per distinct unplaced task."""
    seen, lines = set(), []
    for u in unplaced or []:
        key = u.get("task_id", u.get("title"))
        if key in seen:
            continue
        seen.add(key)
        lines.append(describe_unplaced_line(u, zone, work_start))
    return (reply.rstrip() + "\n\n" + "\n\n".join(lines)).strip() if lines else reply


def retitle_week_plan(reply: str, goal: str) -> str:
    """A 'plan my week' table heading names the next 7 days instead of the few days that hold blocks."""
    if "week" not in (goal or "").lower():
        return reply
    out = []
    for ln in reply.split("\n"):
        out.append("### Schedule Plan (next 7 days)" if ln.startswith("### Schedule Plan (") else ln)
    return "\n".join(out)
