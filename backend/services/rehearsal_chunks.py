"""
Compass — Week Rehearsal chunking: split long tasks into dependency-chained chunks and map
scheduler output back to real tasks. Pure functions used by ``rehearsal_sim``.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from backend.services.scheduler import TimeWindow

MIN_CHUNK_MINUTES = 15


def _task_crn_key(task: Mapping[str, Any], fallback_idx: int) -> str:
    """Stable identifier for CRN; uses task id whenever present so order never affects draws."""
    tid = task.get("id")
    if tid is not None:
        return f"id:{tid}"
    return f"anon:{fallback_idx}:{task.get('title') or ''}"


def _try_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _split_duration_into_chunks(total_minutes: int, max_chunk_minutes: int, min_chunk_minutes: int = MIN_CHUNK_MINUTES) -> List[int]:
    """Split a duration into chunks <= max_chunk_minutes without tiny remainders below min_chunk_minutes."""
    total, cap = max(1, int(total_minutes)), max(1, int(max_chunk_minutes))
    if total <= cap:
        return [total]
    n = math.ceil(total / cap)
    if total >= n * min_chunk_minutes and cap >= 2 * min_chunk_minutes:
        rem = total - cap * (n - 1)
        chunks = [cap] * (n - 1) + [rem]
        if rem < min_chunk_minutes:
            need = min_chunk_minutes - rem
            chunks[-2] -= need
            chunks[-1] += need
        return chunks
    base, extra = divmod(total, n)
    return [base + (1 if i < extra else 0) for i in range(n)]


def _compute_chunk_cap(windows: Sequence[TimeWindow], max_chunk_minutes: int) -> int:
    cap = max(1, int(max_chunk_minutes))
    longest = max((w.duration_minutes for w in windows), default=0)
    return min(cap, longest) if longest > 0 else cap


def _expand_run_tasks_into_chunks(
    run_tasks: Sequence[Mapping[str, Any]], *, dependencies: Optional[Mapping[int, Sequence[int]]], chunk_cap: int,
) -> Tuple[List[Dict[str, Any]], Dict[int, List[int]], Dict[int, Tuple[Any, Any, int, int]], Dict[Any, int]]:
    """Split oversized durations into dependency-chained chunks in canonical task-key order."""
    used_ids = {
        i for i in (
            [_try_int(t.get("id")) for t in run_tasks]
            + [_try_int(p) for t in run_tasks for p in (t.get("depends_on") or [])]
            + ([_try_int(k) for k in dependencies] if dependencies else [])
            + ([_try_int(v) for vals in dependencies.values() for v in vals] if dependencies else [])
        ) if i is not None
    }
    next_id = max(used_ids, default=0) + 1
    indexed = sorted(
        (
            ((0, _try_int(t.get("id"))) if _try_int(t.get("id")) is not None else (1, _task_crn_key(t, idx)), idx, t)
            for idx, t in enumerate(run_tasks)
        ),
        key=lambda item: (item[0], item[1]),
    )
    chunk_tasks: List[Dict[str, Any]] = []
    sim_id_meta: Dict[int, Tuple[Any, Any, int, int]] = {}
    expected_parts: Dict[Any, int] = {}
    first_chunk, last_chunk, chains = {}, {}, []
    for _, idx, t in indexed:
        real_id, int_id = t.get("id"), _try_int(t.get("id"))
        task_key = real_id if real_id is not None else _task_crn_key(t, idx)
        durations = _split_duration_into_chunks(int(t["duration_minutes"]), chunk_cap)
        parts = len(durations)
        expected_parts[task_key] = parts
        if parts == 1:
            sim_ids: List[Optional[int]] = [int_id]
        else:
            head = int_id if int_id is not None else next_id
            if int_id is None:
                next_id += 1
            sim_ids = [head] + list(range(next_id, next_id + parts - 1))
            next_id += parts - 1
            chains.append([sid for sid in sim_ids if sid is not None])
        if int_id is not None and sim_ids[0] is not None and sim_ids[-1] is not None:
            first_chunk[int_id], last_chunk[int_id] = sim_ids[0], sim_ids[-1]
        for part_num, (sid, dur) in enumerate(zip(sim_ids, durations), start=1):
            c = dict(t)
            c["id"], c["duration_minutes"] = sid, dur
            c.pop("depends_on", None)
            chunk_tasks.append(c)
            if sid is not None:
                sim_id_meta[sid] = (task_key, real_id, part_num, parts)

    sim_deps: Dict[int, List[int]] = {}

    def _add_prereqs(target_id: Optional[int], prereqs: Sequence[Any]) -> None:
        tc = first_chunk.get(target_id) if target_id is not None else None
        if tc is None:
            return
        bucket = sim_deps.setdefault(tc, [])
        for raw_p in prereqs:
            pid = _try_int(raw_p)
            if pid is not None:
                mapped = last_chunk.get(pid, pid)
                if mapped not in bucket:
                    bucket.append(mapped)

    if dependencies:
        for k, vals in dependencies.items():
            _add_prereqs(_try_int(k), vals)
    for t in run_tasks:
        if t.get("depends_on"):
            _add_prereqs(_try_int(t.get("id")), t["depends_on"])
    for chain in chains:
        for prev_id, nxt_id in zip(chain, chain[1:]):
            bucket = sim_deps.setdefault(nxt_id, [])
            if prev_id not in bucket:
                bucket.append(prev_id)
    return chunk_tasks, sim_deps, sim_id_meta, expected_parts


def _remap_allocation_to_real_tasks(
    allocation: Mapping[str, Any], sim_id_meta: Mapping[int, Tuple[Any, Any, int, int]], tasks: Sequence[Mapping[str, Any]],
) -> Tuple[Dict[str, Any], Dict[Any, List[Dict[str, Any]]]]:
    """Translate chunked scheduler output back to real task_ids with part/parts metadata."""
    anon_lookup = {str(t.get("title") or ""): (_task_crn_key(t, i), None) for i, t in enumerate(tasks) if t.get("id") is None}
    domain_by_key = {(t.get("id") if t.get("id") is not None else _task_crn_key(t, i)): str(t.get("domain") or "general").lower().strip() for i, t in enumerate(tasks)}

    def _meta(row: Mapping[str, Any]) -> Tuple[Any, Any, int, int]:
        sid = _try_int(row.get("task_id"))
        if sid is not None and sid in sim_id_meta:
            return sim_id_meta[sid]
        tk, rid = anon_lookup.get(str(row.get("title") or ""), (str(row.get("title") or ""), row.get("task_id")))
        return tk, rid, 1, 1

    scheduled_by_key: Dict[Any, List[Dict[str, Any]]] = {}
    remapped_scheduled: List[Dict[str, Any]] = []
    for s in allocation.get("scheduled", []):
        tk, rid, part, parts = _meta(s)
        item = {**s, "task_id": rid, "part": part, "parts": parts}
        scheduled_by_key.setdefault(tk, []).append(item)
        remapped_scheduled.append(item)

    unassigned_map: Dict[Any, Dict[str, Any]] = {}
    for u in allocation.get("unassigned", []):
        tk, rid, part, parts = _meta(u)
        if tk not in unassigned_map:
            unassigned_map[tk] = {**u, "task_id": rid, "domain": domain_by_key.get(tk, "general"), "parts": parts, "unplaced_parts": [part]}
        else:
            unassigned_map[tk]["duration_minutes"] = int(unassigned_map[tk].get("duration_minutes") or 0) + int(u.get("duration_minutes") or 0)
            if part not in unassigned_map[tk]["unplaced_parts"]:
                unassigned_map[tk]["unplaced_parts"].append(part)
    for entry in unassigned_map.values():
        entry["unplaced_parts"].sort()

    conflicts, seen_c = [], set()
    for c in allocation.get("conflicts", []):
        tk, rid, _, _ = _meta(c)
        if tk not in seen_c:
            seen_c.add(tk)
            conflicts.append({**c, "task_id": rid})

    return {"scheduled": remapped_scheduled, "unassigned": list(unassigned_map.values()), "conflicts": conflicts, "summary": allocation.get("summary", "")}, scheduled_by_key


def _chunk_predecessors(sim_id_meta: Mapping[int, Tuple[Any, Any, int, int]]) -> Dict[int, int]:
    """Map each chunk's sim id to the previous chunk of the same task (no buffer is needed between them)."""
    by_part = {(meta[0], meta[2]): sid for sid, meta in sim_id_meta.items()}
    return {
        sid: by_part[(meta[0], meta[2] - 1)]
        for sid, meta in sim_id_meta.items()
        if meta[2] > 1 and (meta[0], meta[2] - 1) in by_part
    }
