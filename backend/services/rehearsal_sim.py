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
from backend.services.rehearsal_chunks import (  # noqa: F401  (re-exported for existing importers)
    MIN_CHUNK_MINUTES,
    _chunk_predecessors,
    _compute_chunk_cap,
    _expand_run_tasks_into_chunks,
    _remap_allocation_to_real_tasks,
    _split_duration_into_chunks,
    _task_crn_key,
    _try_int,
)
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
# Abuse bound: no single task is rehearsed as longer than 100 hours (a 7-day horizon never holds more).
MAX_REHEARSAL_TASK_MINUTES = 6000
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


def clamp_task_minutes(raw: Any) -> Optional[int]:
    """Positive whole minutes capped at ``MAX_REHEARSAL_TASK_MINUTES``; None for missing/invalid/non-positive."""
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isnan(val) or val <= 0:
        return None
    if math.isinf(val) or val >= MAX_REHEARSAL_TASK_MINUTES:
        return MAX_REHEARSAL_TASK_MINUTES
    return max(1, int(round(val)))


def _task_base_minutes(task: Mapping[str, Any]) -> int:
    val = clamp_task_minutes(task.get("duration_minutes"))
    return val if val is not None else DEFAULT_TASK_MINUTES


def rehearsal_horizon(now_utc: datetime, zone: Any, horizon_days: int) -> Tuple[Tuple[date, ...], datetime]:
    """The local dates of the horizon and the UTC instant it ends (local midnight after the last date).

    Free windows and fix-option search must both stop at this instant so they cover the same dates.
    """
    first = now_utc.astimezone(zone).date()
    dates = tuple(first + timedelta(days=i) for i in range(max(1, int(horizon_days))))
    end_dt = datetime.combine(dates[-1] + timedelta(days=1), datetime.min.time(), tzinfo=zone).astimezone(timezone.utc)
    return dates, end_dt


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
        sim_min = max(1, int(round(base_min * min(mult, 10.0))))
        copy_t = dict(t)
        copy_t["duration_minutes"] = sim_min
        run_tasks.append(copy_t)
    return run_tasks


def is_due_within_horizon(task: Mapping[str, Any], *, zone: Any, horizon_end_date: date) -> bool:
    """True when the task has a deadline on or before the last horizon date (overdue included)."""
    due_limit = normalize_task_deadline(_raw_due(dict(task)), zone=zone)
    return due_limit is not None and due_limit.astimezone(zone).date() <= horizon_end_date


def _evaluate_run_misses(
    tasks: Sequence[Mapping[str, Any]], scheduled_by_task_key: Mapping[Any, Sequence[Mapping[str, Any]]],
    expected_parts_by_key: Mapping[Any, int], *, zone: Any, now_local_date: date, horizon_end_date: date,
) -> Tuple[List[Any], Optional[date], List[Any]]:
    """Return ``(missed_task_keys, first_break_day, unplaced_not_due_keys)`` for one simulated run.

    Only tasks due on or before ``horizon_end_date`` can miss. Tasks with no deadline or a later one
    are scheduled after them as capacity allows; when they do not fully fit they are reported in
    ``unplaced_not_due_keys`` and never count as a miss.
    """
    missed_keys, break_days, unplaced_later = [], [], []
    for idx, t in enumerate(tasks):
        tid = t.get("id")
        task_key = tid if tid is not None else _task_crn_key(t, idx)
        placed_slots = scheduled_by_task_key.get(task_key, [])
        fully_placed = len(placed_slots) >= expected_parts_by_key.get(task_key, 1)
        due_limit = normalize_task_deadline(_raw_due(dict(t)), zone=zone)
        if due_limit is None or due_limit.astimezone(zone).date() > horizon_end_date:
            if not fully_placed:
                unplaced_later.append(task_key)
            continue
        is_miss = not fully_placed or max(_ensure_utc(slot["scheduled_end"]) for slot in placed_slots) > due_limit
        if is_miss:
            missed_keys.append(task_key)
            break_days.append(max(due_limit.astimezone(zone).date(), now_local_date))
    return missed_keys, (min(break_days) if break_days else None), unplaced_later


def referenced_fixed_slots(
    fixed_slots: Optional[Mapping[int, Mapping[str, Any]]], dependencies: Optional[Mapping[int, Sequence[int]]],
) -> Dict[int, Dict[str, Any]]:
    """Fixed-task slots that a dependency edge mentions, for ``allocate_task_slots(existing_scheduled_map=...)``.

    Only referenced ids are passed: those are also reserved when chunk ids are minted, so they never collide.
    """
    if not fixed_slots or not dependencies:
        return {}
    referenced = {_try_int(k) for k in dependencies} | {_try_int(v) for vals in dependencies.values() for v in vals}
    return {
        int(fid): {"scheduled_start": slot["scheduled_start"], "scheduled_end": slot["scheduled_end"]}
        for fid, slot in fixed_slots.items()
        if _try_int(fid) in referenced
    }


def simulate_one_run(
    run_tasks: Sequence[Mapping[str, Any]], windows: Sequence[TimeWindow], *, dependencies: Optional[Mapping[int, Sequence[int]]],
    existing: Mapping[int, Mapping[str, Any]], chunk_cap: int, buffer_minutes: int, safe_tz: str, now_utc: datetime,
    spread_days: bool, zone: Any, now_local_date: date, horizon_end_date: date,
) -> Tuple[Dict[str, Any], List[Any], Optional[date], List[Any]]:
    """Chunk, allocate and score one run: ``(allocation, missed_keys, first_break, unplaced_not_due_keys)``."""
    chunk_tasks, sim_deps, sim_id_meta, expected_parts = _expand_run_tasks_into_chunks(run_tasks, dependencies=dependencies, chunk_cap=chunk_cap)
    raw_allocation = allocate_task_slots(
        chunk_tasks, windows, buffer_minutes=buffer_minutes, dependencies=sim_deps, existing_scheduled_map=dict(existing) or None,
        tz_name=safe_tz, now=now_utc, spread_days=spread_days, chunk_predecessor=_chunk_predecessors(sim_id_meta),
    )
    allocation, scheduled_by_key = _remap_allocation_to_real_tasks(raw_allocation, sim_id_meta, run_tasks)
    missed, first_break, unplaced_later = _evaluate_run_misses(
        run_tasks, scheduled_by_key, expected_parts, zone=zone, now_local_date=now_local_date, horizon_end_date=horizon_end_date,
    )
    return allocation, missed, first_break, unplaced_later


def _per_task_entry(
    t: Mapping[str, Any], key: Any, misses: int, unplaced_later: int, runs: int, *, zone: Any, horizon_end_date: date,
) -> Dict[str, Any]:
    """One ``per_task_miss_probability`` row; tasks not due this week carry their unplaced odds instead of a miss."""
    return {
        "task_id": t.get("id"),
        "task_key": key,
        "title": t.get("title") or "Untitled task",
        "domain": str(t.get("domain") or "general").lower().strip(),
        "priority": str(t.get("priority") or "medium").lower().strip(),
        "duration_minutes": _task_base_minutes(t),
        "due_date": str(t.get("due_date")) if t.get("due_date") else None,
        "due_at": str(t.get("due_at")) if t.get("due_at") else None,
        "has_deadline": _raw_due(dict(t)) is not None,
        "miss_probability": round(misses / float(runs), 6),
        "not_due_this_week": not is_due_within_horizon(t, zone=zone, horizon_end_date=horizon_end_date),
        "unplaced_probability": round(unplaced_later / float(runs), 6),
    }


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
    fixed_slots: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run deterministic Monte Carlo simulation over ``allocate_task_slots``.

    Only tasks due on or before the last horizon date can miss. ``fixed_slots`` (task id ->
    scheduled_start/scheduled_end) are fixed tasks kept out of the simulation whose slots still
    order their dependents.
    """
    if runs < 1:
        raise ValueError("runs must be >= 1")

    safe_tz = resolve_timezone_name(tz_name)
    zone = resolve_zone(safe_tz)
    now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_local_date = now_utc.astimezone(zone).date()
    horizon_dates, _ = rehearsal_horizon(now_utc, zone, horizon_days)
    horizon_end_date = horizon_dates[-1]

    windows = _normalize_windows(free_windows)
    existing = referenced_fixed_slots(fixed_slots, dependencies)

    priors: Dict[str, OverrunSpec] = dict(DEFAULT_DOMAIN_OVERRUN_PRIORS)
    if overrun_distributions:
        for k, v in overrun_distributions.items():
            priors[str(k).lower().strip()] = v

    task_keys: List[Tuple[Any, Mapping[str, Any]]] = [
        (t.get("id") if t.get("id") is not None else _task_crn_key(t, idx), t)
        for idx, t in enumerate(tasks)
    ]
    miss_counts: Dict[Any, int] = {key: 0 for key, _ in task_keys}
    unplaced_later_counts: Dict[Any, int] = {}
    break_day_counts: Dict[date, int] = {}
    success_count = 0
    failing_runs: List[Tuple[int, Optional[date], int, Dict[str, Any]]] = []
    first_run_record: Optional[Tuple[int, Optional[date], Dict[str, Any]]] = None

    chunk_cap = _compute_chunk_cap(windows, max_chunk_minutes)
    resolved_source = _resolve_calibration_source(overrun_distributions, calibration_source)

    for run_idx in range(runs):
        run_tasks = _build_single_run_tasks(tasks, priors, seed, run_idx)
        allocation, missed_keys, first_break, unplaced_later = simulate_one_run(
            run_tasks, windows, dependencies=dependencies, existing=existing, chunk_cap=chunk_cap, buffer_minutes=buffer_minutes,
            safe_tz=safe_tz, now_utc=now_utc, spread_days=spread_days, zone=zone, now_local_date=now_local_date,
            horizon_end_date=horizon_end_date,
        )
        for uk in unplaced_later:
            unplaced_later_counts[uk] = unplaced_later_counts.get(uk, 0) + 1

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

    day_keys_set = set(horizon_dates)
    day_keys_set.update(break_day_counts.keys())
    break_day_probabilities = {d.isoformat(): round(break_day_counts.get(d, 0) / float(runs), 6) for d in sorted(day_keys_set)}

    per_task_miss = [
        _per_task_entry(t, key, miss_counts.get(key, 0), unplaced_later_counts.get(key, 0), runs, zone=zone, horizon_end_date=horizon_end_date)
        for key, t in task_keys
    ]
    not_due_this_week = [
        {k: e[k] for k in ("task_id", "task_key", "title", "due_date", "due_at", "has_deadline", "unplaced_probability")}
        for e in per_task_miss if e["not_due_this_week"]
    ]

    chosen_run_idx, chosen_break = 0, None
    chosen_alloc: Dict[str, Any] = {"scheduled": [], "unassigned": [], "conflicts": [], "summary": ""}
    if failing_runs:
        matching = [r for r in failing_runs if r[1] == most_likely_break_date]
        pool_sorted = sorted(matching if matching else failing_runs, key=lambda r: (r[2], r[0]))
        chosen_run_idx, chosen_break, _, chosen_alloc = pool_sorted[len(pool_sorted) // 2]
    elif first_run_record is not None:
        chosen_run_idx, chosen_break, chosen_alloc = first_run_record

    horizon_day_list = [d.isoformat() for d in horizon_dates]

    return {
        "runs": runs, "seed": seed, "timezone": safe_tz, "now": now_utc.isoformat(), "horizon_days": horizon_day_list,
        "calibration_source": resolved_source, "is_prior_based": resolved_source == PRIOR_CALIBRATION_SOURCE,
        "all_deadlines_met_probability": p_all_met,
        "wilson_90": {"low": wilson_low, "high": wilson_high, "confidence": 0.90},
        "per_task_miss_probability": per_task_miss,
        "not_due_this_week": not_due_this_week,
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
    "MAX_REHEARSAL_TASK_MINUTES", "PRIOR_CALIBRATION_SOURCE", "clamp_task_minutes", "draw_unit_uniform",
    "is_due_within_horizon", "rehearsal_horizon", "run_rehearsal_simulation", "wilson_interval_90",
]
