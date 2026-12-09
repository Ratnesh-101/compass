"""
Compass — Pure Greedy Search for Week Rehearsal Fix Options.

Finds the fewest edits (<=3) that raise deadline odds under user constraints,
using Common Random Numbers (same seed) over the existing deterministic simulator.
"""

from __future__ import annotations

import dataclasses
import itertools
import math
import time as py_time
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple, Union

from backend.services.cognitive_conflicts import _ensure_utc
from backend.services.rehearsal_sim import (
    DEFAULT_DOMAIN_OVERRUN_PRIORS, DEFAULT_MAX_CHUNK_MINUTES, DEFAULT_REHEARSAL_RUNS, MAX_REHEARSAL_RUNS,
    OverrunSpec, _WILSON_Z_90, _build_single_run_tasks, _compute_chunk_cap, _normalize_windows, _per_task_entry,
    _resolve_calibration_source, _task_base_minutes, _task_crn_key, referenced_fixed_slots, rehearsal_horizon,
    simulate_one_run, wilson_interval_90,
)
from backend.services.rehearsal_fastsim import FastRunner
from backend.services.scheduler import (
    TimeWindow, _parse_time_str, _raw_due, get_available_windows, merge_overlapping_intervals, normalize_task_deadline,
)
from backend.services.user_timezone import resolve_timezone_name, resolve_zone

MAX_EDIT_DEPTH = 3
MAX_EVENING_END_TIME = time(22, 0)
DEFAULT_LATEST_END_TIME = "22:00"
DEFAULT_MAX_TOTAL_SIM_RUNS = 4000
DEFAULT_MAX_WALL_SECONDS = 8.0
MAX_POSTPONE_CANDIDATES_PER_STEP = 8


def parse_hhmm(value: str) -> time:
    """Strictly parse an ``HH:MM`` string (00:00 through 23:59)."""
    if not isinstance(value, str):
        raise ValueError("latest_end_time must be an HH:MM string")
    clean = value.strip()
    if len(clean) != 5 or clean[2] != ":" or not (clean[:2].isdigit() and clean[3:].isdigit()):
        raise ValueError("latest_end_time must be formatted as HH:MM")
    hh, mm = int(clean[:2]), int(clean[3:])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError("latest_end_time hour/minute out of range")
    return time(hour=hh, minute=mm)


def _day_label(d: date) -> str:
    return f"{d.strftime('%a, %b')} {d.day}"


def _hhmm(t: time) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


@dataclass(frozen=True)
class RehearsalConstraints:
    """User-defined boundaries that no suggested edit may violate."""

    latest_end_time: str = DEFAULT_LATEST_END_TIME
    protected_task_ids: Tuple[int, ...] = ()
    allow_weekends: bool = True
    allow_postpone: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "latest_end_time", _hhmm(parse_hhmm(self.latest_end_time)))
        seen: set[int] = set()
        deduped = [tid for raw_id in self.protected_task_ids if (tid := int(raw_id)) not in seen and not seen.add(tid)]
        object.__setattr__(self, "protected_task_ids", tuple(deduped))
        object.__setattr__(self, "allow_weekends", bool(self.allow_weekends))
        object.__setattr__(self, "allow_postpone", bool(self.allow_postpone))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "latest_end_time": self.latest_end_time, "protected_task_ids": list(self.protected_task_ids),
            "allow_weekends": self.allow_weekends, "allow_postpone": self.allow_postpone,
        }


def normalize_constraints(raw: Optional[Union[RehearsalConstraints, Mapping[str, Any]]]) -> RehearsalConstraints:
    """Validate and coerce constraint input into a ``RehearsalConstraints`` instance."""
    if raw is None:
        return RehearsalConstraints()
    if isinstance(raw, RehearsalConstraints):
        return raw
    if isinstance(raw, Mapping):
        unknown = set(raw.keys()) - {"latest_end_time", "protected_task_ids", "allow_weekends", "allow_postpone"}
        if unknown:
            raise ValueError(f"Unknown constraint fields: {sorted(unknown)}")
        return RehearsalConstraints(
            latest_end_time=str(raw.get("latest_end_time", DEFAULT_LATEST_END_TIME)),
            protected_task_ids=tuple(raw.get("protected_task_ids") or ()),
            allow_weekends=bool(raw.get("allow_weekends", True)),
            allow_postpone=bool(raw.get("allow_postpone", True)),
        )
    raise ValueError("Invalid constraints object")


def _paired_diff_interval_90(diffs: Sequence[float], *, clamp_unit: bool = False) -> Tuple[float, float, float]:
    n = len(diffs)
    if n == 0:
        return (0.0, 0.0, 0.0)
    if n == 1:
        return (round(float(diffs[0]), 6), 0.0, 0.0)
    mean_d = sum(diffs) / float(n)
    ss = max(0.0, sum((d - mean_d) * (d - mean_d) for d in diffs))
    half = _WILSON_Z_90 * math.sqrt(ss / float(n * (n - 1)))
    low, high = mean_d - half, mean_d + half
    if clamp_unit:
        low, high = max(-1.0, low), min(1.0, high)
    return (round(mean_d, 6), round(low, 6), round(high, 6))


def paired_lift_interval_90(baseline_outcomes: Sequence[bool], candidate_outcomes: Sequence[bool]) -> Tuple[float, float, float]:
    """Compute paired run-by-run lift ``(mean_diff, ci_low, ci_high)`` at 90% confidence."""
    n = min(len(baseline_outcomes), len(candidate_outcomes))
    diffs = [(1.0 if c else 0.0) - (1.0 if b else 0.0) for b, c in zip(baseline_outcomes[:n], candidate_outcomes[:n])]
    return _paired_diff_interval_90(diffs, clamp_unit=True)


def paired_miss_reduction_interval_90(baseline_unmet: Sequence[int], candidate_unmet: Sequence[int]) -> Tuple[float, float, float]:
    """Compute paired run-by-run reduction ``(mean_diff, ci_low, ci_high)`` in unmet real tasks at 90% CI."""
    n = min(len(baseline_unmet), len(candidate_unmet))
    diffs = [float(b - c) for b, c in zip(baseline_unmet[:n], candidate_unmet[:n])]
    return _paired_diff_interval_90(diffs, clamp_unit=False)


@dataclass(frozen=True)
class _SearchState:
    postponed_keys: FrozenSet[Any]
    added_evening_dates: FrozenSet[date]
    added_weekend_dates: FrozenSet[date]
    edits: Tuple[Dict[str, Any], ...]


@dataclass(frozen=True)
class _CandidateStep:
    op_rank: int
    sort_key: Tuple[Any, ...]
    edit: Dict[str, Any]
    next_state: _SearchState


@dataclass(frozen=True)
class _SearchContext:
    tasks: Tuple[Mapping[str, Any], ...]
    task_keys: Tuple[Any, ...]
    task_by_key: Mapping[Any, Mapping[str, Any]]
    dependents_by_key: Mapping[Any, Tuple[Any, ...]]
    dependencies: Optional[Mapping[int, Sequence[int]]]
    precomputed_runs: Tuple[Tuple[Dict[str, Any], ...], ...]
    baseline_windows: Tuple[TimeWindow, ...]
    baseline_window_dates: FrozenSet[date]
    busy_blocks: Optional[Sequence[Union[TimeWindow, Mapping[str, Any]]]]
    bounds: Tuple[datetime, datetime, Tuple[date, ...], str, Any]
    sched: Tuple[int, time, time, FrozenSet[int], bool, int, bool, int]
    fixed_existing: Mapping[int, Mapping[str, Any]]
    fast: Optional[FastRunner] = None


def postponed_task_copy(task: Mapping[str, Any], new_due: date, zone: Any) -> Dict[str, Any]:
    """The task as ``apply_rehearsal_edits`` leaves it after a postpone: new due_date, same local due_at time."""
    out = dict(task)
    out["due_date"] = new_due
    if out.get("due_at"):
        old_local = _ensure_utc(out["due_at"]).astimezone(zone)
        out["due_at"] = datetime.combine(new_due, old_local.time(), tzinfo=zone).astimezone(timezone.utc)
    return out


def _extract_dependents_map(
    tasks: Sequence[Mapping[str, Any]], task_keys: Sequence[Any], dependencies: Optional[Mapping[int, Sequence[int]]],
    fixed_ids: FrozenSet[int] = frozenset(),
) -> Dict[Any, Tuple[Any, ...]]:
    """Reverse dependency map. A fixed task is a dependent that can never be postponed with its prerequisite."""
    id_to_key = {int(t["id"]): key for key, t in zip(task_keys, tasks) if t.get("id") is not None}
    rev: Dict[Any, List[Any]] = {k: [] for k in task_keys}
    pairs = [(key, p) for key, t in zip(task_keys, tasks) for p in (t.get("depends_on") or [])]
    for child_raw, prereqs in (dependencies or {}).items():
        if not str(child_raw).lstrip("-").isdigit():
            continue
        ckey = id_to_key.get(int(child_raw)) or (("fixed", int(child_raw)) if int(child_raw) in fixed_ids else None)
        if ckey is not None:
            pairs.extend((ckey, p) for p in prereqs)
    for ckey, prereq_raw in pairs:
        if str(prereq_raw).lstrip("-").isdigit() and (pkey := id_to_key.get(int(prereq_raw))) is not None and ckey not in rev[pkey]:
            rev[pkey].append(ckey)
    return {k: tuple(v) for k, v in rev.items()}


def _build_windows_for_state(ctx: _SearchContext, state: _SearchState, *, latest_t: time) -> List[TimeWindow]:
    if not state.added_evening_dates and not state.added_weekend_dates:
        return list(ctx.baseline_windows)
    start_dt, end_dt, horizon_dates, safe_tz, zone = ctx.bounds
    _, work_start_t, work_end_t, base_work_days, _, buffer_minutes, _, _ = ctx.sched
    evening_cap_t, weekend_end_t = min(latest_t, MAX_EVENING_END_TIME), min(work_end_t, latest_t)
    if ctx.busy_blocks is not None:
        windows: List[TimeWindow] = []
        for d in horizon_dates:
            if d.isoweekday() not in base_work_days and d not in state.added_weekend_dates:
                continue
            d_end = evening_cap_t if d in state.added_evening_dates else (weekend_end_t if d in state.added_weekend_dates else work_end_t)
            ds = max(start_dt, datetime.combine(d, time(0, 0), tzinfo=zone).astimezone(timezone.utc))
            de = min(end_dt, datetime.combine(d + timedelta(days=1), time(0, 0), tzinfo=zone).astimezone(timezone.utc))
            if d_end > work_start_t and de > ds:
                windows.extend(get_available_windows(
                    ctx.busy_blocks, ds, de, work_start_time=work_start_t, work_end_time=d_end,
                    work_days=[d.isoweekday()], buffer_minutes=buffer_minutes, tz_name=safe_tz))
        return merge_overlapping_intervals(windows)
    extra: List[TimeWindow] = []
    for dates, st, en in ((state.added_evening_dates, work_end_t, evening_cap_t), (state.added_weekend_dates, work_start_t, weekend_end_t)):
        if en > st:
            for d in sorted(dates):
                ds = max(start_dt, datetime.combine(d, st, tzinfo=zone).astimezone(timezone.utc))
                de = min(end_dt, datetime.combine(d, en, tzinfo=zone).astimezone(timezone.utc))
                if de > ds:
                    extra.extend(get_available_windows([], ds, de, work_start_time=st, work_end_time=en,
                                                       work_days=[d.isoweekday()], buffer_minutes=buffer_minutes, tz_name=safe_tz))
    return merge_overlapping_intervals(list(ctx.baseline_windows) + extra)


def _evaluate_state(ctx: _SearchContext, state: _SearchState, *, latest_t: time) -> Dict[str, Any]:
    start_dt, _, horizon_dates, safe_tz, zone = ctx.bounds
    runs, _, _, _, _, buffer_minutes, spread_days, max_chunk_minutes = ctx.sched
    windows = _normalize_windows(_build_windows_for_state(ctx, state, latest_t=latest_t))
    # A postponed task stays in the plan with the deadline apply would give it, so the predicted
    # odds are exactly what a rehearsal run reports after the edit is applied.
    new_due = horizon_dates[-1] + timedelta(days=1)
    postponed_idx = {i for i, k in enumerate(ctx.task_keys) if k in state.postponed_keys}
    active_indices = range(len(ctx.task_keys))
    chunk_cap = _compute_chunk_cap(windows, max_chunk_minutes)
    outcomes, unmet_counts, miss_counts, break_day_counts, success_count = [], [], {k: 0 for k in ctx.task_keys}, {}, 0
    unplaced_counts: Dict[Any, int] = {}

    fast_inputs = ctx.fast.state_inputs(
        [postponed_task_copy(t, new_due, zone) if i in postponed_idx else t for i, t in enumerate(ctx.tasks)], windows,
    ) if ctx.fast is not None else None
    for run_idx in range(runs):
        if fast_inputs is not None:
            # Same placement rules on integers, chunk structure reused across states: identical outcomes, much faster.
            missed_keys, first_break, unplaced_later = ctx.fast.outcome(run_idx, chunk_cap=chunk_cap, **fast_inputs)
        else:
            run_tasks = [postponed_task_copy(t, new_due, zone) if i in postponed_idx else dict(t) for i, t in enumerate(ctx.precomputed_runs[run_idx])]
            _, missed_keys, first_break, unplaced_later = simulate_one_run(
                run_tasks, windows, dependencies=ctx.dependencies, existing=ctx.fixed_existing, chunk_cap=chunk_cap,
                buffer_minutes=buffer_minutes, safe_tz=safe_tz, now_utc=start_dt, spread_days=spread_days, zone=zone,
                now_local_date=horizon_dates[0], horizon_end_date=horizon_dates[-1])
        for uk in unplaced_later:
            unplaced_counts[uk] = unplaced_counts.get(uk, 0) + 1
        outcomes.append(not missed_keys)
        # Plateau objective: per-run deadline misses among tasks due this week.
        unmet_counts.append(len(missed_keys))
        if not missed_keys:
            success_count += 1
        else:
            for mk in missed_keys:
                miss_counts[mk] = miss_counts.get(mk, 0) + 1
            if first_break is not None:
                break_day_counts[first_break] = break_day_counts.get(first_break, 0) + 1

    w_low, w_high = wilson_interval_90(success_count, runs)
    most_likely_break = min(break_day_counts.keys(), key=lambda d: (-break_day_counts[d], d)) if break_day_counts else None
    day_keys = set(horizon_dates) | set(break_day_counts.keys())
    return {
        "outcomes": outcomes, "unmet_counts": unmet_counts, "total_unmet": sum(unmet_counts),
        "success_count": success_count, "probability": round(success_count / float(runs), 6),
        "wilson_90": {"low": w_low, "high": w_high, "confidence": 0.90},
        "most_likely_break_day": most_likely_break.isoformat() if most_likely_break else None,
        "break_day_probabilities": {d.isoformat(): round(break_day_counts.get(d, 0) / float(runs), 6) for d in sorted(day_keys)},
        "miss_by_key": {ctx.task_keys[i]: round(miss_counts.get(ctx.task_keys[i], 0) / float(runs), 6) for i in active_indices},
        "per_task_miss_probability": [
            _per_task_entry(ctx.tasks[i], ctx.task_keys[i], miss_counts.get(ctx.task_keys[i], 0), unplaced_counts.get(ctx.task_keys[i], 0),
                            runs, zone=zone, horizon_end_date=horizon_dates[-1])
            for i in active_indices] if not state.edits else [],
    }


def _add_window_candidates(
    candidates: List[_CandidateStep], ctx: _SearchContext, state: _SearchState, *,
    dates: Sequence[date], is_evening: bool, st: time, en: time, base_minutes: int, latest_t: time,
) -> None:
    if en <= st:
        return
    s_str, e_str = _hhmm(st), _hhmm(en)
    for d in dates:
        ev = state.added_evening_dates | ({d} if is_evening else frozenset())
        wk = state.added_weekend_dates | (frozenset() if is_evening else {d})
        next_st = _SearchState(state.postponed_keys, ev, wk, state.edits)
        if sum(w.duration_minutes for w in _build_windows_for_state(ctx, next_st, latest_t=latest_t)) <= base_minutes:
            continue
        op_rank = 0 if is_evening else 1
        edit = (
            {"type": "add_evening_block", "date": d.isoformat(), "weekday": d.strftime("%A"), "start_time": s_str, "end_time": e_str,
             "description": f"Add weekday evening block on {_day_label(d)} ({s_str}–{e_str})"}
            if is_evening else
            {"type": "add_weekend_day", "date": d.isoformat(), "weekday": d.strftime("%A"), "iso_weekday": d.isoweekday(), "start_time": s_str, "end_time": e_str,
             "description": f"Add weekend work day on {_day_label(d)} ({s_str}–{e_str})"}
        )
        candidates.append(_CandidateStep(op_rank, (op_rank, d.isoformat()), edit, _SearchState(state.postponed_keys, ev, wk, state.edits + (edit,))))


def _task_prio_order(task: Mapping[str, Any]) -> int:
    prio = str(task.get("priority") or "medium").lower().strip()
    return {"low": 0, "medium": 1, "high": 2}.get(prio, 1)


def _generate_candidates(
    ctx: _SearchContext, state: _SearchState, current_eval: Mapping[str, Any], constraints: RehearsalConstraints
) -> List[_CandidateStep]:
    _, _, horizon_dates, _, zone = ctx.bounds
    _, work_start_t, work_end_t, base_work_days, explicit_work_days, _, _, _ = ctx.sched
    latest_t = parse_hhmm(constraints.latest_end_time)
    evening_cap_t, weekend_end_t = min(latest_t, MAX_EVENING_END_TIME), min(work_end_t, latest_t)
    protected = set(constraints.protected_task_ids)
    base_minutes = sum(w.duration_minutes for w in _build_windows_for_state(ctx, state, latest_t=latest_t))
    candidates: List[_CandidateStep] = []

    if evening_cap_t > work_end_t and evening_cap_t > work_start_t:
        ev_dates = [d for d in horizon_dates if 1 <= d.isoweekday() <= 5 and d.isoweekday() in base_work_days and d not in state.added_evening_dates]
        _add_window_candidates(candidates, ctx, state, dates=ev_dates, is_evening=True, st=work_end_t, en=evening_cap_t, base_minutes=base_minutes, latest_t=latest_t)

    if constraints.allow_weekends and weekend_end_t > work_start_t:
        wk_dates = [
            d for d in horizon_dates
            if d.isoweekday() in (6, 7) and d.isoweekday() not in base_work_days
            and d not in state.added_weekend_dates and (explicit_work_days or d not in ctx.baseline_window_dates)
        ]
        _add_window_candidates(candidates, ctx, state, dates=wk_dates, is_evening=False, st=work_start_t, en=weekend_end_t, base_minutes=base_minutes, latest_t=latest_t)

    if constraints.allow_postpone:
        miss_by_key = current_eval["miss_by_key"]
        last_horizon = horizon_dates[-1]
        break_date = date.fromisoformat(current_eval["most_likely_break_day"]) if current_eval.get("most_likely_break_day") else last_horizon
        pool: List[Tuple[Tuple[Any, ...], int, Any, Mapping[str, Any]]] = []
        for key in ctx.task_keys:
            if key in state.postponed_keys:
                continue
            t = ctx.task_by_key[key]
            tid, prio = t.get("id"), str(t.get("priority") or "medium").lower().strip()
            if (tid is not None and int(tid) in protected) or prio == "urgent" or any(dk not in state.postponed_keys for dk in ctx.dependents_by_key.get(key, ())):
                continue
            due_dt = normalize_task_deadline(_raw_due(dict(t)), zone=zone)
            due_local = due_dt.astimezone(zone).date() if due_dt is not None else None
            miss_p = miss_by_key.get(key, 0.0)
            if (due_local is not None and due_local > last_horizon) or (due_local is None and miss_p <= 0.0):
                continue
            prio_order = _task_prio_order(t)
            pool.append(((-miss_p, 0 if (due_local is not None and due_local <= break_date) else 1, prio_order, -_task_base_minutes(t), str(key)), prio_order, key, t))

        pool.sort(key=lambda item: item[0])
        after_date = last_horizon + timedelta(days=1)
        new_due_iso, new_due_label = after_date.isoformat(), _day_label(after_date)
        for pool_idx, (_, prio_order, key, t) in enumerate(pool[:MAX_POSTPONE_CANDIDATES_PER_STEP]):
            title = str(t.get("title") or "Untitled task")
            edit = {"type": "postpone_task", "task_id": t.get("id"), "task_key": key, "title": title,
                    "old_due": str(t.get("due_at") or t.get("due_date") or "") or None, "new_due_date": new_due_iso,
                    "description": f'Postpone "{title}" deadline to {new_due_label}'}
            candidates.append(_CandidateStep(2, (2, prio_order, pool_idx), edit, _SearchState(
                state.postponed_keys | {key}, state.added_evening_dates, state.added_weekend_dates, state.edits + (edit,))))

    return candidates


def _probe_relaxations(
    ctx: _SearchContext, initial_state: _SearchState, baseline_eval: Mapping[str, Any], constraints: RehearsalConstraints,
    *, total_sim_runs: int, max_total_sim_runs: int, started_at: float, max_wall_seconds: float,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Check whether relaxing a single active rule yields a statistically significant 1-edit fix."""
    runs, _, work_end_t, _, _, _, _, _ = ctx.sched
    suggestions: List[Dict[str, Any]] = []
    probes: List[Tuple[str, str, RehearsalConstraints, str]] = []
    latest_t = parse_hhmm(constraints.latest_end_time)
    if not constraints.allow_weekends:
        probes.append(("allow_weekends", "Allow weekends", RehearsalConstraints(constraints.latest_end_time, constraints.protected_task_ids, True, constraints.allow_postpone), "add_weekend_day"))
    if latest_t < MAX_EVENING_END_TIME and work_end_t < MAX_EVENING_END_TIME:
        probes.append(("latest_end_time", "Allow work until 22:00", RehearsalConstraints("22:00", constraints.protected_task_ids, constraints.allow_weekends, constraints.allow_postpone), "add_evening_block"))
    if not constraints.allow_postpone:
        probes.append(("allow_postpone", "Allow postponing non-urgent tasks", RehearsalConstraints(constraints.latest_end_time, constraints.protected_task_ids, constraints.allow_weekends, True), "postpone_task"))
    elif constraints.protected_task_ids:
        probes.append(("protected_task_ids", "Allow moving a protected task", RehearsalConstraints(constraints.latest_end_time, (), constraints.allow_weekends, True), "postpone_task"))

    evals_done, protected_set = 0, set(constraints.protected_task_ids)
    for rule_name, label, relaxed_c, target_op in probes:
        cands = [c for c in _generate_candidates(ctx, initial_state, baseline_eval, relaxed_c) if c.edit["type"] == target_op]
        if rule_name == "protected_task_ids":
            cands = [c for c in cands if c.edit.get("task_id") in protected_set]
        best: Optional[Tuple[int, float, _CandidateStep, Mapping[str, Any]]] = None
        relaxed_latest_t = parse_hhmm(relaxed_c.latest_end_time)
        for cand in cands:
            if total_sim_runs + runs > max_total_sim_runs or (py_time.monotonic() - started_at) >= max_wall_seconds:
                break
            cand_eval = _evaluate_state(ctx, cand.next_state, latest_t=relaxed_latest_t)
            total_sim_runs, evals_done = total_sim_runs + runs, evals_done + 1
            _, ci_low, _ = paired_lift_interval_90(baseline_eval["outcomes"], cand_eval["outcomes"])
            if ci_low > 0.0 and (best is None or (cand_eval["success_count"], ci_low) > (best[0], best[1])):
                best = (cand_eval["success_count"], ci_low, cand, cand_eval)
        if best is not None:
            _, _, cand, cand_eval = best
            entry: Dict[str, Any] = {
                "rule": rule_name, "sample_edit": cand.edit["description"],
                "label": f'Allow moving "{cand.edit["title"]}"' if rule_name == "protected_task_ids" and cand.edit.get("title") else label,
                "projected_odds": cand_eval["probability"], "projected_wilson_90": cand_eval["wilson_90"],
                "reason": f'{cand.edit["description"]} would raise odds to {round(cand_eval["wilson_90"]["low"] * 100)}–{round(cand_eval["wilson_90"]["high"] * 100)}%.',
            }
            if rule_name == "protected_task_ids":
                entry["task_id"], entry["task_title"] = cand.edit.get("task_id"), cand.edit.get("title")
            suggestions.append(entry)
    return suggestions, total_sim_runs, evals_done


def _state_cache_key(state: _SearchState) -> Tuple[FrozenSet[Any], FrozenSet[date], FrozenSet[date]]:
    return (state.postponed_keys, state.added_evening_dates, state.added_weekend_dates)


def _state_from_edits(ctx: _SearchContext, edits: Sequence[Dict[str, Any]]) -> Optional[_SearchState]:
    postponed = frozenset(e["task_key"] for e in edits if e["type"] == "postpone_task")
    for key in postponed:
        if any(dk not in postponed for dk in ctx.dependents_by_key.get(key, ())):
            return None
    evenings = frozenset(date.fromisoformat(e["date"]) for e in edits if e["type"] == "add_evening_block")
    weekends = frozenset(date.fromisoformat(e["date"]) for e in edits if e["type"] == "add_weekend_day")
    return _SearchState(postponed, evenings, weekends, tuple(edits))


def _eval_with_budget(
    ctx: _SearchContext, state: _SearchState, *, latest_t: time,
    eval_cache: Dict[Tuple[FrozenSet[Any], FrozenSet[date], FrozenSet[date]], Dict[str, Any]],
    total_sim_runs: int, evaluations: int, max_total_sim_runs: int, started_at: float, max_wall_seconds: float,
) -> Tuple[Optional[Dict[str, Any]], int, int, Optional[str]]:
    key = _state_cache_key(state)
    if key in eval_cache:
        return eval_cache[key], total_sim_runs, evaluations, None
    runs = ctx.sched[0]
    if total_sim_runs + runs > max_total_sim_runs:
        return None, total_sim_runs, evaluations, "run_budget_exhausted"
    if (py_time.monotonic() - started_at) >= max_wall_seconds:
        return None, total_sim_runs, evaluations, "wall_time_exhausted"
    res = _evaluate_state(ctx, state, latest_t=latest_t)
    eval_cache[key] = res
    return res, total_sim_runs + runs, evaluations + 1, None


def _prune_state_edits(
    ctx: _SearchContext, state: _SearchState, state_eval: Dict[str, Any], baseline_eval: Mapping[str, Any],
    *, latest_t: time, eval_cache: Dict[Tuple[FrozenSet[Any], FrozenSet[date], FrozenSet[date]], Dict[str, Any]],
    total_sim_runs: int, evaluations: int, max_total_sim_runs: int, started_at: float, max_wall_seconds: float,
) -> Tuple[_SearchState, Dict[str, Any], int, int, Optional[str]]:
    if len(state.edits) <= 1:
        return state, state_eval, total_sim_runs, evaluations, None
    budget_reason: Optional[str] = None
    for size in range(1, len(state.edits)):
        best_sub: Optional[Tuple[Tuple[int, float, int, int], _SearchState, Dict[str, Any]]] = None
        for sub_edits in itertools.combinations(state.edits, size):
            sub_state = _state_from_edits(ctx, sub_edits)
            if sub_state is None:
                continue
            sub_eval, total_sim_runs, evaluations, reason = _eval_with_budget(
                ctx, sub_state, latest_t=latest_t, eval_cache=eval_cache,
                total_sim_runs=total_sim_runs, evaluations=evaluations,
                max_total_sim_runs=max_total_sim_runs, started_at=started_at, max_wall_seconds=max_wall_seconds,
            )
            if sub_eval is None:
                budget_reason = reason
                break
            _, b_low, _ = paired_lift_interval_90(baseline_eval["outcomes"], sub_eval["outcomes"])
            _, extra_low, _ = paired_lift_interval_90(sub_eval["outcomes"], state_eval["outcomes"])
            if b_low > 0.0 and (sub_eval["success_count"] >= state_eval["success_count"] or extra_low <= 0.0):
                postpone_count = sum(1 for e in sub_edits if e["type"] == "postpone_task")
                postpone_prio = sum(_task_prio_order(ctx.task_by_key[e["task_key"]]) for e in sub_edits if e["type"] == "postpone_task")
                score = (sub_eval["success_count"], b_low, -postpone_count, -postpone_prio)
                if best_sub is None or score > best_sub[0]:
                    best_sub = (score, sub_state, sub_eval)
        if best_sub is not None:
            return best_sub[1], best_sub[2], total_sim_runs, evaluations, budget_reason
        if budget_reason is not None:
            break
    return state, state_eval, total_sim_runs, evaluations, budget_reason


def _build_options_front(
    qualifying_states: Sequence[Tuple[_SearchState, Dict[str, Any]]],
    baseline_eval: Mapping[str, Any],
) -> List[Dict[str, Any]]:
    by_count: Dict[int, Tuple[float, _SearchState, Dict[str, Any]]] = {}
    for st, st_eval in qualifying_states:
        count = len(st.edits)
        if count < 1 or count > MAX_EDIT_DEPTH:
            continue
        _, b_low, _ = paired_lift_interval_90(baseline_eval["outcomes"], st_eval["outcomes"])
        if b_low <= 0.0:
            continue
        prev = by_count.get(count)
        if prev is None or (st_eval["success_count"], b_low) > (prev[2]["success_count"], prev[0]):
            by_count[count] = (b_low, st, st_eval)

    options: List[Dict[str, Any]] = []
    prev_eval: Mapping[str, Any] = baseline_eval
    for count in sorted(by_count.keys()):
        _, st, st_eval = by_count[count]
        b_lift, b_low, b_high = paired_lift_interval_90(baseline_eval["outcomes"], st_eval["outcomes"])
        s_lift, s_low, s_high = paired_lift_interval_90(prev_eval["outcomes"], st_eval["outcomes"])
        if options and (st_eval["probability"] <= prev_eval["probability"] or s_low <= 0.0):
            continue
        edits_list = [dict(e) for e in st.edits]
        postponed_tasks = [
            {"task_id": e.get("task_id"), "task_key": e.get("task_key"), "title": e.get("title"),
             "old_due": e.get("old_due"), "new_due_date": e.get("new_due_date"), "status": "postponed"}
            for e in edits_list if e.get("type") == "postpone_task"
        ]
        options.append({
            "option_id": f"opt-{len(options) + 1}", "edit_count": len(edits_list), "edits": edits_list,
            "edits_summary": [e["description"] for e in edits_list],
            "postponed_tasks": postponed_tasks, "postponed_count": len(postponed_tasks),
            "all_deadlines_met_probability": st_eval["probability"], "wilson_90": st_eval["wilson_90"],
            "lift": b_lift, "lift_ci_90": {"low": b_low, "high": b_high, "confidence": 0.90},
            "step_lift": s_lift, "step_lift_ci_90": {"low": s_low, "high": s_high, "confidence": 0.90},
            "most_likely_break_day": st_eval["most_likely_break_day"], "break_day_probabilities": st_eval["break_day_probabilities"],
        })
        prev_eval = st_eval
    return options


def _run_greedy_search(
    ctx: _SearchContext, initial_state: _SearchState, baseline_eval: Dict[str, Any], norm_constraints: RehearsalConstraints,
    *, capped_edits: int, max_total_sim_runs: int, max_wall_seconds: float, started_at: float,
) -> Tuple[List[Dict[str, Any]], int, int, str]:
    if baseline_eval["probability"] >= 1.0:
        return [], ctx.sched[0], 1, "already_safe"
    runs = ctx.sched[0]
    if runs < 2:
        return [], runs, 1, "no_improving_edit"

    total_sim_runs, evaluations, latest_t = runs, 1, parse_hhmm(norm_constraints.latest_end_time)
    eval_cache: Dict[Tuple[FrozenSet[Any], FrozenSet[date], FrozenSet[date]], Dict[str, Any]] = {_state_cache_key(initial_state): baseline_eval}
    current_state, current_eval, last_returned_eval = initial_state, baseline_eval, baseline_eval
    qualifying_states: List[Tuple[_SearchState, Dict[str, Any]]] = []
    visited_keys = {_state_cache_key(initial_state)}
    stopped_reason = "no_improving_edit"

    while len(current_state.edits) < capped_edits:
        candidates = _generate_candidates(ctx, current_state, current_eval, norm_constraints)
        if not candidates:
            stopped_reason = "no_candidates"
            break
        best_primary: Optional[Tuple[Tuple[Any, ...], _CandidateStep, Dict[str, Any]]] = None
        best_secondary: Optional[Tuple[Tuple[Any, ...], _CandidateStep, Dict[str, Any]]] = None
        budget_reason: Optional[str] = None

        for cand in candidates:
            cand_eval, total_sim_runs, evaluations, budget_reason = _eval_with_budget(
                ctx, cand.next_state, latest_t=latest_t, eval_cache=eval_cache,
                total_sim_runs=total_sim_runs, evaluations=evaluations,
                max_total_sim_runs=max_total_sim_runs, started_at=started_at, max_wall_seconds=max_wall_seconds,
            )
            if cand_eval is None:
                break
            _, s_low, _ = paired_lift_interval_90(current_eval["outcomes"], cand_eval["outcomes"])
            _, b_low, _ = paired_lift_interval_90(baseline_eval["outcomes"], cand_eval["outcomes"])
            _, r_low, _ = paired_lift_interval_90(last_returned_eval["outcomes"], cand_eval["outcomes"])
            if b_low > 0.0 and r_low > 0.0 and cand_eval["success_count"] > last_returned_eval["success_count"] and cand_eval["success_count"] >= current_eval["success_count"]:
                p_rank = (0 if s_low > 0.0 else 1, -cand_eval["success_count"], -r_low, -s_low, cand.op_rank, cand.sort_key)
                if best_primary is None or p_rank < best_primary[0]:
                    best_primary = (p_rank, cand, cand_eval)
            elif best_primary is None and len(cand.next_state.edits) < capped_edits and cand_eval["success_count"] >= current_eval["success_count"]:
                _, sec_low, _ = paired_miss_reduction_interval_90(current_eval["unmet_counts"], cand_eval["unmet_counts"])
                if sec_low > 0.0:
                    sec_rank = (cand_eval["total_unmet"], -cand_eval["success_count"], -sec_low, cand.op_rank, cand.sort_key)
                    if best_secondary is None or sec_rank < best_secondary[0]:
                        best_secondary = (sec_rank, cand, cand_eval)

        if best_primary is not None:
            pruned_state, pruned_eval, total_sim_runs, evaluations, prune_budget = _prune_state_edits(
                ctx, best_primary[1].next_state, best_primary[2], baseline_eval, latest_t=latest_t, eval_cache=eval_cache,
                total_sim_runs=total_sim_runs, evaluations=evaluations,
                max_total_sim_runs=max_total_sim_runs, started_at=started_at, max_wall_seconds=max_wall_seconds,
            )
            qualifying_states.append((pruned_state, pruned_eval))
            current_state, current_eval, last_returned_eval = pruned_state, pruned_eval, pruned_eval
            if current_eval["probability"] >= 1.0:
                stopped_reason = "optimal"
                break
            if budget_reason is not None or prune_budget is not None:
                stopped_reason = budget_reason or prune_budget or "run_budget_exhausted"
                break
            if len(current_state.edits) >= capped_edits:
                stopped_reason = "max_edits"
                break
        elif best_secondary is not None and budget_reason is None:
            current_state, current_eval = best_secondary[1].next_state, best_secondary[2]
        else:
            stopped_reason = budget_reason if budget_reason is not None else "no_improving_edit"
            break

        cur_key = _state_cache_key(current_state)
        if cur_key in visited_keys:
            break
        visited_keys.add(cur_key)

    return _build_options_front(qualifying_states, baseline_eval), total_sim_runs, evaluations, stopped_reason


def search_rehearsal_options(
    tasks: Sequence[Mapping[str, Any]], free_windows: Optional[Sequence[Union[TimeWindow, Mapping[str, Any]]]] = None, *,
    busy_blocks: Optional[Sequence[Union[TimeWindow, Mapping[str, Any]]]] = None,
    work_start_time: Union[str, time] = "09:00:00", work_end_time: Union[str, time] = "18:00:00",
    work_days: Optional[Sequence[int]] = None, buffer_minutes: int = 15,
    constraints: Optional[Union[RehearsalConstraints, Mapping[str, Any]]] = None,
    dependencies: Optional[Mapping[int, Sequence[int]]] = None, now: Optional[Union[datetime, str]] = None,
    tz_name: Optional[str] = None, runs: int = DEFAULT_REHEARSAL_RUNS, seed: Union[int, str] = 42,
    overrun_distributions: Optional[Mapping[str, OverrunSpec]] = None, calibration_source: Optional[str] = None,
    spread_days: bool = False, horizon_days: int = 7, max_chunk_minutes: int = DEFAULT_MAX_CHUNK_MINUTES,
    max_edits: int = MAX_EDIT_DEPTH, max_total_sim_runs: int = DEFAULT_MAX_TOTAL_SIM_RUNS,
    max_wall_seconds: float = DEFAULT_MAX_WALL_SECONDS, fixed_slots: Optional[Mapping[int, Mapping[str, Any]]] = None,
    use_fast_path: bool = True,
) -> Dict[str, Any]:
    """Pure greedy search for the fewest edits (<=3) that improve deadline odds under CRN.

    ``fixed_slots`` (task id -> scheduled_start/scheduled_end) are fixed tasks outside the search: their
    slots order dependents, and a prerequisite of a fixed task slotted by the postpone date is never postponed.
    """
    if runs < 1 or runs > MAX_REHEARSAL_RUNS:
        raise ValueError(f"runs must be between 1 and {MAX_REHEARSAL_RUNS}")
    started_at, norm_constraints = py_time.monotonic(), normalize_constraints(constraints)
    safe_tz = resolve_timezone_name(tz_name)
    zone = resolve_zone(safe_tz)
    now_utc = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    horizon_dates, end_dt = rehearsal_horizon(now_utc, zone, horizon_days)
    start_dt = now_utc
    postpone_deadline = normalize_task_deadline(horizon_dates[-1] + timedelta(days=1), zone=zone)
    blocking_fixed = frozenset(
        int(fid) for fid, slot in (fixed_slots or {}).items() if _ensure_utc(slot["scheduled_start"]) <= postpone_deadline
    )
    w_start_t, w_end_t = _parse_time_str(work_start_time), _parse_time_str(work_end_time)
    base_work_days = frozenset(7 if int(d) == 0 else int(d) for d in (work_days or [1, 2, 3, 4, 5]))
    baseline_windows = tuple(_normalize_windows(free_windows)) if free_windows is not None else tuple(get_available_windows(
        busy_blocks or [], start_dt, end_dt, work_start_time=w_start_t, work_end_time=w_end_t,
        work_days=sorted(base_work_days), buffer_minutes=buffer_minutes, tz_name=safe_tz))
    priors: Dict[str, OverrunSpec] = dict(DEFAULT_DOMAIN_OVERRUN_PRIORS)
    for k, v in (overrun_distributions or {}).items():
        priors[str(k).lower().strip()] = v

    task_tuple = tuple(tasks)
    task_keys = tuple(t.get("id") if t.get("id") is not None else _task_crn_key(t, idx) for idx, t in enumerate(task_tuple))
    ctx = _SearchContext(
        tasks=task_tuple, task_keys=task_keys, task_by_key={k: t for k, t in zip(task_keys, task_tuple)},
        dependents_by_key=_extract_dependents_map(task_tuple, task_keys, dependencies, blocking_fixed), dependencies=dependencies,
        precomputed_runs=tuple(tuple(_build_single_run_tasks(task_tuple, priors, seed, r)) for r in range(runs)),
        baseline_windows=baseline_windows, baseline_window_dates=frozenset(w.start.astimezone(zone).date() for w in baseline_windows),
        busy_blocks=busy_blocks, bounds=(start_dt, end_dt, horizon_dates, safe_tz, zone),
        sched=(runs, w_start_t, w_end_t, base_work_days, work_days is not None, buffer_minutes, spread_days, max_chunk_minutes),
        fixed_existing=referenced_fixed_slots(fixed_slots, dependencies),
    )
    if use_fast_path and FastRunner.supports(task_tuple, spread_days):
        ctx = dataclasses.replace(ctx, fast=FastRunner(
            ctx.precomputed_runs, dependencies=dependencies, existing=ctx.fixed_existing, buffer_minutes=buffer_minutes,
            now_utc=start_dt, zone=zone, now_local_date=horizon_dates[0], horizon_end_date=horizon_dates[-1]))

    initial_state = _SearchState(frozenset(), frozenset(), frozenset(), ())
    baseline_eval = _evaluate_state(ctx, initial_state, latest_t=parse_hhmm(norm_constraints.latest_end_time))
    options, total_sim_runs, evaluations, stopped_reason = _run_greedy_search(
        ctx, initial_state, baseline_eval, norm_constraints, capped_edits=min(max(1, int(max_edits)), MAX_EDIT_DEPTH),
        max_total_sim_runs=max_total_sim_runs, max_wall_seconds=max_wall_seconds, started_at=started_at)
    is_safe = baseline_eval["probability"] >= 1.0
    relaxation_suggestions: List[Dict[str, Any]] = []
    if not is_safe and not options and runs >= 2:
        relaxation_suggestions, total_sim_runs, extra_evals = _probe_relaxations(
            ctx, initial_state, baseline_eval, norm_constraints, total_sim_runs=total_sim_runs,
            max_total_sim_runs=max_total_sim_runs, started_at=started_at, max_wall_seconds=max_wall_seconds)
        evaluations += extra_evals
    resolved_source = _resolve_calibration_source(overrun_distributions, calibration_source)
    return {
        "baseline": {
            "runs": runs, "seed": seed, "timezone": safe_tz, "horizon_days": [d.isoformat() for d in horizon_dates],
            "calibration_source": resolved_source, "is_prior_based": resolved_source == "prior",
            "all_deadlines_met_probability": baseline_eval["probability"], "wilson_90": baseline_eval["wilson_90"],
            "most_likely_break_day": baseline_eval["most_likely_break_day"], "break_day_probabilities": baseline_eval["break_day_probabilities"],
            "per_task_miss_probability": baseline_eval["per_task_miss_probability"],
        },
        "options": options, "constraints": norm_constraints.to_dict(), "is_safe": is_safe, "relaxation_suggestions": relaxation_suggestions,
        "search_stats": {
            "runs_per_evaluation": runs, "total_sim_runs": total_sim_runs, "max_total_sim_runs": max_total_sim_runs,
            "evaluations": evaluations, "elapsed_ms": int(round((py_time.monotonic() - started_at) * 1000)),
            "max_wall_seconds": max_wall_seconds, "stopped_reason": stopped_reason,
        },
    }


__all__ = ["DEFAULT_LATEST_END_TIME", "DEFAULT_MAX_TOTAL_SIM_RUNS", "DEFAULT_MAX_WALL_SECONDS", "MAX_EDIT_DEPTH",
           "MAX_EVENING_END_TIME", "RehearsalConstraints", "normalize_constraints", "paired_lift_interval_90",
           "paired_miss_reduction_interval_90", "parse_hhmm", "search_rehearsal_options"]
