"""
Compass — Empirical Task-Event Calibrator for Week Rehearsal.

Pure functions mapping owner-scoped ``task_events`` rows (from ``list_task_events``)
to calibrated per-domain ``DomainOverrunPrior`` distributions using Beta-Binomial
shrinkage toward documented domain slip priors.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from backend.services.rehearsal_sim import (
    DEFAULT_DOMAIN_OVERRUN_PRIORS,
    HISTORY_CALIBRATION_SOURCE,
    PRIOR_CALIBRATION_SOURCE,
    DomainOverrunPrior,
)
from backend.services.scheduler import _raw_due, normalize_task_deadline
from backend.services.user_timezone import resolve_zone

MIN_CALIBRATION_EVENTS = 15

# Documented Beta prior strength (pseudo-tasks) and per-domain prior slip rates.
BETA_PRIOR_STRENGTH = 8.0
PRIOR_SLIP_RATES: Dict[str, float] = {
    "hackathon": 0.35,
    "code": 0.25,
    "coursework": 0.20,
    "general": 0.15,
    "other": 0.20,
}

# Strict bounds for calibrated Triangular(low, mode, high) duration multipliers.
CALIBRATION_BOUNDS: Dict[str, Tuple[float, float]] = {
    "low": (0.75, 1.20),
    "mode": (0.95, 2.00),
    "high": (1.15, 3.00),
}
_SHIFT_WEIGHTS = {"low": 0.15, "mode": 0.50, "high": 1.00}


@dataclass(frozen=True)
class CalibrationResult:
    """Calibrated per-domain priors plus metadata exposed on the API response."""

    source: str
    events: int
    priors: Dict[str, DomainOverrunPrior]
    per_domain: Dict[str, Dict[str, Any]]
    tasks_with_outcome: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source,
            "events": self.events,
            "tasks_with_outcome": self.tasks_with_outcome,
            "per_domain": self.per_domain,
        }


def _parse_dt(val: Any) -> Optional[datetime]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    if isinstance(val, str):
        clean = val.strip()
        if not clean:
            return None
        try:
            parsed = datetime.fromisoformat(clean.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(float(value), low), high)


def _normalize_domain(raw_domain: Any, known_domains: Mapping[str, DomainOverrunPrior]) -> str:
    clean = str(raw_domain or "general").lower().strip()
    if clean in known_domains:
        return clean
    return "general"


def is_slip_event(event: Mapping[str, Any]) -> bool:
    """Return True if a task_events row is evidence of a schedule slip."""
    old_start = _parse_dt(event.get("old_scheduled_start"))
    new_start = _parse_dt(event.get("new_scheduled_start"))
    if old_start is not None and new_start is not None and new_start > old_start:
        return True
    old_status = str(event.get("old_status") or "").lower().strip()
    new_status = str(event.get("new_status") or "").lower().strip()
    return new_status == "overdue" and old_status != "overdue"


def is_done_transition(event: Mapping[str, Any]) -> bool:
    """Return True if a task_events row records transitioning into ``done``."""
    old_status = str(event.get("old_status") or "").lower().strip()
    new_status = str(event.get("new_status") or "").lower().strip()
    return new_status == "done" and old_status != "done"


def is_late_done_event(event: Mapping[str, Any], zone: Any = None) -> bool:
    """True when a transition into ``done`` happened after the task's deadline (a slip without "overdue")."""
    if not is_done_transition(event):
        return False
    deadline = normalize_task_deadline(_raw_due(dict(event)), zone=zone)
    done_at = _parse_dt(event.get("created_at"))
    return deadline is not None and done_at is not None and done_at > deadline


def _adjust_prior(base: DomainOverrunPrior, delta_slip: float, source: str) -> DomainOverrunPrior:
    low = _clamp(base.low + _SHIFT_WEIGHTS["low"] * delta_slip, *CALIBRATION_BOUNDS["low"])
    mode = _clamp(base.mode + _SHIFT_WEIGHTS["mode"] * delta_slip, *CALIBRATION_BOUNDS["mode"])
    high = _clamp(base.high + _SHIFT_WEIGHTS["high"] * delta_slip, *CALIBRATION_BOUNDS["high"])
    low = min(low, mode)
    high = max(high, mode)
    return DomainOverrunPrior(
        low=round(low, 4),
        mode=round(mode, 4),
        high=round(high, 4),
        source=source,
    )


def calibrate_overrun_priors(
    events: Sequence[Mapping[str, Any]],
    *,
    base_priors: Optional[Mapping[str, DomainOverrunPrior]] = None,
    task_domains: Optional[Mapping[Any, str]] = None,
    min_events: int = MIN_CALIBRATION_EVENTS,
    tz_name: Optional[str] = None,
) -> CalibrationResult:
    """Estimate per-domain overrun distributions from owner-scoped ``task_events`` rows.

    Each task contributes one outcome: slipped (rescheduled later, went overdue, or completed after
    its ``due_at``/``due_date`` deadline in ``tz_name``) or on time (completed with no slip).
    Below ``min_events`` (default 15) distinct tasks with an outcome, returns ``base_priors``
    unchanged with ``source="prior"``. Otherwise applies Beta shrinkage toward ``PRIOR_SLIP_RATES``
    and shifts/widens each domain's triangular prior within ``CALIBRATION_BOUNDS``.
    """
    priors_in: Dict[str, DomainOverrunPrior] = dict(base_priors or DEFAULT_DOMAIN_OVERRUN_PRIORS)
    zone = resolve_zone(tz_name)
    # Only slips and completions say anything about pace; deletes and other edits are not evidence.
    total_events = sum(1 for ev in events if is_slip_event(ev) or is_done_transition(ev))

    # Track per-task outcomes so repeated reschedules on one task do not outweigh other tasks,
    # and a later "done" click never erases an earlier slip on the same task.
    task_outcomes: Dict[Any, Dict[str, Any]] = {}
    for idx, ev in enumerate(events):
        tid = ev.get("task_id")
        task_key = ("id", tid) if tid is not None else ("anon", idx)
        raw_dom = ev.get("domain")
        if raw_dom is None and task_domains is not None and tid is not None:
            raw_dom = task_domains.get(tid)
        domain = _normalize_domain(raw_dom, priors_in)

        state = task_outcomes.setdefault(task_key, {"domain": domain, "slipped": False, "done": False})
        if raw_dom is not None:
            state["domain"] = domain
        if is_slip_event(ev) or is_late_done_event(ev, zone):
            state["slipped"] = True
        elif is_done_transition(ev):
            state["done"] = True
    tasks_with_outcome = sum(1 for st in task_outcomes.values() if st["slipped"] or st["done"])

    if tasks_with_outcome < min_events:
        unchanged = {
            dom: DomainOverrunPrior(low=p.low, mode=p.mode, high=p.high, source=PRIOR_CALIBRATION_SOURCE)
            for dom, p in priors_in.items()
        }
        per_domain = {
            dom: {
                "n": 0,
                "slips": 0,
                "on_time": 0,
                "prior_slip_rate": round(PRIOR_SLIP_RATES.get(dom, 0.20), 4),
                "slip_rate": round(PRIOR_SLIP_RATES.get(dom, 0.20), 4),
                "low": p.low,
                "mode": p.mode,
                "high": p.high,
                "source": PRIOR_CALIBRATION_SOURCE,
            }
            for dom, p in unchanged.items()
        }
        return CalibrationResult(
            source=PRIOR_CALIBRATION_SOURCE,
            events=total_events,
            priors=unchanged,
            per_domain=per_domain,
            tasks_with_outcome=tasks_with_outcome,
        )

    domain_counts: Dict[str, Dict[str, int]] = {
        dom: {"slips": 0, "on_time": 0} for dom in priors_in
    }
    for state in task_outcomes.values():
        dom = state["domain"]
        bucket = domain_counts.setdefault(dom, {"slips": 0, "on_time": 0})
        if state["slipped"]:
            bucket["slips"] += 1
        elif state["done"]:
            bucket["on_time"] += 1

    calibrated_priors: Dict[str, DomainOverrunPrior] = {}
    per_domain: Dict[str, Dict[str, Any]] = {}
    for dom, base in priors_in.items():
        counts = domain_counts.get(dom, {"slips": 0, "on_time": 0})
        slips = counts["slips"]
        on_time = counts["on_time"]
        n = slips + on_time

        prior_rate = PRIOR_SLIP_RATES.get(dom, 0.20)
        alpha_0 = BETA_PRIOR_STRENGTH * prior_rate
        beta_0 = BETA_PRIOR_STRENGTH * (1.0 - prior_rate)
        post_rate = (alpha_0 + slips) / (alpha_0 + beta_0 + n)
        delta_slip = post_rate - prior_rate

        adjusted = _adjust_prior(base, delta_slip, HISTORY_CALIBRATION_SOURCE)
        calibrated_priors[dom] = adjusted
        per_domain[dom] = {
            "n": n,
            "slips": slips,
            "on_time": on_time,
            "prior_slip_rate": round(prior_rate, 4),
            "slip_rate": round(post_rate, 4),
            "low": adjusted.low,
            "mode": adjusted.mode,
            "high": adjusted.high,
            "source": HISTORY_CALIBRATION_SOURCE,
        }

    return CalibrationResult(
        source=HISTORY_CALIBRATION_SOURCE,
        events=total_events,
        priors=calibrated_priors,
        per_domain=per_domain,
        tasks_with_outcome=tasks_with_outcome,
    )


__all__ = [
    "BETA_PRIOR_STRENGTH",
    "CALIBRATION_BOUNDS",
    "CalibrationResult",
    "MIN_CALIBRATION_EVENTS",
    "PRIOR_SLIP_RATES",
    "calibrate_overrun_priors",
    "is_done_transition",
    "is_late_done_event",
    "is_slip_event",
]
