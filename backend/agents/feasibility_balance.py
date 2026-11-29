"""Make a triage plan agree with one capacity figure (days x hours per day).

The model's plan could disagree with its own arithmetic (for example 12h against 10h reported as 150%,
or an empty keep/defer/drop list while tasks exist). `normalize_plan` recomputes demand, overflow,
utilisation and verdict from that single capacity and rebuilds the buckets deterministically: highest
priority, then earliest due date, is kept first until capacity is full; the rest (lowest priority, latest
due) is deferred when time-sensitive and dropped otherwise.
"""

from __future__ import annotations

from typing import Any, List, Optional

_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
_FAR = "9999-12-31"
AT_RISK_FACTOR = 1.15
_EPS = 1e-9


def _sort_key(load: Any) -> tuple:
    return (_RANK.get(str(load.priority), 2), load.due_date or _FAR)


def _hours(loads: List[Any]) -> float:
    return round(sum(float(t.estimated_hours) for t in loads), 2)


def _with_missing(plan: Any, all_loads: Optional[List[Any]]) -> List[Any]:
    """Every load in the plan, plus any task the model left out of all three lists."""
    loads = list(plan.keep) + list(plan.defer) + list(plan.drop)
    seen = {t.task_id for t in loads}
    for t in all_loads or []:
        if t.task_id not in seen:
            loads.append(t)
            seen.add(t.task_id)
    return loads


def _rebuild(plan: Any, loads: List[Any], capacity: float) -> None:
    keep: List[Any] = []
    defer: List[Any] = []
    drop: List[Any] = []
    running = 0.0
    for t in sorted(loads, key=_sort_key):
        if running + float(t.estimated_hours) <= capacity + _EPS:
            keep.append(t)
            running += float(t.estimated_hours)
        elif t.priority in ("urgent", "high") or t.due_date:
            t.rationale = "over capacity: lower priority or later due, so deferred"
            defer.append(t)
        else:
            t.rationale = "over capacity and not time-sensitive: dropped"
            drop.append(t)
    plan.keep, plan.defer, plan.drop = keep, defer, drop


def normalize_plan(plan: Any, capacity: float, all_loads: Optional[List[Any]] = None) -> Any:
    """Recompute the verdict numbers from `capacity` and rebuild the buckets (in place). Returns the plan."""
    loads = _with_missing(plan, all_loads)
    if not loads or capacity <= 0:
        return plan
    _rebuild(plan, loads, capacity)
    demand = _hours(loads)
    over = round(max(0.0, demand - capacity), 2)
    v = plan.verdict
    v.demand_hours = demand
    v.capacity_hours = round(capacity, 2)
    v.overcommit_hours = over
    v.utilisation_pct = round(demand / capacity * 100.0, 1)
    if demand <= capacity + _EPS:
        v.verdict = "FEASIBLE"
    elif demand <= capacity * AT_RISK_FACTOR:
        v.verdict = "AT_RISK"
    else:
        v.verdict = "INFEASIBLE"
    v.must_cut_hours = over if v.verdict == "INFEASIBLE" else 0.0
    v.reasoning = f"{demand:g}h of work against {capacity:g}h available: {v.utilisation_pct}% utilisation, {over:g}h over."
    return plan
