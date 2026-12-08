"""
Compass — Deterministic Monte Carlo Week Rehearsal Simulator.

Pure Python, zero-DB, zero-LLM, zero-network simulator built over ``allocate_task_slots``.
Uses Common Random Numbers (CRN) keyed strictly by ``(seed, run_index, task_id)`` via SHA-256
so candidate plans can be compared run-by-run without list-order or neighbour interference.

All default duration-overrun distributions in this module are hand-set PRIORS
(labeled ``PRIOR``) pending empirical calibration from observed task_events.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from backend.services.cognitive_conflicts import _ensure_utc
from backend.services.scheduler import (
    DEFAULT_TASK_MINUTES,
    TimeWindow,
    _raw_due,
    allocate_task_slots,
    normalize_task_deadline,
)
from backend.services.user_timezone import resolve_timezone_name, resolve_zone

# 90% two-sided normal quantile Phi^-1(0.95) for Wilson score interval
_WILSON_Z_90 = 1.6448536269514722

DEFAULT_REHEARSAL_RUNS = 200
MAX_REHEARSAL_RUNS = 500
MAX_REHEARSAL_TASKS = 40
DEFAULT_MAX_CHUNK_MINUTES = 120
MIN_CHUNK_MINUTES = 15
PRIOR_CALIBRATION_SOURCE = "prior"
HISTORY_CALIBRATION_SOURCE = "history"


@dataclass(frozen=True)
class DomainOverrunPrior:
    """Triangular duration-multiplier prior (low, mode, high) for a task domain."""

    low: float
    mode: float
    high: float
    source: str = PRIOR_CALIBRATION_SOURCE

    def sample(self, u: float) -> float:
        """Inverse-CDF sample from Triangular(low, mode, high) for u in [0, 1)."""
        u_clamped = min(max(float(u), 0.0), 0.9999999999999999)
        if self.high <= self.low:
            return self.low
        c = (self.mode - self.low) / (self.high - self.low)
        c = min(max(c, 0.0), 1.0)
        if u_clamped < c:
            return self.low + math.sqrt(u_clamped * (self.high - self.low) * (self.mode - self.low))
        return self.high - math.sqrt((1.0 - u_clamped) * (self.high - self.low) * (self.high - self.mode))


# Hand-set engineering/academic duration-overrun PRIORS (not yet empirically calibrated).
# Coding and hackathon tasks have heavier right tails than routine general tasks.
DEFAULT_DOMAIN_OVERRUN_PRIORS: Dict[str, DomainOverrunPrior] = {
    "hackathon": DomainOverrunPrior(low=0.90, mode=1.25, high=1.85, source=PRIOR_CALIBRATION_SOURCE),
    "code": DomainOverrunPrior(low=0.90, mode=1.15, high=1.65, source=PRIOR_CALIBRATION_SOURCE),
    "coursework": DomainOverrunPrior(low=0.90, mode=1.10, high=1.50, source=PRIOR_CALIBRATION_SOURCE),
    "general": DomainOverrunPrior(low=0.85, mode=1.00, high=1.35, source=PRIOR_CALIBRATION_SOURCE),
    "other": DomainOverrunPrior(low=0.90, mode=1.10, high=1.50, source=PRIOR_CALIBRATION_SOURCE),
}

OverrunSpec = Union[DomainOverrunPrior, Mapping[str, float], Tuple[float, float, float], Sequence[float], Callable[[float], float], float, int]


def draw_unit_uniform(seed: Union[int, str], run_index: int, task_key: Any) -> float:
    """Deterministically map ``(seed, run_index, task_key)`` to ``[0.0, 1.0)`` via SHA-256.

    Never calls Python's salted ``hash()``, and never depends on other tasks or list ordering.
    """
    payload = f"{seed}:{run_index}:{task_key}".encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def _sample_multiplier(spec: OverrunSpec, u: float) -> float:
    """Evaluate a domain overrun specification at uniform quantile ``u``."""
    if isinstance(spec, DomainOverrunPrior):
        return max(0.1, spec.sample(u))
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        return max(0.1, float(spec))
    if callable(spec):
        return max(0.1, float(spec(u)))
    if isinstance(spec, Mapping):
        low = float(spec.get("low", 1.0))
        mode = float(spec.get("mode", low))
        high = float(spec.get("high", mode))
        return max(0.1, DomainOverrunPrior(low=low, mode=mode, high=high).sample(u))
    if isinstance(spec, tuple) and len(spec) == 3:
        low, mode, high = (float(spec[0]), float(spec[1]), float(spec[2]))
        return max(0.1, DomainOverrunPrior(low=low, mode=mode, high=high).sample(u))
    if isinstance(spec, Sequence) and not isinstance(spec, (str, bytes)) and len(spec) > 0:
        idx = min(int(min(max(u, 0.0), 0.9999999999999999) * len(spec)), len(spec) - 1)
        return max(0.1, float(spec[idx]))
    return 1.0


def wilson_interval_90(successes: int, total: int) -> Tuple[float, float]:
    """Compute the 90% Wilson score confidence interval ``(low, high)`` for ``successes / total``."""
    if total <= 0:
        return (0.0, 0.0)
    z = _WILSON_Z_90
    z2 = z * z
    n = float(total)
    p = min(max(float(successes) / n, 0.0), 1.0)
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p)) / n + z2 / (4.0 * n * n))) / denom
    return (round(max(0.0, center - half), 6), round(min(1.0, center + half), 6))


def _task_crn_key(task: Mapping[str, Any], fallback_idx: int) -> str:
    """Stable identifier for CRN; uses task id whenever present so order never affects draws."""
    tid = task.get("id")
    if tid is not None:
        return f"id:{tid}"
    return f"anon:{fallback_idx}:{task.get('title') or ''}"


def _normalize_windows(free_windows: Sequence[Union[TimeWindow, Mapping[str, Any]]]) -> List[TimeWindow]:
    """Normalize TimeWindow objects or start/end dicts into sorted TimeWindow instances."""
    out: List[TimeWindow] = []
    for w in free_windows:
        if isinstance(w, TimeWindow):
            if w.end > w.start:
                out.append(w)
        elif isinstance(w, Mapping):
            raw_start = w.get("start") or w.get("scheduled_start")
            raw_end = w.get("end") or w.get("scheduled_end")
            if raw_start is not None and raw_end is not None:
                tw = TimeWindow(start=raw_start, end=raw_end, label=w.get("label"), is_busy=False)
                if tw.end > tw.start:
                    out.append(tw)
    out.sort(key=lambda item: item.start)
    return out


def _task_base_minutes(task: Mapping[str, Any]) -> int:
    raw = task.get("duration_minutes")
    if raw is not None:
        try:
            val = int(round(float(raw)))
            if val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return DEFAULT_TASK_MINUTES


def _build_single_run_tasks(
    tasks: Sequence[Mapping[str, Any]],
    priors: Mapping[str, OverrunSpec],
    seed: Union[int, str],
    run_index: int,
) -> List[Dict[str, Any]]:
    """Build task copies with CRN-perturbed durations for one simulation run."""
    run_tasks: List[Dict[str, Any]] = []
    default_spec = priors.get("general") or DEFAULT_DOMAIN_OVERRUN_PRIORS["general"]
    for idx, t in enumerate(tasks):
        domain = str(t.get("domain") or "general").lower().strip()
        spec = priors.get(domain, default_spec)
        u = draw_unit_uniform(seed, run_index, _task_crn_key(t, idx))
        mult = _sample_multiplier(spec, u)
        base_min = _task_base_minutes(t)
        sim_min = max(1, int(round(base_min * mult)))
        copy_t = dict(t)
        copy_t["duration_minutes"] = sim_min
        run_tasks.append(copy_t)
    return run_tasks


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


def _evaluate_run_misses(
    tasks: Sequence[Mapping[str, Any]], scheduled_by_task_key: Mapping[Any, Sequence[Mapping[str, Any]]],
    expected_parts_by_key: Mapping[Any, int], *, zone: Any, now_local_date: date, last_window_local_date: date,
) -> Tuple[List[Any], Optional[date]]:
    """Return ``(missed_task_keys, first_break_day)`` for one simulated run."""
    missed_keys, break_days = [], []
    for idx, t in enumerate(tasks):
        tid = t.get("id")
        task_key = tid if tid is not None else _task_crn_key(t, idx)
        placed_slots = scheduled_by_task_key.get(task_key, [])
        expected_parts = expected_parts_by_key.get(task_key, 1)
        due_limit = normalize_task_deadline(_raw_due(dict(t)), zone=zone)
        is_miss = len(placed_slots) < expected_parts
        if not is_miss and due_limit is not None:
            is_miss = max(_ensure_utc(slot["scheduled_end"]) for slot in placed_slots) > due_limit
        if is_miss:
            missed_keys.append(task_key)
            break_days.append(max(due_limit.astimezone(zone).date(), now_local_date) if due_limit is not None else last_window_local_date)
    return missed_keys, (min(break_days) if break_days else None)


def _resolve_calibration_source(overrun_distributions: Optional[Mapping[str, OverrunSpec]], calibration_source: Optional[str]) -> str:
    if calibration_source:
        return str(calibration_source)
    if overrun_distributions:
        for spec in overrun_distributions.values():
            if isinstance(spec, DomainOverrunPrior) and spec.source != PRIOR_CALIBRATION_SOURCE:
                return spec.source
    return PRIOR_CALIBRATION_SOURCE


def run_rehearsal_simulation(
    tasks: Sequence[Mapping[str, Any]], free_windows: Sequence[Union[TimeWindow, Mapping[str, Any]]], *,
    dependencies: Optional[Mapping[int, Sequence[int]]] = None, now: Optional[Union[datetime, str]] = None,
    tz_name: Optional[str] = None, runs: int = DEFAULT_REHEARSAL_RUNS, seed: Union[int, str] = 42,
    overrun_distributions: Optional[Mapping[str, OverrunSpec]] = None, calibration_source: Optional[str] = None,
    buffer_minutes: int = 15, spread_days: bool = False, horizon_days: int = 7, max_chunk_minutes: int = DEFAULT_MAX_CHUNK_MINUTES,
) -> Dict[str, Any]:
    """Run deterministic Monte Carlo simulation over ``allocate_task_slots``."""
    if runs < 1:
        raise ValueError("runs must be >= 1")

    safe_tz = resolve_timezone_name(tz_name)
    zone = resolve_zone(safe_tz)
    now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_local_date = now_utc.astimezone(zone).date()

    windows = _normalize_windows(free_windows)
    last_window_local_date = max(w.end.astimezone(zone).date() for w in windows) if windows else (now_local_date + timedelta(days=max(0, horizon_days - 1)))

    priors: Dict[str, OverrunSpec] = dict(DEFAULT_DOMAIN_OVERRUN_PRIORS)
    if overrun_distributions:
        for k, v in overrun_distributions.items():
            priors[str(k).lower().strip()] = v

    task_keys: List[Tuple[Any, Mapping[str, Any]]] = [
        (t.get("id") if t.get("id") is not None else _task_crn_key(t, idx), t)
        for idx, t in enumerate(tasks)
    ]
    miss_counts: Dict[Any, int] = {key: 0 for key, _ in task_keys}
    break_day_counts: Dict[date, int] = {}
    success_count = 0
    failing_runs: List[Tuple[int, Optional[date], int, Dict[str, Any]]] = []
    first_run_record: Optional[Tuple[int, Optional[date], Dict[str, Any]]] = None

    chunk_cap = _compute_chunk_cap(windows, max_chunk_minutes)
    resolved_source = _resolve_calibration_source(overrun_distributions, calibration_source)

    for run_idx in range(runs):
        run_tasks = _build_single_run_tasks(tasks, priors, seed, run_idx)
        chunk_tasks, sim_deps, sim_id_meta, expected_parts = _expand_run_tasks_into_chunks(run_tasks, dependencies=dependencies, chunk_cap=chunk_cap)
        raw_allocation = allocate_task_slots(
            chunk_tasks, windows, buffer_minutes=buffer_minutes, dependencies=sim_deps, tz_name=safe_tz, now=now_utc, spread_days=spread_days,
        )
        allocation, scheduled_by_key = _remap_allocation_to_real_tasks(raw_allocation, sim_id_meta, run_tasks)
        missed_keys, first_break = _evaluate_run_misses(
            run_tasks, scheduled_by_key, expected_parts, zone=zone, now_local_date=now_local_date, last_window_local_date=last_window_local_date,
        )

        if run_idx == 0:
            first_run_record = (run_idx, first_break, allocation)
        if not missed_keys:
            success_count += 1
        else:
            for mk in missed_keys:
                miss_counts[mk] = miss_counts.get(mk, 0) + 1
            if first_break is not None:
                break_day_counts[first_break] = break_day_counts.get(first_break, 0) + 1
            failing_runs.append((run_idx, first_break, len(missed_keys), allocation))

    p_all_met = round(success_count / float(runs), 6)
    wilson_low, wilson_high = wilson_interval_90(success_count, runs)
    most_likely_break_date = min(break_day_counts.keys(), key=lambda d: (-break_day_counts[d], d)) if break_day_counts else None

    day_keys_set = {now_local_date + timedelta(days=i) for i in range(max(1, horizon_days))}
    day_keys_set.update(break_day_counts.keys())
    break_day_probabilities = {d.isoformat(): round(break_day_counts.get(d, 0) / float(runs), 6) for d in sorted(day_keys_set)}

    per_task_miss = [
        {
            "task_id": t.get("id"),
            "task_key": key,
            "title": t.get("title") or "Untitled task",
            "domain": str(t.get("domain") or "general").lower().strip(),
            "priority": str(t.get("priority") or "medium").lower().strip(),
            "duration_minutes": _task_base_minutes(t),
            "due_date": str(t.get("due_date")) if t.get("due_date") else None,
            "due_at": str(t.get("due_at")) if t.get("due_at") else None,
            "has_deadline": _raw_due(dict(t)) is not None,
            "miss_probability": round(miss_counts.get(key, 0) / float(runs), 6),
        }
        for key, t in task_keys
    ]

    chosen_run_idx, chosen_break = 0, None
    chosen_alloc: Dict[str, Any] = {"scheduled": [], "unassigned": [], "conflicts": [], "summary": ""}
    if failing_runs:
        matching = [r for r in failing_runs if r[1] == most_likely_break_date]
        pool_sorted = sorted(matching if matching else failing_runs, key=lambda r: (r[2], r[0]))
        chosen_run_idx, chosen_break, _, chosen_alloc = pool_sorted[len(pool_sorted) // 2]
    elif first_run_record is not None:
        chosen_run_idx, chosen_break, chosen_alloc = first_run_record

    horizon_day_list = [(now_local_date + timedelta(days=i)).isoformat() for i in range(max(1, horizon_days))]

    return {
        "runs": runs, "seed": seed, "timezone": safe_tz, "now": now_utc.isoformat(), "horizon_days": horizon_day_list,
        "calibration_source": resolved_source, "is_prior_based": resolved_source == PRIOR_CALIBRATION_SOURCE,
        "all_deadlines_met_probability": p_all_met,
        "wilson_90": {"low": wilson_low, "high": wilson_high, "confidence": 0.90},
        "per_task_miss_probability": per_task_miss,
        "break_day_probabilities": break_day_probabilities,
        "most_likely_break_day": most_likely_break_date.isoformat() if most_likely_break_date else None,
        "sample_timeline": {
            "run_index": chosen_run_idx, "is_failing_run": bool(failing_runs),
            "first_break_day": chosen_break.isoformat() if chosen_break else None,
            "scheduled": chosen_alloc.get("scheduled", []), "unassigned": chosen_alloc.get("unassigned", []),
            "conflicts": chosen_alloc.get("conflicts", []), "summary": chosen_alloc.get("summary", ""),
        },
    }


__all__ = [
    "DEFAULT_DOMAIN_OVERRUN_PRIORS", "DEFAULT_MAX_CHUNK_MINUTES", "DEFAULT_REHEARSAL_RUNS", "DomainOverrunPrior",
    "HISTORY_CALIBRATION_SOURCE", "MAX_REHEARSAL_RUNS", "MAX_REHEARSAL_TASKS", "MIN_CHUNK_MINUTES",
    "PRIOR_CALIBRATION_SOURCE", "draw_unit_uniform", "run_rehearsal_simulation", "wilson_interval_90",
]
