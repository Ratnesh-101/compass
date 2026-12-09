"""
Unit tests for the deterministic Monte Carlo week rehearsal simulator.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.services.rehearsal_sim import (
    DEFAULT_DOMAIN_OVERRUN_PRIORS,
    PRIOR_CALIBRATION_SOURCE,
    _build_single_run_tasks,
    draw_unit_uniform,
    run_rehearsal_simulation,
    wilson_interval_90,
)
from backend.services.scheduler import TimeWindow


def _weekday_windows(start_day: datetime, num_days: int = 5) -> list[TimeWindow]:
    """Create 09:00-18:00 UTC windows for ``num_days`` consecutive days."""
    windows: list[TimeWindow] = []
    for i in range(num_days):
        d = start_day + timedelta(days=i)
        windows.append(
            TimeWindow(
                start=d.replace(hour=9, minute=0, second=0, microsecond=0),
                end=d.replace(hour=18, minute=0, second=0, microsecond=0),
            )
        )
    return windows


def test_determinism_and_seed_variation():
    """Identical inputs and seed yield identical results; different seeds vary CRN draws."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = [TimeWindow(start=now.replace(hour=9), end=now.replace(hour=12))]
    tasks = [
        {"id": 10, "title": "Borderline Lab", "domain": "hackathon", "priority": "high", "duration_minutes": 140, "due_date": "2026-12-07"},
    ]

    r1 = run_rehearsal_simulation(tasks, windows, now=now, tz_name="UTC", runs=100, seed=77)
    r2 = run_rehearsal_simulation(tasks, windows, now=now, tz_name="UTC", runs=100, seed=77)
    assert r1 == r2

    assert draw_unit_uniform(77, 0, "id:10") != draw_unit_uniform(78, 0, "id:10")
    assert 0.0 <= draw_unit_uniform(77, 0, "id:10") < 1.0


def test_common_random_numbers_order_and_plan_independence():
    """CRN draw depends only on (seed, run_index, task_id), not list order."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5)
    t1 = {"id": 1, "title": "Task One", "domain": "code", "priority": "high", "duration_minutes": 120, "due_date": "2026-12-08"}
    t2 = {"id": 2, "title": "Task Two", "domain": "coursework", "priority": "medium", "duration_minutes": 90, "due_date": "2026-12-09"}
    t3 = {"id": 3, "title": "Task Three", "domain": "hackathon", "priority": "low", "duration_minutes": 180, "due_date": "2026-12-11"}

    # Reordering tasks produces identical simulation results
    res_forward = run_rehearsal_simulation([t1, t2, t3], windows, now=now, tz_name="UTC", runs=60, seed=42)
    res_reverse = run_rehearsal_simulation([t3, t2, t1], windows, now=now, tz_name="UTC", runs=60, seed=42)
    assert res_forward["all_deadlines_met_probability"] == res_reverse["all_deadlines_met_probability"]
    assert res_forward["wilson_90"] == res_reverse["wilson_90"]
    assert res_forward["break_day_probabilities"] == res_reverse["break_day_probabilities"]
    assert res_forward["sample_timeline"] == res_reverse["sample_timeline"]

    # Adding or editing task 2/3 never alters task 1's simulated duration in any run
    t2_modified = {**t2, "duration_minutes": 300}
    for run_idx in range(25):
        plan_a = _build_single_run_tasks([t1, t2], DEFAULT_DOMAIN_OVERRUN_PRIORS, seed=42, run_index=run_idx)
        plan_b = _build_single_run_tasks([t3, t2_modified, t1], DEFAULT_DOMAIN_OVERRUN_PRIORS, seed=42, run_index=run_idx)
        dur_a = next(t["duration_minutes"] for t in plan_a if t["id"] == 1)
        dur_b = next(t["duration_minutes"] for t in plan_b if t["id"] == 1)
        assert dur_a == dur_b


def test_obviously_feasible_week_returns_one():
    """An easily feasible week has probability 1.0, no break day, and high=1.0 Wilson bound."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5)
    tasks = [
        {"id": 1, "title": "Quick PR", "domain": "code", "priority": "medium", "duration_minutes": 60, "due_date": "2026-12-11"},
        {"id": 2, "title": "Read Chapter", "domain": "coursework", "priority": "low", "duration_minutes": 45, "due_date": "2026-12-11"},
    ]

    res = run_rehearsal_simulation(tasks, windows, now=now, tz_name="UTC", runs=200, seed=1)

    assert res["all_deadlines_met_probability"] == 1.0
    assert res["most_likely_break_day"] is None
    assert res["wilson_90"]["high"] == 1.0
    assert 0.95 < res["wilson_90"]["low"] < 1.0
    assert all(p == 0.0 for p in res["break_day_probabilities"].values())
    assert all(item["miss_probability"] == 0.0 for item in res["per_task_miss_probability"])
    assert res["sample_timeline"]["is_failing_run"] is False
    assert len(res["sample_timeline"]["scheduled"]) == 2


def test_impossible_week_returns_zero_with_expected_break_day():
    """An impossible deadline yields probability 0.0 and identifies the exact break day."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)  # Monday
    windows = _weekday_windows(now, num_days=5)  # 9h/day = 540 min/day
    tasks = [
        # Fits easily on Monday
        {"id": 1, "title": "Warmup", "domain": "general", "priority": "high", "duration_minutes": 60, "due_date": "2026-12-07"},
        # Needs 2200 minutes before Wednesday EOD (only 3 days * 540 min = 1620 min total) -> impossible on 2026-12-09
        {"id": 2, "title": "Impossible Epic", "domain": "code", "priority": "urgent", "duration_minutes": 2200, "due_date": "2026-12-09"},
    ]

    res = run_rehearsal_simulation(tasks, windows, now=now, tz_name="UTC", runs=100, seed=9)

    assert res["all_deadlines_met_probability"] == 0.0
    assert res["most_likely_break_day"] == "2026-12-09"
    assert res["break_day_probabilities"]["2026-12-09"] == 1.0
    assert res["wilson_90"]["low"] == 0.0
    assert 0.0 < res["wilson_90"]["high"] < 0.05

    miss_by_id = {item["task_id"]: item["miss_probability"] for item in res["per_task_miss_probability"]}
    assert miss_by_id[1] == 0.0
    assert miss_by_id[2] == 1.0
    assert res["sample_timeline"]["is_failing_run"] is True
    assert res["sample_timeline"]["first_break_day"] == "2026-12-09"


def test_due_at_wins_over_due_date_and_local_end_of_day():
    """due_at overrides due_date, and due_date alone allows until 23:59:59 in tz_name."""
    # 2026-12-07 06:00 UTC == 11:30 Asia/Kolkata
    now = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
    # Free window: 2026-12-07 16:00-23:00 Asia/Kolkata (10:30-17:30 UTC)
    window = TimeWindow(
        start=datetime(2026, 12, 7, 10, 30, tzinfo=timezone.utc),
        end=datetime(2026, 12, 7, 17, 30, tzinfo=timezone.utc),
    )

    # With only due_date="2026-12-07", end of local day is 23:59:59 IST -> fits easily
    res_eod = run_rehearsal_simulation(
        [{"id": 1, "title": "Evening Study", "domain": "coursework", "duration_minutes": 60, "due_date": "2026-12-07"}],
        [window],
        now=now,
        tz_name="Asia/Kolkata",
        runs=40,
        seed=5,
    )
    assert res_eod["all_deadlines_met_probability"] == 1.0

    # With due_at before the window starts (15:00 IST) AND a later due_date, due_at must win -> impossible
    res_due_at = run_rehearsal_simulation(
        [{
            "id": 1,
            "title": "Afternoon Cutoff",
            "domain": "coursework",
            "duration_minutes": 60,
            "due_date": "2026-12-10",
            "due_at": "2026-12-07T15:00:00+05:30",
        }],
        [window],
        now=now,
        tz_name="Asia/Kolkata",
        runs=40,
        seed=5,
    )
    assert res_due_at["all_deadlines_met_probability"] == 0.0
    assert res_due_at["most_likely_break_day"] == "2026-12-07"


def test_empty_input_and_priors_metadata():
    """Empty task list succeeds cleanly with 7 horizon days and explicit prior labelling."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    res = run_rehearsal_simulation([], [], now=now, tz_name="UTC", runs=50, seed=1)

    assert res["all_deadlines_met_probability"] == 1.0
    assert res["most_likely_break_day"] is None
    assert res["per_task_miss_probability"] == []
    assert len(res["horizon_days"]) == 7
    assert res["sample_timeline"]["scheduled"] == []
    assert res["calibration_source"] == PRIOR_CALIBRATION_SOURCE == "prior"
    assert res["is_prior_based"] is True
    assert all(p.source == "prior" for p in DEFAULT_DOMAIN_OVERRUN_PRIORS.values())

    low, high = wilson_interval_90(0, 0)
    assert (low, high) == (0.0, 0.0)


def test_long_task_is_chunked_and_placed_in_empty_week():
    """A 600-minute task in a 09:00-18:00 week splits into <=120m chunks and succeeds."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=5)  # 540 min/day
    tasks = [
        {"id": 42, "title": "Capstone Build", "domain": "code", "priority": "high", "duration_minutes": 600, "due_date": "2026-12-11"},
    ]

    res = run_rehearsal_simulation(tasks, windows, now=now, tz_name="UTC", runs=40, seed=7)
    assert res["all_deadlines_met_probability"] == 1.0
    assert res["per_task_miss_probability"][0]["miss_probability"] == 0.0

    blocks = res["sample_timeline"]["scheduled"]
    assert len(blocks) >= 5
    assert all(b["task_id"] == 42 for b in blocks)
    assert all(15 <= b["duration_minutes"] <= 120 for b in blocks)
    parts_total = blocks[0]["parts"]
    assert parts_total == len(blocks)
    assert [b["part"] for b in blocks] == list(range(1, parts_total + 1))


def test_chunk_cap_respects_longest_free_window_and_avoids_tiny_remainders():
    """Chunks never exceed the longest free window and never leave a remainder under 15 min."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = [
        TimeWindow(start=now.replace(hour=9) + timedelta(days=i), end=now.replace(hour=10, minute=30) + timedelta(days=i))
        for i in range(4)  # four 90-min windows
    ]
    # 200m with fixed 1.0 multiplier and 90m longest window -> [90, 90, 20] (all <= 90 and >= 15)
    res = run_rehearsal_simulation(
        [{"id": 5, "title": "Short Windows Task", "domain": "general", "duration_minutes": 200, "due_date": "2026-12-10"}],
        windows,
        now=now,
        tz_name="UTC",
        runs=10,
        seed=3,
        overrun_distributions={"general": 1.0},
    )
    assert res["all_deadlines_met_probability"] == 1.0
    blocks = res["sample_timeline"]["scheduled"]
    assert [b["duration_minutes"] for b in blocks] == [90, 90, 20]
    assert [b["part"] for b in blocks] == [1, 2, 3]
    assert all(b["parts"] == 3 and b["task_id"] == 5 for b in blocks)

    # 130m with 120m max chunk -> [115, 15], never [120, 10]
    wide_windows = _weekday_windows(now, num_days=2)
    res_rem = run_rehearsal_simulation(
        [{"id": 6, "title": "Remainder Check", "domain": "general", "duration_minutes": 130, "due_date": "2026-12-08"}],
        wide_windows,
        now=now,
        tz_name="UTC",
        runs=5,
        seed=1,
        overrun_distributions={"general": 1.0},
    )
    blocks_rem = res_rem["sample_timeline"]["scheduled"]
    assert [b["duration_minutes"] for b in blocks_rem] == [115, 15]


def test_chunks_chain_in_order_and_dependents_wait_for_last_chunk():
    """Split chunks run sequentially and downstream dependents wait for the final chunk."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    windows = _weekday_windows(now, num_days=2)
    tasks = [
        {"id": 1, "title": "Split Parent", "domain": "general", "priority": "medium", "duration_minutes": 240, "due_date": "2026-12-08"},
        {"id": 2, "title": "Child Task", "domain": "general", "priority": "urgent", "duration_minutes": 60, "due_date": "2026-12-08"},
    ]

    res = run_rehearsal_simulation(
        tasks,
        windows,
        dependencies={2: [1]},
        now=now,
        tz_name="UTC",
        runs=10,
        seed=1,
        overrun_distributions={"general": 1.0},
    )
    assert res["all_deadlines_met_probability"] == 1.0
    blocks = res["sample_timeline"]["scheduled"]
    parent_blocks = sorted([b for b in blocks if b["task_id"] == 1], key=lambda b: b["part"])
    child_blocks = [b for b in blocks if b["task_id"] == 2]
    assert len(parent_blocks) == 2
    assert len(child_blocks) == 1
    # Chunks of one task may sit back to back (no inter-task buffer); the dependent still waits.
    assert parent_blocks[0]["scheduled_end"] <= parent_blocks[1]["scheduled_start"]
    assert parent_blocks[1]["scheduled_end"] < child_blocks[0]["scheduled_start"]


def test_partial_chunk_placement_counts_as_miss_and_reports_unassigned():
    """If any chunk of a split task cannot be placed, the task misses and reports real task_id."""
    now = datetime(2026, 12, 7, 8, 0, tzinfo=timezone.utc)
    # Only one 255-min window (fits two 120m chunks with 15m buffer = 255m, leaving 3rd chunk unplaced)
    windows = [TimeWindow(start=now.replace(hour=9, minute=0), end=now.replace(hour=13, minute=15))]
    tasks = [
        {"id": 9, "title": "Partial Overflow", "domain": "general", "duration_minutes": 360, "due_date": "2026-12-07"},
    ]
    res = run_rehearsal_simulation(
        tasks,
        windows,
        now=now,
        tz_name="UTC",
        runs=5,
        seed=1,
        overrun_distributions={"general": 1.0},
    )
    assert res["all_deadlines_met_probability"] == 0.0
    assert res["per_task_miss_probability"][0]["miss_probability"] == 1.0
    assert len(res["sample_timeline"]["scheduled"]) == 2
    unassigned = res["sample_timeline"]["unassigned"]
    assert len(unassigned) == 1
    assert unassigned[0]["task_id"] == 9
    assert unassigned[0]["unplaced_parts"] == [3]
    assert unassigned[0]["parts"] == 3
