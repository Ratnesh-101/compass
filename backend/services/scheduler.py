"""
Compass — Deterministic Dynamic Scheduling Engine.

Provides pure Python interval arithmetic for packing tasks into calendar time slots.
Guarantees 0% LLM hallucination in time calculations, working hour boundaries,
inter-task buffers, and deadline satisfaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import logging
import sys
from pathlib import Path

# Scheduler-only length for a task saved without one (feasibility uses the planner's estimate).
DEFAULT_TASK_MINUTES = 60

# Ensure project root is available when executed directly
_root = Path(__file__).resolve().parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from backend.services.cognitive_conflicts import (
    _ensure_utc,
    check_proactive_cognitive_conflicts,
    estimate_task_effort_hours,
)
from backend.services.user_timezone import resolve_zone
from backend.services.scheduler_conflicts import (
    detect_schedule_conflicts,
    find_slipped_tasks,
    replan_slipped_tasks,
)

logger = logging.getLogger("compass.scheduler")

PRIORITY_WEIGHTS: Dict[str, int] = {
    "urgent": 4,
    "high": 3,
    "medium": 2,
    "low": 1,
}


def _parse_time_str(t_val: str | time) -> time:
    """Parse HH:MM:SS or HH:MM string to datetime.time."""
    if isinstance(t_val, time):
        return t_val
    parts = str(t_val).split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    s = int(parts[2]) if len(parts) > 2 else 0
    return time(hour=h, minute=m, second=s)


@dataclass
class TimeWindow:
    """A contiguous interval of available or busy time."""
    start: datetime
    end: datetime
    label: Optional[str] = None
    is_busy: bool = False

    def __post_init__(self) -> None:
        self.start = _ensure_utc(self.start)
        self.end = _ensure_utc(self.end)
        if self.end < self.start:
            raise ValueError(f"Window end ({self.end}) cannot precede start ({self.start})")

    @property
    def duration_minutes(self) -> int:
        return int((self.end - self.start).total_seconds() // 60)


def merge_overlapping_intervals(intervals: Sequence[TimeWindow]) -> List[TimeWindow]:
    """Merge overlapping or contiguous busy intervals."""
    if not intervals:
        return []

    sorted_intervals = sorted(intervals, key=lambda w: w.start)
    merged: List[TimeWindow] = [sorted_intervals[0]]

    for current in sorted_intervals[1:]:
        prev = merged[-1]
        if current.start <= prev.end:
            merged[-1] = TimeWindow(
                start=prev.start,
                end=max(prev.end, current.end),
                label=prev.label or current.label,
                is_busy=prev.is_busy or current.is_busy,
            )
        else:
            merged.append(current)

    return merged


def get_available_windows(
    busy_intervals: Sequence[TimeWindow | Dict[str, Any]],
    search_start: datetime | str,
    search_end: datetime | str,
    work_start_time: str | time = "09:00:00",
    work_end_time: str | time = "18:00:00",
    work_days: Optional[Sequence[int]] = None,
    buffer_minutes: int = 15,
    tz_name: Optional[str] = None,
) -> List[TimeWindow]:
    """Calculate free working-hour windows by subtracting busy intervals from daily working hours.

    Working hours and work days are interpreted in ``tz_name`` (IANA; unknown/None means UTC).
    Returned windows are always UTC instants.
    """
    zone = resolve_zone(tz_name)
    start_utc = _ensure_utc(search_start)
    end_utc = _ensure_utc(search_end)
    w_start = _parse_time_str(work_start_time)
    w_end = _parse_time_str(work_end_time)
    # None or empty means Monday-Friday; days are ISO weekdays (1=Mon..7=Sun), 0 is read as Sunday.
    allowed_days = {7 if int(d) == 0 else int(d) for d in (work_days or [])} or {1, 2, 3, 4, 5}

    normalized_busy: List[TimeWindow] = []
    buf_td = timedelta(minutes=buffer_minutes)

    for item in busy_intervals:
        if isinstance(item, TimeWindow):
            b_start = item.start - buf_td
            b_end = item.end + buf_td
            label = item.label
        elif isinstance(item, dict):
            raw_start = item.get("start") or item.get("scheduled_start")
            raw_end = item.get("end") or item.get("scheduled_end")
            if raw_start is None or raw_end is None:
                continue
            b_start = _ensure_utc(raw_start) - buf_td
            b_end = _ensure_utc(raw_end) + buf_td
            label = item.get("title") or item.get("label")
        else:
            continue

        if b_end > b_start:
            normalized_busy.append(TimeWindow(start=b_start, end=b_end, label=label, is_busy=True))

    merged_busy = merge_overlapping_intervals(normalized_busy)

    available: List[TimeWindow] = []
    current_day = start_utc.astimezone(zone).date()
    end_day = end_utc.astimezone(zone).date()

    while current_day <= end_day:
        if current_day.isoweekday() in allowed_days:
            day_work_start = datetime.combine(current_day, w_start, tzinfo=zone).astimezone(timezone.utc)
            day_work_end = datetime.combine(current_day, w_end, tzinfo=zone).astimezone(timezone.utc)

            effective_start = max(day_work_start, start_utc)
            effective_end = min(day_work_end, end_utc)

            if effective_end > effective_start:
                cursor = effective_start
                for busy in merged_busy:
                    if busy.end <= cursor:
                        continue
                    if busy.start >= effective_end:
                        break

                    if busy.start > cursor:
                        free_end = min(busy.start, effective_end)
                        if free_end > cursor:
                            available.append(TimeWindow(start=cursor, end=free_end, is_busy=False))
                    cursor = max(cursor, busy.end)

                if cursor < effective_end:
                    available.append(TimeWindow(start=cursor, end=effective_end, is_busy=False))

        current_day += timedelta(days=1)

    return [w for w in available if w.duration_minutes >= max(15, buffer_minutes)]


INACTIVE_TASK_STATUSES = frozenset({"done", "completed", "cancelled"})
SLOT_QUANTUM_MINUTES = 15


def ceil_to_quarter_hour(moment: datetime | str) -> datetime:
    """Round a moment UP to the next 15-minute boundary (UTC); exact boundaries are kept."""
    dt = _ensure_utc(moment)
    if dt.second or dt.microsecond:
        dt = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
    remainder = dt.minute % SLOT_QUANTUM_MINUTES
    return dt if remainder == 0 else dt + timedelta(minutes=SLOT_QUANTUM_MINUTES - remainder)


def earliest_schedulable_start(requested_start: datetime | str, now: Optional[datetime | str] = None) -> datetime:
    """Never propose a slot in the past: max(requested start, now rounded up to 15 minutes)."""
    floor = ceil_to_quarter_hour(now if now is not None else datetime.now(timezone.utc))
    return max(_ensure_utc(requested_start), floor)


def _id_sort_key(tid: Any) -> Tuple[int, Any]:
    if tid is None:
        return (2, "")
    try:
        return (0, int(tid))
    except (ValueError, TypeError):
        return (1, str(tid))


def normalize_task_deadline(due: Any, zone: Any = None) -> Optional[datetime]:
    """Robustly parse task deadline to UTC datetime (date-only treated as end of day 23:59:59)."""
    if due is None or due == "":
        return None
    if isinstance(due, datetime):
        return _ensure_utc(due)
    z = zone or timezone.utc
    if isinstance(due, date):
        return datetime.combine(due, time(23, 59, 59), tzinfo=z).astimezone(timezone.utc)
    if isinstance(due, str):
        s = due.strip()
        if not s:
            return None
        if len(s) == 10 and s.count("-") == 2:
            try:
                return datetime.combine(date.fromisoformat(s), time(23, 59, 59), tzinfo=z).astimezone(timezone.utc)
            except Exception:
                return None
        try:
            clean_s = s.replace("Z", "+00:00")
            dt = datetime.fromisoformat(clean_s)
            if dt.tzinfo is None and zone is not None:
                dt = dt.replace(tzinfo=zone)
            return _ensure_utc(dt)
        except Exception:
            try:
                return _ensure_utc(s)
            except Exception:
                return None
    return None


def _raw_due(t: Dict[str, Any]) -> Any:
    """The most precise due value on a task: the exact due_at time, else due_date, else deadline."""
    for key in ("due_at", "due_date", "deadline"):
        if t.get(key) is not None and t.get(key) != "":
            return t[key]
    return None


def sort_tasks_for_scheduling(
    tasks: Sequence[Dict[str, Any]],
    now: Optional[datetime | str] = None,
    tz_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Sort tasks for scheduling: earliest deadline first (overdue first), ties broken by priority, duration, id."""
    if not tasks:
        return []
    zone = resolve_zone(tz_name)

    def task_sort_key(t: Dict[str, Any]) -> Tuple[int, datetime, int, int, Tuple[int, Any]]:
        due_dt = normalize_task_deadline(_raw_due(t), zone=zone)
        has_dl = 0 if due_dt is not None else 1
        dl_moment = due_dt if due_dt is not None else datetime.max.replace(tzinfo=timezone.utc)
        prio = str(t.get("priority", "medium")).lower()
        prio_rank = -PRIORITY_WEIGHTS.get(prio, 2)
        duration = int(t.get("duration_minutes") or DEFAULT_TASK_MINUTES)
        return (has_dl, dl_moment, prio_rank, duration, _id_sort_key(t.get("id")))

    return sorted(tasks, key=task_sort_key)


def allocate_task_slots(
    tasks: Sequence[Dict[str, Any]],
    available_windows: Sequence[TimeWindow],
    buffer_minutes: int = 15,
    strategy: str = "priority_first",
    dependencies: Optional[Mapping[int, Sequence[int]]] = None,
    existing_scheduled_map: Optional[Dict[int, Dict[str, Any]]] = None,
    not_before: Optional[datetime | str] = None,
    tz_name: Optional[str] = None,
    now: Optional[datetime | str] = None,
    spread_days: bool = False,
) -> Dict[str, Any]:
    """Deterministically allocate tasks into available time windows.

    Prerequisite rule: a prerequisite only blocks a task while it is a live candidate
    in this run (or already has a slot in ``existing_scheduled_map``). Prerequisites
    that are done/cancelled, or that are not among the tasks being scheduled, are
    ignored, so finishing a prerequisite unblocks its dependents.
    ``not_before`` trims every free window so no slot starts earlier than that moment.
    A task's exact ``due_at`` time wins over its ``due_date``: no slot may end after it.
    ``spread_days`` places each task on the least-loaded day (in ``tz_name``) that still meets its deadline,
    instead of packing everything into the earliest free window.

    Tasks are prioritized by:
      1. Topological dependency prerequisites (parents must finish before children start)
      2. Earliest deadline first (overdue tasks first; no-deadline tasks last)
      3. Priority weight (urgent > high > medium > low)
      4. Duration (shorter tasks first)
      5. ID ascending
    """
    zone = resolve_zone(tz_name)
    if not tasks:
        return {
            "scheduled": [],
            "unassigned": [],
            "conflicts": [],
            "summary": "No tasks provided for scheduling.",
        }

    dep_map: Dict[int, List[int]] = {}
    if dependencies:
        for dep_k, dep_v in dependencies.items():
            dep_map[dep_k] = list(dep_v)
    for t in tasks:
        tid = t.get("id")
        if tid is not None and t.get("depends_on"):
            dep_map.setdefault(int(tid), []).extend([int(x) for x in t["depends_on"]])

    scheduled_map: Dict[int, Dict[str, Any]] = {}
    if existing_scheduled_map:
        for sched_k, sched_data in existing_scheduled_map.items():
            scheduled_map[sched_k] = {
                "scheduled_start": _ensure_utc(sched_data["scheduled_start"]),
                "scheduled_end": _ensure_utc(sched_data["scheduled_end"]),
            }

    candidate_ids = {int(t["id"]) for t in tasks if t.get("id") is not None}
    inactive_ids = {
        int(t["id"]) for t in tasks
        if t.get("id") is not None and str(t.get("status") or "").lower() in INACTIVE_TASK_STATUSES
    }

    def live_prereqs(task_id: Any) -> List[int]:
        if task_id is None:
            return []
        return [
            p for p in dep_map.get(int(task_id), [])
            if p in scheduled_map or (p in candidate_ids and p not in inactive_ids)
        ]

    remaining_tasks = list(tasks)
    floor = _ensure_utc(not_before) if not_before is not None else None
    if now is not None:
        now_floor = ceil_to_quarter_hour(now)
        floor = max(floor, now_floor) if floor is not None else now_floor
    free_blocks: List[List[datetime]] = []
    for w in available_windows:
        w_start = max(w.start, floor) if floor else w.start
        if w.end > w_start:
            free_blocks.append([w_start, w.end])

    scheduled: List[Dict[str, Any]] = []
    unassigned: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    buf_delta = timedelta(minutes=buffer_minutes)
    day_load: Dict[date, int] = {}

    while remaining_tasks:
        ready_tasks = []
        for t in remaining_tasks:
            if all(p in scheduled_map for p in live_prereqs(t.get("id"))):
                ready_tasks.append(t)

        if not ready_tasks:
            for t in remaining_tasks:
                unassigned.append({
                    "task_id": t.get("id"),
                    "title": t.get("title"),
                    "priority": t.get("priority", "medium"),
                    "duration_minutes": int(t.get("duration_minutes") or DEFAULT_TASK_MINUTES),
                    "due_date": str(t.get("due_date")) if t.get("due_date") else None,
                    "reason": "Prerequisite dependencies not satisfied or could not be scheduled.",
                })
            break

        task = sort_tasks_for_scheduling(ready_tasks, now=floor, tz_name=tz_name)[0]
        remaining_tasks.remove(task)

        duration_min = int(task.get("duration_minutes") or DEFAULT_TASK_MINUTES)
        needed_delta = timedelta(minutes=duration_min)

        raw_due_val = _raw_due(task)
        due_limit = normalize_task_deadline(raw_due_val, zone=zone)

        tid = task.get("id")
        prereqs = live_prereqs(tid)
        if prereqs:
            earliest_allowed_start = max(scheduled_map[p]["scheduled_end"] + buf_delta for p in prereqs)
        else:
            earliest_allowed_start = datetime.min.replace(tzinfo=timezone.utc)

        placed = False
        earliest_candidate_start: Optional[datetime] = None

        candidates: List[Tuple[int, datetime, datetime]] = []
        for i, block in enumerate(free_blocks):
            b_start, b_end = block[0], block[1]
            slot_start = max(b_start, earliest_allowed_start)
            if floor is not None:
                slot_start = max(slot_start, floor)
            slot_end = slot_start + needed_delta

            if slot_end > b_end:
                continue

            if earliest_candidate_start is None:
                earliest_candidate_start = slot_start

            if due_limit and slot_end > due_limit:
                if not any(c.get("task_id") == task.get("id") for c in conflicts):
                    conflicts.append({
                        "task_id": task.get("id"),
                        "title": task.get("title"),
                        "due_date": str(raw_due_val) if raw_due_val is not None else None,
                        "earliest_available": slot_start.isoformat(),
                        "issue": "Cannot be scheduled before deadline with current calendar load.",
                    })
                break  # blocks are chronological: every later block is past the due time too
            candidates.append((i, slot_start, slot_end))
            if not spread_days:
                break

        placed = bool(candidates)
        if candidates:
            if spread_days:
                candidates.sort(key=lambda c: (day_load.get(c[1].astimezone(zone).date(), 0), c[1]))
            i, slot_start, slot_end = candidates[0]
            b_start, b_end = free_blocks[i][0], free_blocks[i][1]
            scheduled.append({
                "task_id": task.get("id"),
                "title": task.get("title"),
                "domain": task.get("domain", "general"),
                "priority": task.get("priority", "medium"),
                "duration_minutes": duration_min,
                "scheduled_start": slot_start.isoformat(),
                "scheduled_end": slot_end.isoformat(),
                "has_deadline": due_limit is not None,
            })
            day_key = slot_start.astimezone(zone).date()
            day_load[day_key] = day_load.get(day_key, 0) + duration_min

            if tid is not None:
                scheduled_map[int(tid)] = {
                    "scheduled_start": slot_start,
                    "scheduled_end": slot_end,
                }

            new_pieces: List[List[datetime]] = []
            if slot_start > b_start and (slot_start - b_start).total_seconds() >= max(15, buffer_minutes) * 60:
                new_pieces.append([b_start, slot_start])

            after_start = slot_end + buf_delta
            if after_start < b_end and (b_end - after_start).total_seconds() >= max(15, buffer_minutes) * 60:
                new_pieces.append([after_start, b_end])

            free_blocks[i:i + 1] = new_pieces

        if not placed:
            raw_due = raw_due_val
            if due_limit:
                if not any(c.get("task_id") == task.get("id") for c in conflicts):
                    conflicts.append({
                        "task_id": task.get("id"),
                        "title": task.get("title"),
                        "due_date": str(raw_due) if raw_due is not None else None,
                        "earliest_available": earliest_candidate_start.isoformat() if earliest_candidate_start else None,
                        "issue": "Cannot be scheduled before deadline with current calendar load.",
                    })
                unassigned.append({
                    "task_id": task.get("id"),
                    "title": task.get("title"),
                    "priority": task.get("priority", "medium"),
                    "duration_minutes": duration_min,
                    "due_date": str(raw_due) if raw_due is not None else None,
                    "reason": "Cannot be scheduled before deadline with current calendar load.",
                })
            else:
                unassigned.append({
                    "task_id": task.get("id"),
                    "title": task.get("title"),
                    "priority": task.get("priority", "medium"),
                    "duration_minutes": duration_min,
                    "due_date": str(raw_due) if raw_due is not None else None,
                    "reason": "Insufficient free time windows within working hours or before deadline.",
                })

    # De-duplicate unassigned and conflicts by task_id; exclude already scheduled tasks
    scheduled_ids = {s["task_id"] for s in scheduled if s.get("task_id") is not None}
    deduped_unassigned: List[Dict[str, Any]] = []
    seen_unassigned: set = set()
    for u in unassigned:
        t_id = u.get("task_id")
        if t_id is not None:
            if t_id in scheduled_ids or t_id in seen_unassigned:
                continue
            seen_unassigned.add(t_id)
        deduped_unassigned.append(u)
    unassigned = deduped_unassigned

    deduped_conflicts: List[Dict[str, Any]] = []
    seen_conflicts: set = set()
    for c in conflicts:
        t_id = c.get("task_id")
        if t_id is not None:
            if t_id in scheduled_ids or t_id in seen_conflicts:
                continue
            seen_conflicts.add(t_id)
        deduped_conflicts.append(c)
    conflicts = deduped_conflicts

    n_sched = len(scheduled)
    n_unplaced = len(unassigned)
    if n_unplaced == 0:
        summary_text = f"Scheduled {n_sched} tasks successfully."
    else:
        n_conf = len(conflicts)
        if n_conf == n_unplaced:
            dl_text = (
                "1 task could not be placed before its deadline"
                if n_conf == 1
                else f"{n_conf} tasks could not be placed before their deadlines"
            )
            summary_text = (
                f"Scheduled {n_sched} tasks successfully "
                f"({n_unplaced} not placed: {dl_text})."
            )
        elif n_conf == 0:
            summary_text = f"Scheduled {n_sched} tasks successfully ({n_unplaced} not placed)."
        else:
            other_cnt = n_unplaced - n_conf
            dl_text = (
                "1 before deadline"
                if n_conf == 1
                else f"{n_conf} before deadline"
            )
            summary_text = (
                f"Scheduled {n_sched} tasks successfully "
                f"({n_unplaced} not placed: {dl_text}, {other_cnt} unassigned)."
            )

    return {
        "scheduled": scheduled,
        "unassigned": unassigned,
        "conflicts": conflicts,
        "summary": summary_text,
    }


__all__ = [
    "PRIORITY_WEIGHTS",
    "TimeWindow",
    "_ensure_utc",
    "_parse_time_str",
    "merge_overlapping_intervals",
    "get_available_windows",
    "allocate_task_slots",
    "sort_tasks_for_scheduling",
    "ceil_to_quarter_hour",
    "earliest_schedulable_start",
    "find_slipped_tasks",
    "replan_slipped_tasks",
    "detect_schedule_conflicts",
    "estimate_task_effort_hours",
    "check_proactive_cognitive_conflicts",
]
