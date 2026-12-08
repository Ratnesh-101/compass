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
PRIOR_CALIBRATION_SOURCE = "prior"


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

OverrunSpec = Union[
    DomainOverrunPrior,
    Mapping[str, float],
    Tuple[float, float, float],
    Sequence[float],
    Callable[[float], float],
    float,
    int,
]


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


def _evaluate_run_misses(
    tasks: Sequence[Mapping[str, Any]],
    allocation: Mapping[str, Any],
    *,
    zone: Any,
    now_local_date: date,
    last_window_local_date: date,
) -> Tuple[List[Any], Optional[date]]:
    """Return ``(missed_task_keys, first_break_day)`` for one simulated run."""
    scheduled_by_key: Dict[Tuple[int, Any], Dict[str, Any]] = {}
    for s in allocation.get("scheduled", []):
        tid = s.get("task_id")
        if tid is not None:
            scheduled_by_key[(0, str(tid))] = s
        else:
            scheduled_by_key[(1, s.get("title"))] = s

    missed_keys: List[Any] = []
    break_days: List[date] = []

    for idx, t in enumerate(tasks):
        tid = t.get("id")
        lookup = (0, str(tid)) if tid is not None else (1, t.get("title"))
        slot = scheduled_by_key.get(lookup)
        due_limit = normalize_task_deadline(_raw_due(dict(t)), zone=zone)

        is_miss = False
        if slot is None:
            is_miss = True
        elif due_limit is not None:
            slot_end = _ensure_utc(slot["scheduled_end"])
            if slot_end > due_limit:
                is_miss = True

        if is_miss:
            missed_keys.append(tid if tid is not None else _task_crn_key(t, idx))
            if due_limit is not None:
                due_local = due_limit.astimezone(zone).date()
                break_days.append(max(due_local, now_local_date))
            else:
                break_days.append(last_window_local_date)

    first_break = min(break_days) if break_days else None
    return missed_keys, first_break


def run_rehearsal_simulation(
    tasks: Sequence[Mapping[str, Any]],
    free_windows: Sequence[Union[TimeWindow, Mapping[str, Any]]],
    *,
    dependencies: Optional[Mapping[int, Sequence[int]]] = None,
    now: Optional[Union[datetime, str]] = None,
    tz_name: Optional[str] = None,
    runs: int = DEFAULT_REHEARSAL_RUNS,
    seed: Union[int, str] = 42,
    overrun_distributions: Optional[Mapping[str, OverrunSpec]] = None,
    buffer_minutes: int = 15,
    spread_days: bool = False,
    horizon_days: int = 7,
) -> Dict[str, Any]:
    """Run deterministic Monte Carlo simulation over ``allocate_task_slots``.

    Returns probability that every deadline is met, 90% Wilson interval,
    per-task miss probability, per-local-day first-break-day probabilities,
    most likely break day (or None), and one representative sample timeline.
    """
    if runs < 1:
        raise ValueError("runs must be >= 1")

    safe_tz = resolve_timezone_name(tz_name)
    zone = resolve_zone(safe_tz)
    now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    now_local_date = now_utc.astimezone(zone).date()

    windows = _normalize_windows(free_windows)
    last_window_local_date = (
        max(w.end.astimezone(zone).date() for w in windows)
        if windows
        else (now_local_date + timedelta(days=max(0, horizon_days - 1)))
    )

    priors: Dict[str, OverrunSpec] = dict(DEFAULT_DOMAIN_OVERRUN_PRIORS)
    if overrun_distributions:
        for k, v in overrun_distributions.items():
            priors[str(k).lower().strip()] = v

    # Pre-index task metadata deterministically for reporting
    task_keys: List[Tuple[Any, Mapping[str, Any]]] = []
    for idx, t in enumerate(tasks):
        key = t.get("id") if t.get("id") is not None else _task_crn_key(t, idx)
        task_keys.append((key, t))

    miss_counts: Dict[Any, int] = {key: 0 for key, _ in task_keys}
    break_day_counts: Dict[date, int] = {}
    success_count = 0

    failing_runs: List[Tuple[int, Optional[date], int, Dict[str, Any]]] = []
    first_run_record: Optional[Tuple[int, Optional[date], Dict[str, Any]]] = None

    for run_idx in range(runs):
        run_tasks = _build_single_run_tasks(tasks, priors, seed, run_idx)
        allocation = allocate_task_slots(
            run_tasks,
            windows,
            buffer_minutes=buffer_minutes,
            dependencies=dependencies,
            tz_name=safe_tz,
            now=now_utc,
            spread_days=spread_days,
        )
        missed_keys, first_break = _evaluate_run_misses(
            run_tasks,
            allocation,
            zone=zone,
            now_local_date=now_local_date,
            last_window_local_date=last_window_local_date,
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

    # Determine most likely break day (highest count; tie-break by earliest date)
    most_likely_break_date: Optional[date] = None
    if break_day_counts:
        most_likely_break_date = min(
            break_day_counts.keys(),
            key=lambda d: (-break_day_counts[d], d),
        )

    # Include all days in the 7-day horizon plus any observed break day outside it
    day_keys_set = {now_local_date + timedelta(days=i) for i in range(max(1, horizon_days))}
    day_keys_set.update(break_day_counts.keys())
    break_day_probabilities: Dict[str, float] = {
        d.isoformat(): round(break_day_counts.get(d, 0) / float(runs), 6)
        for d in sorted(day_keys_set)
    }

    # Per-task miss probabilities
    per_task_miss: List[Dict[str, Any]] = []
    for key, t in task_keys:
        raw_due_val = _raw_due(dict(t))
        per_task_miss.append({
            "task_id": t.get("id"),
            "task_key": key,
            "title": t.get("title") or "Untitled task",
            "domain": str(t.get("domain") or "general").lower().strip(),
            "priority": str(t.get("priority") or "medium").lower().strip(),
            "duration_minutes": _task_base_minutes(t),
            "due_date": str(t.get("due_date")) if t.get("due_date") else None,
            "due_at": str(t.get("due_at")) if t.get("due_at") else None,
            "has_deadline": raw_due_val is not None,
            "miss_probability": round(miss_counts.get(key, 0) / float(runs), 6),
        })

    # Representative sample timeline: failing run on most_likely_break_date if any, else first failing run, else run 0
    chosen_run_idx = 0
    chosen_break: Optional[date] = None
    chosen_alloc: Dict[str, Any] = {"scheduled": [], "unassigned": [], "conflicts": [], "summary": ""}
    if failing_runs:
        matching = [r for r in failing_runs if r[1] == most_likely_break_date]
        pool_candidates = matching if matching else failing_runs
        # Pick median miss count among matching failing runs for a representative sample
        pool_sorted = sorted(pool_candidates, key=lambda r: (r[2], r[0]))
        rep = pool_sorted[len(pool_sorted) // 2]
        chosen_run_idx, chosen_break, _, chosen_alloc = rep
    elif first_run_record is not None:
        chosen_run_idx, chosen_break, chosen_alloc = first_run_record

    horizon_day_list = [(now_local_date + timedelta(days=i)).isoformat() for i in range(max(1, horizon_days))]

    return {
        "runs": runs,
        "seed": seed,
        "timezone": safe_tz,
        "now": now_utc.isoformat(),
        "horizon_days": horizon_day_list,
        "calibration_source": PRIOR_CALIBRATION_SOURCE,
        "is_prior_based": True,
        "all_deadlines_met_probability": p_all_met,
        "wilson_90": {
            "low": wilson_low,
            "high": wilson_high,
            "confidence": 0.90,
        },
        "per_task_miss_probability": per_task_miss,
        "break_day_probabilities": break_day_probabilities,
        "most_likely_break_day": most_likely_break_date.isoformat() if most_likely_break_date else None,
        "sample_timeline": {
            "run_index": chosen_run_idx,
            "is_failing_run": bool(failing_runs),
            "first_break_day": chosen_break.isoformat() if chosen_break else None,
            "scheduled": chosen_alloc.get("scheduled", []),
            "unassigned": chosen_alloc.get("unassigned", []),
            "conflicts": chosen_alloc.get("conflicts", []),
            "summary": chosen_alloc.get("summary", ""),
        },
    }


__all__ = [
    "DEFAULT_DOMAIN_OVERRUN_PRIORS",
    "DEFAULT_REHEARSAL_RUNS",
    "DomainOverrunPrior",
    "MAX_REHEARSAL_RUNS",
    "MAX_REHEARSAL_TASKS",
    "PRIOR_CALIBRATION_SOURCE",
    "draw_unit_uniform",
    "run_rehearsal_simulation",
    "wilson_interval_90",
]
