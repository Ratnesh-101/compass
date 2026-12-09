"""
Compass — Fast outcome-only simulation for the Week Rehearsal fix search.

The fix search only needs, per simulated run, which tasks miss, the first break day and which
not-due tasks stay unplaced. ``simulate_one_run`` builds full allocation dicts (ISO strings,
conflicts, summaries) for that, which is most of the search's time. ``FastRunner`` reproduces the
exact placement rules of ``allocate_task_slots`` (spread_days=False) on integer microseconds,
reusing each run's chunk structure across search states. Results are identical to
``simulate_one_run``; ``supports`` says when the fast path applies (otherwise callers fall back).
"""

from __future__ import annotations

import heapq
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from backend.services.cognitive_conflicts import _ensure_utc
from backend.services.rehearsal_chunks import _expand_run_tasks_into_chunks
from backend.services.scheduler import (
    DEFAULT_TASK_MINUTES,
    INACTIVE_TASK_STATUSES,
    PRIORITY_WEIGHTS,
    TimeWindow,
    _id_sort_key,
    _raw_due,
    ceil_to_quarter_hour,
    normalize_task_deadline,
)

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_US = timedelta(microseconds=1)
_NO_DEADLINE = 1 << 62
_MIN_START = -(1 << 62)


def _us(dt: datetime) -> int:
    return (dt - _EPOCH) // _US


class FastRunner:
    """Outcome-only replica of chunk + allocate + score for one search context (fixed runs and deps)."""

    def __init__(self, precomputed_runs: Sequence[Sequence[Mapping[str, Any]]], *, dependencies: Optional[Mapping[int, Sequence[int]]],
                 existing: Mapping[int, Mapping[str, Any]], buffer_minutes: int, now_utc: datetime, zone: Any,
                 now_local_date: date, horizon_end_date: date) -> None:
        self.runs = precomputed_runs
        self.dependencies = dependencies
        self.existing_end = {int(k): _us(_ensure_utc(v["scheduled_end"])) for k, v in existing.items()}
        self.buf = int(buffer_minutes) * 60_000_000
        self.min_block = max(15, int(buffer_minutes)) * 60 * 1_000_000
        self.floor = _us(ceil_to_quarter_hour(now_utc))
        self.zone, self.now_local_date, self.horizon_end_date = zone, now_local_date, horizon_end_date
        self._chunk_cache: Dict[Tuple[int, int], Any] = {}

    @staticmethod
    def supports(tasks: Sequence[Mapping[str, Any]], spread_days: bool) -> bool:
        """Every task has a distinct integer id and the search packs (no spread_days)."""
        if spread_days:
            return False
        ids = []
        for t in tasks:
            tid = t.get("id")
            if isinstance(tid, bool) or not isinstance(tid, int):
                return False
            ids.append(tid)
        return len(set(ids)) == len(ids)

    def _chunks(self, run_idx: int, chunk_cap: int) -> Any:
        key = (run_idx, chunk_cap)
        cached = self._chunk_cache.get(key)
        if cached is not None:
            return cached
        run_tasks = [dict(t) for t in self.runs[run_idx]]
        chunk_tasks, sim_deps, sim_id_meta, expected = _expand_run_tasks_into_chunks(run_tasks, dependencies=self.dependencies, chunk_cap=chunk_cap)
        key_to_task = {t["id"]: i for i, t in enumerate(run_tasks)}
        rows = []
        for c in chunk_tasks:
            sid = c["id"]
            meta = sim_id_meta[sid]
            rows.append((
                sid, key_to_task[meta[0]], int(c.get("duration_minutes") or DEFAULT_TASK_MINUTES) * 60_000_000,
                -PRIORITY_WEIGHTS.get(str(c.get("priority", "medium")).lower(), 2),
                int(c.get("duration_minutes") or DEFAULT_TASK_MINUTES), _id_sort_key(sid),
                str(c.get("status") or "").lower() in INACTIVE_TASK_STATUSES,
            ))
        by_part = {(meta[0], meta[2]): sid for sid, meta in sim_id_meta.items()}
        pred = {sid: by_part[(meta[0], meta[2] - 1)] for sid, meta in sim_id_meta.items() if meta[2] > 1}
        dep_map = {int(k): [int(p) for p in v] for k, v in sim_deps.items()}
        expected_by_task = [expected[t["id"]] for t in run_tasks]
        cached = (rows, dep_map, pred, expected_by_task)
        self._chunk_cache[key] = cached
        return cached

    def outcome(self, run_idx: int, *, chunk_cap: int, blocks: Sequence[Tuple[int, int]],
                task_due: Sequence[Optional[int]], task_counts: Sequence[bool], task_due_date: Sequence[Optional[date]],
                ) -> Tuple[List[Any], Optional[date], List[Any]]:
        rows, dep_map, pred, expected_by_task = self._chunks(run_idx, chunk_cap)
        n = len(rows)
        candidate = {r[0] for r in rows}
        inactive = {r[0] for r in rows if r[6]}
        sched_end: Dict[int, int] = dict(self.existing_end)
        chunk_parents = set(pred.values())
        blocking, dependents = [], {}
        for idx, r in enumerate(rows):
            b = [p for p in dep_map.get(r[0], ()) if p in candidate and p not in inactive]
            blocking.append(b)
            for p in set(b):
                dependents.setdefault(p, []).append(idx)
        heap: List[Tuple[Any, int]] = []
        queued = [False] * n

        def _key(idx: int) -> Tuple[Any, ...]:
            r = rows[idx]
            due = task_due[r[1]]
            return (0 if due is not None else 1, due if due is not None else _NO_DEADLINE, r[3], r[4], r[5])

        def _queue(idx: int) -> None:
            if not queued[idx] and all(p in sched_end for p in blocking[idx]):
                queued[idx] = True
                heapq.heappush(heap, (_key(idx), idx))

        for idx in range(n):
            _queue(idx)
        floor = self.floor
        free = [(max(s, floor), e, None, False) for s, e in blocks if e > max(s, floor)]
        placed_count = [0] * len(expected_by_task)
        last_end: List[Optional[int]] = [None] * len(expected_by_task)
        remaining = n
        while remaining and heap:
            _, idx = heapq.heappop(heap)
            remaining -= 1
            sid, tix, dur, _, _, _, _ = rows[idx]
            due = task_due[tix]
            pred_chunk = pred.get(sid)
            link_end = sched_end.get(pred_chunk) if pred_chunk is not None else None
            earliest = _MIN_START
            for p in dep_map.get(sid, ()):
                if p in sched_end:
                    earliest = max(earliest, sched_end[p] + (0 if p == pred_chunk else self.buf))
            chosen = None
            for i, (raw_start, b_end, buf_tid, chunk_only) in enumerate(free):
                cont = pred_chunk is not None and buf_tid == pred_chunk and link_end is not None
                if chunk_only and not cont:
                    continue
                slot_start = max(link_end if cont else raw_start, earliest, floor)
                slot_end = slot_start + dur
                if slot_end > b_end:
                    continue
                if due is not None and slot_end > due:
                    break
                chosen = (i, slot_start, slot_end)
                break
            if chosen is None:
                continue
            i, slot_start, slot_end = chosen
            raw_start, b_end, raw_buf_tid, raw_chunk_only = free[i]
            sched_end[sid] = slot_end
            placed_count[tix] += 1
            last_end[tix] = slot_end if last_end[tix] is None else max(last_end[tix], slot_end)
            for d in dependents.get(sid, ()):
                _queue(d)
            pieces = []
            if slot_start > raw_start and slot_start - raw_start >= self.min_block:
                pieces.append((raw_start, slot_start, raw_buf_tid, raw_chunk_only))
            after = slot_end + self.buf
            if after < b_end and b_end - after >= self.min_block:
                pieces.append((after, b_end, sid, False))
            elif sid in chunk_parents and b_end > slot_end:
                pieces.append((after, b_end, sid, True))
            free[i:i + 1] = pieces

        missed, break_days, unplaced_later = [], [], []
        run_tasks = self.runs[run_idx]
        for tix, t in enumerate(run_tasks):
            fully = placed_count[tix] >= expected_by_task[tix]
            if not task_counts[tix]:
                if not fully:
                    unplaced_later.append(t["id"])
                continue
            if not fully or last_end[tix] > task_due[tix]:
                missed.append(t["id"])
                break_days.append(max(task_due_date[tix], self.now_local_date))
        return missed, (min(break_days) if break_days else None), unplaced_later

    def state_inputs(self, tasks_for_state: Sequence[Mapping[str, Any]], windows: Sequence[TimeWindow]) -> Dict[str, Any]:
        """Per-state integer inputs: free blocks and each task's deadline (shared by all runs of the state)."""
        due_us, counts, due_dates = [], [], []
        for t in tasks_for_state:
            dl = normalize_task_deadline(_raw_due(dict(t)), zone=self.zone)
            due_us.append(_us(dl) if dl is not None else None)
            local = dl.astimezone(self.zone).date() if dl is not None else None
            due_dates.append(local)
            counts.append(local is not None and local <= self.horizon_end_date)
        return {"blocks": [(_us(w.start), _us(w.end)) for w in windows], "task_due": due_us, "task_counts": counts, "task_due_date": due_dates}


__all__ = ["FastRunner"]
