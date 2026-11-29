"""Plan-my-week helpers: stored task lengths win, unplaced tasks are named with a reason, week heading."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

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


def _task_id(block: Dict[str, Any]) -> Optional[int]:
    try:
        return int(block.get("task_id"))
    except (TypeError, ValueError):
        return None


def filter_commit_blocks(
    blocks: Sequence[Dict[str, Any]], tasks: Dict[int, Dict[str, Any]], prefs: Dict[str, Any], tz_name: Optional[str],
    scheduled: Optional[Sequence[Dict[str, Any]]] = None, unplaced: Optional[Sequence[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split model-proposed blocks into (kept, dropped). A block is dropped when it is outside working hours/days,
    in the past, ends after its task's due time, or (when the scheduler ran) is for a task the scheduler did not place."""
    from backend.agents.schedule_deterministic import validate_proposed_blocks

    ids = None
    if scheduled or unplaced:
        ids = {i for i in (_task_id(s) for s in scheduled or []) if i is not None}
    now, kept, dropped = datetime.now(timezone.utc), [], []
    for b in blocks:
        ok, _ = validate_proposed_blocks([b], prefs, tz_name, now, tasks)
        (kept if ok and (ids is None or _task_id(b) in ids) else dropped).append(b)
    return kept, dropped


def _unplaced_from_block(b: Dict[str, Any], tasks: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    tid = _task_id(b)
    t = (tasks.get(tid) or {}) if tid is not None else {}
    start, end = _parse(b.get("scheduled_start") or b.get("start")), _parse(b.get("scheduled_end") or b.get("end"))
    mins = int(t.get("duration_minutes") or 0) or (int((end - start).total_seconds() // 60) if start and end else 0)
    return {"task_id": tid, "title": t.get("title") or b.get("title") or f"Task #{tid}",
            "duration_minutes": mins, "due_date": t.get("due_at") or t.get("due_date")}


async def reconcile_commit(
    pool: Any, user_id: Optional[str], tool_args: Dict[str, Any],
    scheduled: Optional[Sequence[Dict[str, Any]]] = None, unplaced: Optional[Sequence[Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """commit_schedule args proposed by the model -> (args, unplaced). Stored task lengths are applied, then blocks
    that break working hours, due times or the scheduler's output are removed and their tasks added to `unplaced`
    so the visible plan and the commit payload list exactly the same blocks. Never raises."""
    merged = list(unplaced or [])
    try:
        items = [a for a in (tool_args.get("assignments") or []) if isinstance(a, dict)]
        if not pool or not items:
            return tool_args, merged
        from backend.agents.schedule_deterministic import fetch_real_tasks_for_schedule, fetch_saved_preferences
        from backend.services.task_time import request_timezone

        ids = [i for i in (_task_id(a) for a in items) if i is not None]
        real = await fetch_real_tasks_for_schedule(pool, user_id, ids)
        items = enforce_stored_durations(items, real)
        prefs = await fetch_saved_preferences(pool, user_id)
        kept, dropped = filter_commit_blocks(items, real, prefs, request_timezone.get(), scheduled, unplaced)
        merged += [_unplaced_from_block(b, real) for b in dropped]
        return {**tool_args, "assignments": kept}, merged
    except Exception as e:
        logger.debug("reconcile_commit skipped: %s", e)
        return tool_args, merged


async def normalize_commit_args(pool: Any, user_id: Optional[str], tool_args: Dict[str, Any]) -> Dict[str, Any]:
    """commit_schedule args proposed by the model with stored lengths applied and invalid blocks removed."""
    return (await reconcile_commit(pool, user_id, tool_args))[0]


def confirm_metadata(summary: Optional[str], tool: str, unplaced: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Metadata for a confirm_request step: the action summary and, for commit_schedule, the tasks left unplaced."""
    meta: Dict[str, Any] = {"summary": summary} if summary else {}
    if tool == "commit_schedule" and unplaced:
        meta["unplaced"] = [dict(u) for u in unplaced]
    return meta or None


async def plan_reply(pool: Any, user_id: Optional[str], blocks: List[Dict[str, Any]], real: Dict[int, Dict[str, Any]],
                     goal: str, unplaced: Sequence[Dict[str, Any]], tz_name: Optional[str]) -> str:
    """The visible plan, built only from the blocks that will be committed plus every unplaced task. No model prose."""
    from backend.agents.schedule_deterministic import _resolve_tz, fetch_saved_preferences, patch_schedule_answer

    prefs = await fetch_saved_preferences(pool, user_id)
    w_start = str(prefs.get("work_start_time") or "09:00:00")[:5]
    text = patch_schedule_answer("", blocks, real, goal, committed=False, tz_name=tz_name) if blocks else (
        "I couldn't place any tasks on your calendar." if unplaced else "")
    return append_unplaced(retitle_week_plan(text, goal), unplaced, _resolve_tz(tz_name), w_start)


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
