"""
Unit tests for empirical task-event calibration (Beta shrinkage to overrun priors).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.services.rehearsal_calibration import (
    CALIBRATION_BOUNDS,
    MIN_CALIBRATION_EVENTS,
    PRIOR_SLIP_RATES,
    calibrate_overrun_priors,
    is_done_transition,
    is_slip_event,
)
from backend.services.rehearsal_sim import (
    DEFAULT_DOMAIN_OVERRUN_PRIORS,
    HISTORY_CALIBRATION_SOURCE,
    PRIOR_CALIBRATION_SOURCE,
)


def _t(hours: int) -> datetime:
    return datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc) + timedelta(hours=hours)


def test_below_threshold_returns_priors_unchanged():
    """Fewer than 15 events total returns default priors unchanged with source='prior'."""
    events = [
        {
            "task_id": i,
            "domain": "code",
            "old_status": "open",
            "new_status": "overdue",
            "old_scheduled_start": None,
            "new_scheduled_start": None,
        }
        for i in range(MIN_CALIBRATION_EVENTS - 1)
    ]

    res = calibrate_overrun_priors(events)
    assert res.source == PRIOR_CALIBRATION_SOURCE
    assert res.events == MIN_CALIBRATION_EVENTS - 1
    for dom, base in DEFAULT_DOMAIN_OVERRUN_PRIORS.items():
        got = res.priors[dom]
        assert (got.low, got.mode, got.high) == (base.low, base.mode, base.high)
        assert got.source == PRIOR_CALIBRATION_SOURCE
        assert res.per_domain[dom]["n"] == 0
        assert res.per_domain[dom]["source"] == PRIOR_CALIBRATION_SOURCE


def test_slip_and_ontime_evidence_rules():
    """Push-back and overdue count as slip; done counts on-time only when task never slipped."""
    # Push-back: later scheduled_start is slip; initial set, clear, or earlier move is not
    assert is_slip_event({"old_scheduled_start": _t(1), "new_scheduled_start": _t(3)}) is True
    assert is_slip_event({"old_scheduled_start": None, "new_scheduled_start": _t(1)}) is False
    assert is_slip_event({"old_scheduled_start": _t(3), "new_scheduled_start": None}) is False
    assert is_slip_event({"old_scheduled_start": _t(3), "new_scheduled_start": _t(1)}) is False
    assert is_slip_event({"old_status": "open", "new_status": "overdue"}) is True
    assert is_slip_event({"old_status": "overdue", "new_status": "overdue"}) is False

    assert is_done_transition({"old_status": "in_progress", "new_status": "done"}) is True
    assert is_done_transition({"old_status": "done", "new_status": "done"}) is False

    # Task 1 slipped then was marked done -> counts as 1 slip, 0 on-time (no batch-tick erasure)
    # Tasks 2..15 completed done without slip -> 14 on-time
    events = [
        {"task_id": 1, "domain": "code", "old_scheduled_start": _t(0), "new_scheduled_start": _t(4), "old_status": "open", "new_status": "open"},
        {"task_id": 1, "domain": "code", "old_status": "open", "new_status": "done", "old_scheduled_start": None, "new_scheduled_start": None},
    ]
    events.extend(
        {"task_id": tid, "domain": "code", "old_status": "open", "new_status": "done", "old_scheduled_start": None, "new_scheduled_start": None}
        for tid in range(2, 16)
    )

    res = calibrate_overrun_priors(events)
    assert res.source == HISTORY_CALIBRATION_SOURCE
    assert res.events == 16
    code_stats = res.per_domain["code"]
    assert code_stats["n"] == 15
    assert code_stats["slips"] == 1
    assert code_stats["on_time"] == 14
    assert code_stats["slip_rate"] < PRIOR_SLIP_RATES["code"]
    # Lower slip rate narrows/shifts downward relative to base prior
    assert res.priors["code"].high < DEFAULT_DOMAIN_OVERRUN_PRIORS["code"].high
    assert res.priors["code"].source == HISTORY_CALIBRATION_SOURCE


def test_high_slip_history_widens_and_shifts_prior_within_bounds():
    """Frequent slips widen/shift the overrun prior upward, clamped within CALIBRATION_BOUNDS."""
    events = [
        {"task_id": tid, "domain": "hackathon", "old_status": "open", "new_status": "overdue"}
        for tid in range(1, 201)
    ]
    res = calibrate_overrun_priors(events)
    assert res.source == HISTORY_CALIBRATION_SOURCE
    assert res.events == 200
    hack = res.priors["hackathon"]
    base = DEFAULT_DOMAIN_OVERRUN_PRIORS["hackathon"]
    assert hack.mode > base.mode
    assert hack.high > base.high
    assert CALIBRATION_BOUNDS["low"][0] <= hack.low <= CALIBRATION_BOUNDS["low"][1]
    assert CALIBRATION_BOUNDS["mode"][0] <= hack.mode <= CALIBRATION_BOUNDS["mode"][1]
    assert CALIBRATION_BOUNDS["high"][0] <= hack.high <= CALIBRATION_BOUNDS["high"][1]
    assert hack.low <= hack.mode <= hack.high


def test_empty_and_unknown_domain_events_stay_bounded():
    """Zero events returns prior; >=15 neutral events with unknown domain stays bounded."""
    empty_res = calibrate_overrun_priors([])
    assert empty_res.source == PRIOR_CALIBRATION_SOURCE
    assert empty_res.events == 0

    # 15 done transitions on an unknown domain map onto "general"
    events = [
        {"task_id": tid, "domain": "mystery", "old_status": "open", "new_status": "done"}
        for tid in range(1, 16)
    ]
    res = calibrate_overrun_priors(events)
    assert res.source == HISTORY_CALIBRATION_SOURCE
    assert res.per_domain["general"]["n"] == 15
    assert res.per_domain["general"]["on_time"] == 15
    gen = res.priors["general"]
    assert CALIBRATION_BOUNDS["low"][0] <= gen.low <= gen.mode <= gen.high <= CALIBRATION_BOUNDS["high"][1]
