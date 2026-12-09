"""
Unit tests for the pure greedy Week Rehearsal fix-options search.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.services.rehearsal_search import (
    MAX_EDIT_DEPTH,
    RehearsalConstraints,
    paired_lift_interval_90,
    search_rehearsal_options,
)
from backend.services.scheduler import TimeWindow


def _weekday_windows(start_day: datetime, num_days: int = 5, start_h: int = 9, end_h: int = 18) -> list[TimeWindow]:
    return [
        TimeWindow(
            start=(start_day + timedelta(days=i)).replace(hour=start_h, minute=0, second=0, microsecond=0),
            end=(start_day + timedelta(days=i)).replace(hour=end_h, minute=0, second=0, microsecond=0),
        )
        for i in range(num_days)
    ]


def test_feasible_week_returns_no_options():
    """An already-safe week returns is_safe=True, empty options, and no relaxations."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5)
    tasks = [
        {"id": 1, "title": "Quick Fix", "domain": "code", "priority": "medium", "duration_minutes": 60, "due_date": "2026-12-11"},
        {"id": 2, "title": "Read Notes", "domain": "coursework", "priority": "low", "duration_minutes": 45, "due_date": "2026-12-11"},
    ]

    res = search_rehearsal_options(tasks, windows, now=now, tz_name="UTC", runs=60, seed=42)

    assert res["is_safe"] is True
    assert res["baseline"]["all_deadlines_met_probability"] == 1.0
    assert res["options"] == []
    assert res["relaxation_suggestions"] == []
    assert res["search_stats"]["stopped_reason"] == "already_safe"


def test_search_is_deterministic_with_same_seed():
    """Identical inputs and seed produce byte-for-byte identical search outputs (except elapsed_ms)."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    windows = _weekday_windows(now, num_days=2, start_h=9, end_h=12)  # 180m/day Mon & Tue
    tasks = [
        {"id": 10, "title": "Sprint Core", "domain": "code", "priority": "urgent", "duration_minutes": 180, "due_date": "2026-12-08"},
        {"id": 11, "title": "Essay Draft", "domain": "coursework", "priority": "medium", "duration_minutes": 180, "due_date": "2026-12-08"},
    ]
    constraints = RehearsalConstraints(latest_end_time="22:00", protected_task_ids=(), allow_weekends=True, allow_postpone=True)

    r1 = search_rehearsal_options(tasks, windows, work_end_time="12:00:00", constraints=constraints, now=now, tz_name="UTC", runs=50, seed=7)
    r2 = search_rehearsal_options(tasks, windows, work_end_time="12:00:00", constraints=constraints, now=now, tz_name="UTC", runs=50, seed=7)

    r1_clean = {**r1, "search_stats": {k: v for k, v in r1["search_stats"].items() if k != "elapsed_ms"}}
    r2_clean = {**r2, "search_stats": {k: v for k, v in r2["search_stats"].items() if k != "elapsed_ms"}}
    assert r1_clean == r2_clean
    assert len(r1["options"]) >= 1


def test_protected_task_and_urgent_task_never_postponed():
    """Tasks in protected_task_ids or with urgent priority are never postponed."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    # Only 2 hours free Mon & Tue (240m total), no evenings or weekends allowed
    windows = _weekday_windows(now, num_days=2, start_h=9, end_h=11)
    tasks = [
        {"id": 101, "title": "Protected Essay", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-08"},
        {"id": 102, "title": "Urgent Demo", "domain": "general", "priority": "urgent", "duration_minutes": 120, "due_date": "2026-12-08"},
        {"id": 103, "title": "Optional Cleanup", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-08"},
    ]
    constraints = RehearsalConstraints(
        latest_end_time="11:00",
        protected_task_ids=(101,),
        allow_weekends=False,
        allow_postpone=True,
    )

    res = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="11:00:00",
        constraints=constraints, now=now, tz_name="UTC", runs=40, seed=11,
        overrun_distributions={"general": 1.0},
    )

    assert res["options"], "Should postpone unprotected non-urgent task 103"
    all_edits = [e for opt in res["options"] for e in opt["edits"]]
    assert all(e["type"] == "postpone_task" for e in all_edits)
    moved_ids = {e["task_id"] for e in all_edits}
    assert 101 not in moved_ids
    assert 102 not in moved_ids
    assert 103 in moved_ids


def test_constraints_are_never_violated():
    """latest_end_time, allow_weekends=False, allow_postpone=False, and 22:00 cap are strictly enforced."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    windows = _weekday_windows(now, num_days=5, start_h=9, end_h=18)  # 540m/day Mon-Fri
    tasks = [
        # Mon-Fri total = 2700m; 2400m on Mon-Tue overflows Mon-Tue -> needs evening/weekend/postpone
        {"id": 1, "title": "Protected Urgent", "domain": "general", "priority": "urgent", "duration_minutes": 900, "due_date": "2026-12-08"},
        {"id": 2, "title": "Heavy Code", "domain": "general", "priority": "high", "duration_minutes": 480, "due_date": "2026-12-08"},
    ]

    # Case 1: latest_end_time="20:00", allow_weekends=False, allow_postpone=False -> evenings capped at 20:00, no weekend/postpone
    c1 = RehearsalConstraints(latest_end_time="20:00", allow_weekends=False, allow_postpone=False)
    res1 = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="18:00:00",
        constraints=c1, now=now, tz_name="UTC", runs=40, seed=3, overrun_distributions={"general": 1.0},
    )
    for opt in res1["options"]:
        assert opt["edit_count"] <= MAX_EDIT_DEPTH
        for e in opt["edits"]:
            assert e["type"] == "add_evening_block"
            assert e["end_time"] <= "20:00"

    # Case 2: latest_end_time="23:30" still caps evening blocks at 22:00
    c2 = RehearsalConstraints(latest_end_time="23:30", allow_weekends=False, allow_postpone=False)
    res2 = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="18:00:00",
        constraints=c2, now=now, tz_name="UTC", runs=40, seed=3, overrun_distributions={"general": 1.0},
    )
    for opt in res2["options"]:
        for e in opt["edits"]:
            assert e["type"] == "add_evening_block"
            assert e["end_time"] <= "22:00"

    # Case 3: all relaxation options disabled -> returns no options AND suggests which rule to relax
    c3 = RehearsalConstraints(latest_end_time="18:00", allow_weekends=False, allow_postpone=False)
    res3 = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="18:00:00",
        constraints=c3, now=now, tz_name="UTC", runs=40, seed=3, overrun_distributions={"general": 1.0},
    )
    assert res3["is_safe"] is False
    assert res3["options"] == []
    assert len(res3["relaxation_suggestions"]) >= 1
    suggested_rules = {s["rule"] for s in res3["relaxation_suggestions"]}
    assert suggested_rules <= {"allow_weekends", "latest_end_time", "allow_postpone"}


def test_paired_lift_ci_rejects_noise_and_pareto_front_is_capped_at_three():
    """Paired 90% CI rejects tiny noisy improvements and options cap at <= 3 edits with rising odds."""
    # 2 flips out of 100 is not statistically significant at 90% CI
    base = [False] * 100
    noisy = [True, True] + [False] * 98
    lift, low, high = paired_lift_interval_90(base, noisy)
    assert lift == pytest.approx(0.02)
    assert low <= 0.0 < high

    # 4 flips out of 100 with 0 regressions is strictly above 0
    real = [True] * 4 + [False] * 96
    lift2, low2, _ = paired_lift_interval_90(base, real)
    assert lift2 == pytest.approx(0.04)
    assert low2 > 0.0

    # Multi-step improvement stops at <= 3 edits on the fewest-edits vs odds front
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5, start_h=9, end_h=12)  # 180m/day
    tasks = [
        {"id": 1, "title": "Task A", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 2, "title": "Task B", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 3, "title": "Task C", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 4, "title": "Task D", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
    ]
    res = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="12:00:00",
        constraints=RehearsalConstraints(latest_end_time="14:00", allow_weekends=False, allow_postpone=True),
        now=now, tz_name="UTC", runs=30, seed=5, overrun_distributions={"general": 1.0},
    )
    assert 1 <= len(res["options"]) <= MAX_EDIT_DEPTH
    for i, opt in enumerate(res["options"]):
        assert 1 <= opt["edit_count"] <= MAX_EDIT_DEPTH
        assert opt["lift"] > 0.0
        assert opt["lift_ci_90"]["low"] > 0.0
        assert "step_lift_ci_90" in opt
        assert len(opt["edits_summary"]) == opt["edit_count"]
        if i > 0:
            assert opt["edit_count"] > res["options"][i - 1]["edit_count"]
            assert opt["all_deadlines_met_probability"] > res["options"][i - 1]["all_deadlines_met_probability"]


def test_two_edits_needed_plateau_and_postpone_reporting():
    """Plateau search takes intermediate miss-reducing steps, returns only valid options, and reports postponed tasks."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    windows = _weekday_windows(now, num_days=2, start_h=9, end_h=12)  # 180m/day Mon & Tue
    tasks = [
        {"id": 1, "title": "Mon A", "domain": "general", "priority": "medium", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 2, "title": "Mon B", "domain": "general", "priority": "medium", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 3, "title": "Tue A", "domain": "general", "priority": "medium", "duration_minutes": 120, "due_date": "2026-12-08"},
        {"id": 4, "title": "Tue B", "domain": "general", "priority": "medium", "duration_minutes": 120, "due_date": "2026-12-08"},
    ]

    # Case 1: Two evening edits needed across Mon & Tue (every 1-edit prefix still has P(all met) == 0)
    res_evenings = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="12:00:00",
        constraints=RehearsalConstraints(latest_end_time="14:00", allow_weekends=False, allow_postpone=False),
        now=now, tz_name="UTC", runs=30, seed=5, overrun_distributions={"general": 1.0},
    )
    assert len(res_evenings["options"]) == 1
    opt = res_evenings["options"][0]
    assert opt["edit_count"] == 2
    assert opt["all_deadlines_met_probability"] == 1.0
    assert opt["lift"] > 0.0
    assert opt["lift_ci_90"]["low"] > 0.0
    assert opt["postponed_count"] == 0
    assert opt["postponed_tasks"] == []

    # Case 2: Postponing does not score as a plateau gain by itself; when postponed later, it is reported as postponed
    tasks_one_day = [
        {"id": 11, "title": "Mon 1", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 12, "title": "Mon 2", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 13, "title": "Mon 3", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
    ]
    res_mixed = search_rehearsal_options(
        tasks_one_day, windows, work_start_time="09:00:00", work_end_time="12:00:00",
        constraints=RehearsalConstraints(latest_end_time="14:00", allow_weekends=False, allow_postpone=True),
        now=now, tz_name="UTC", runs=30, seed=5, overrun_distributions={"general": 1.0},
    )
    assert len(res_mixed["options"]) == 1
    mixed_opt = res_mixed["options"][0]
    assert mixed_opt["edit_count"] == 2
    assert mixed_opt["all_deadlines_met_probability"] == 1.0
    assert mixed_opt["lift_ci_90"]["low"] > 0.0
    assert [e["type"] for e in mixed_opt["edits"]] == ["add_evening_block", "postpone_task"]
    assert mixed_opt["postponed_count"] == 1
    assert len(mixed_opt["postponed_tasks"]) == 1
    assert mixed_opt["postponed_tasks"][0]["status"] == "postponed"


def test_protected_task_never_postponed_on_plateau():
    """Protected tasks remain immovable both on intermediate plateau steps and final options."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    windows = _weekday_windows(now, num_days=2, start_h=9, end_h=12)  # 180m/day Mon & Tue
    tasks = [
        {"id": 101, "title": "Protected Mon", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        {"id": 102, "title": "Extra Mon", "domain": "general", "priority": "low", "duration_minutes": 120, "due_date": "2026-12-07"},
        # 150 + 15 buffer + 150 = 315 min > the 300 min a Tue evening block gives, so Tue needs a postpone.
        {"id": 103, "title": "Flexible Tue", "domain": "general", "priority": "low", "duration_minutes": 150, "due_date": "2026-12-08"},
        {"id": 104, "title": "Protected Tue", "domain": "general", "priority": "low", "duration_minutes": 150, "due_date": "2026-12-08"},
    ]
    constraints = RehearsalConstraints(
        latest_end_time="14:00",
        protected_task_ids=(101, 104),
        allow_weekends=False,
        allow_postpone=True,
    )

    res = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="12:00:00",
        constraints=constraints, now=now, tz_name="UTC", runs=30, seed=11,
        overrun_distributions={"general": 1.0},
    )

    assert len(res["options"]) == 1
    opt = res["options"][0]
    assert opt["edit_count"] == 2
    assert opt["all_deadlines_met_probability"] == 1.0
    assert opt["lift_ci_90"]["low"] > 0.0
    moved_ids = {e.get("task_id") for e in opt["edits"] if e["type"] == "postpone_task"}
    assert 101 not in moved_ids
    assert 104 not in moved_ids
    assert 103 in moved_ids
    assert {p["task_id"] for p in opt["postponed_tasks"]} == moved_ids


def test_total_sim_runs_and_wall_time_bounds():
    """Search respects max_total_sim_runs and max_wall_seconds hard bounds."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5, start_h=9, end_h=11)
    tasks = [
        {"id": i, "title": f"Heavy {i}", "domain": "code", "priority": "medium", "duration_minutes": 180, "due_date": "2026-12-08"}
        for i in range(1, 6)
    ]

    bounded_runs = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="11:00:00",
        now=now, tz_name="UTC", runs=30, seed=1, max_total_sim_runs=120,
    )
    assert bounded_runs["search_stats"]["total_sim_runs"] <= 120

    bounded_time = search_rehearsal_options(
        tasks, windows, work_start_time="09:00:00", work_end_time="11:00:00",
        now=now, tz_name="UTC", runs=30, seed=1, max_wall_seconds=0.0,
    )
    assert bounded_time["search_stats"]["stopped_reason"] == "wall_time_exhausted"
    assert bounded_time["search_stats"]["evaluations"] == 1
