"""
Regression tests for the Week Rehearsal review fixes (pure functions, no DB).

C1/C3 horizon-only misses, C2 aligned horizon, C4 fixed tasks, C6 chunk buffers, C7 scoring,
C8 calibration, S1 duration/seed bounds, and the allocate_task_slots speed refactor.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from backend.models import CreateTaskRequest, UpdateTaskRequest
from backend.routers.rehearsal import RehearsalRunBody, _prepare_task_for_rehearsal
from backend.services.rehearsal_calibration import calibrate_overrun_priors
from backend.services.rehearsal_scoring import score_rehearsal_forecast
from backend.services.rehearsal_search import RehearsalConstraints, search_rehearsal_options
from backend.services.rehearsal_sim import (
    MAX_REHEARSAL_TASK_MINUTES,
    clamp_task_minutes,
    rehearsal_horizon,
    run_rehearsal_simulation,
)
from backend.services.scheduler import TimeWindow, allocate_task_slots, get_available_windows

UTC = timezone.utc
MONDAY_8AM = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)


def _U(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def _daily_windows(now: datetime, days: int, start_h: int = 9, end_h: int = 12) -> list[TimeWindow]:
    out = []
    for i in range(days):
        d = (now + timedelta(days=i)).date()
        out.append(TimeWindow(start=datetime.combine(d, time(start_h), tzinfo=UTC), end=datetime.combine(d, time(end_h), tzinfo=UTC)))
    return out


# --------------------------------------------------------------------------- C1 / C3


def test_tasks_not_due_this_week_never_miss_and_are_reported_separately():
    """No-deadline and later-deadline tasks that do not fit never cause a miss or a break day."""
    windows = _daily_windows(MONDAY_8AM, 7)  # 7 x 180 min
    tasks = [
        {"id": 1, "title": "This week", "duration_minutes": 120, "due_date": "2026-12-09"},
        {"id": 2, "title": "Backlog", "duration_minutes": 3000},  # no deadline, cannot fit
        {"id": 3, "title": "Semester essay", "duration_minutes": 3000, "due_date": "2027-01-20"},
    ]
    res = run_rehearsal_simulation(tasks, windows, now=MONDAY_8AM, tz_name="UTC", runs=20, seed=5,
                                   overrun_distributions={"general": 1.0})
    assert res["all_deadlines_met_probability"] == 1.0
    assert res["most_likely_break_day"] is None
    by_id = {t["task_id"]: t for t in res["per_task_miss_probability"]}
    assert by_id[1]["not_due_this_week"] is False
    assert by_id[2]["not_due_this_week"] is True and by_id[2]["miss_probability"] == 0.0
    assert by_id[3]["not_due_this_week"] is True and by_id[3]["unplaced_probability"] == 1.0
    assert {t["task_id"] for t in res["not_due_this_week"]} == {2, 3}
    # Horizon tasks still go first: the this-week task gets the earliest slot.
    first = min(res["sample_timeline"]["scheduled"], key=lambda s: s["scheduled_start"])
    assert first["task_id"] == 1


def test_overdue_task_still_counts_as_a_miss():
    res = run_rehearsal_simulation(
        [{"id": 1, "title": "Late", "duration_minutes": 30, "due_date": "2026-12-01"}],
        _daily_windows(MONDAY_8AM, 7), now=MONDAY_8AM, tz_name="UTC", runs=5, seed=1,
    )
    assert res["all_deadlines_met_probability"] == 0.0
    assert res["most_likely_break_day"] == "2026-12-07"


def test_postpone_odds_match_a_rerun_after_apply():
    """The odds search predicts for a postpone equal a fresh simulation of the applied task list."""
    windows = _daily_windows(MONDAY_8AM, 7)
    tasks = [
        {"id": 11, "title": "Report A", "priority": "low", "duration_minutes": 100, "due_date": "2026-12-07",
         "due_at": "2026-12-07T12:00:00+00:00"},
        {"id": 12, "title": "Report B", "priority": "low", "duration_minutes": 100, "due_date": "2026-12-07"},
        {"id": 13, "title": "Quiz prep", "priority": "medium", "duration_minutes": 150, "due_date": "2026-12-08"},
        {"id": 14, "title": "Reading", "priority": "low", "duration_minutes": 900},  # fills the week
    ]
    common = dict(now=MONDAY_8AM, tz_name="UTC", runs=60, seed=9)
    constraints = RehearsalConstraints(latest_end_time="12:00", allow_weekends=False, allow_postpone=True)
    search = search_rehearsal_options(tasks, windows, work_start_time="09:00:00", work_end_time="12:00:00",
                                      constraints=constraints, **common)
    postpone_opts = [o for o in search["options"] if any(e["type"] == "postpone_task" for e in o["edits"])]
    assert postpone_opts, search["search_stats"]
    opt = postpone_opts[0]

    applied = [dict(t) for t in tasks]
    for edit in opt["edits"]:
        assert edit["type"] == "postpone_task"
        new_due = date.fromisoformat(edit["new_due_date"])
        for t in applied:
            if t["id"] == edit["task_id"]:
                # What apply_rehearsal_edits writes: new due_date, same local due_at time on the new date.
                t["due_date"] = new_due
                if t.get("due_at"):
                    old_local = datetime.fromisoformat(t["due_at"])
                    t["due_at"] = datetime.combine(new_due, old_local.timetz())
    rerun = run_rehearsal_simulation(applied, windows, **common)
    assert rerun["all_deadlines_met_probability"] == opt["all_deadlines_met_probability"]
    assert rerun["wilson_90"]["low"] == opt["wilson_90"]["low"]


# --------------------------------------------------------------------------- C2


def test_free_windows_and_search_cover_the_same_local_dates():
    """Running at 17:00 must not add a partial 8th day, and evening fixes are still offered."""
    now = datetime(2026, 12, 7, 17, 0, tzinfo=UTC)  # Monday evening
    dates, end_dt = rehearsal_horizon(now, UTC, 7)
    assert dates[0] == date(2026, 12, 7) and dates[-1] == date(2026, 12, 13)
    assert end_dt == datetime(2026, 12, 14, 0, 0, tzinfo=UTC)
    windows = get_available_windows([], now, end_dt, work_start_time="09:00", work_end_time="18:00",
                                    work_days=[1, 2, 3, 4, 5], buffer_minutes=15, tz_name="UTC")
    assert max(w.end.date() for w in windows) <= dates[-1]

    tasks = [{"id": i, "title": f"T{i}", "priority": "high", "duration_minutes": 560, "due_date": "2026-12-10"} for i in (1, 2, 3)]
    res = search_rehearsal_options(tasks, windows, busy_blocks=[], work_start_time="09:00:00", work_end_time="18:00:00",
                                   work_days=[1, 2, 3, 4, 5], constraints={"allow_weekends": False, "allow_postpone": False},
                                   now=now, tz_name="UTC", runs=20, seed=3, overrun_distributions={"general": 1.0})
    assert res["baseline"]["horizon_days"][-1] == "2026-12-13"
    assert any(e["type"] == "add_evening_block" for o in res["options"] for e in o["edits"])


# --------------------------------------------------------------------------- C4


def test_movable_task_waits_for_its_fixed_prerequisite_slot():
    windows = _daily_windows(MONDAY_8AM, 5, 9, 17)
    fixed = {500: {"scheduled_start": "2026-12-10T10:00:00+00:00", "scheduled_end": "2026-12-10T11:00:00+00:00"}}
    ok = run_rehearsal_simulation(
        [{"id": 1, "title": "Write up lab", "duration_minutes": 60, "due_date": "2026-12-11"}],
        windows, dependencies={1: [500]}, fixed_slots=fixed, now=MONDAY_8AM, tz_name="UTC", runs=5, seed=1,
        overrun_distributions={"general": 1.0},
    )
    slot = ok["sample_timeline"]["scheduled"][0]
    assert slot["scheduled_start"] >= "2026-12-10T11:15:00+00:00"
    assert ok["all_deadlines_met_probability"] == 1.0

    too_early = run_rehearsal_simulation(
        [{"id": 1, "title": "Write up lab", "duration_minutes": 60, "due_date": "2026-12-09"}],
        windows, dependencies={1: [500]}, fixed_slots=fixed, now=MONDAY_8AM, tz_name="UTC", runs=5, seed=1,
        overrun_distributions={"general": 1.0},
    )
    assert too_early["all_deadlines_met_probability"] == 0.0


def test_search_never_postpones_a_prerequisite_of_a_fixed_task():
    windows = _daily_windows(MONDAY_8AM, 7)
    tasks = [
        {"id": 21, "title": "Lab prep", "priority": "low", "duration_minutes": 150, "due_date": "2026-12-07"},
        {"id": 22, "title": "Essay draft", "priority": "low", "duration_minutes": 150, "due_date": "2026-12-07"},
    ]
    fixed = {900: {"scheduled_start": "2026-12-09T14:00:00+00:00", "scheduled_end": "2026-12-09T16:00:00+00:00"}}
    constraints = RehearsalConstraints(latest_end_time="12:00", allow_weekends=False, allow_postpone=True)
    res = search_rehearsal_options(tasks, windows, work_start_time="09:00:00", work_end_time="12:00:00",
                                   constraints=constraints, dependencies={900: [21]}, fixed_slots=fixed,
                                   now=MONDAY_8AM, tz_name="UTC", runs=20, seed=2, overrun_distributions={"general": 1.0})
    postponed = {e["task_id"] for o in res["options"] for e in o["edits"] if e["type"] == "postpone_task"}
    assert postponed == {22}


# --------------------------------------------------------------------------- C6


def test_180_minute_task_fits_a_180_minute_window():
    windows = [TimeWindow(start=_U("2026-12-07T09:00"), end=_U("2026-12-07T12:00"))]
    res = run_rehearsal_simulation(
        [{"id": 1, "title": "Long build", "duration_minutes": 180, "due_date": "2026-12-07"}],
        windows, now=MONDAY_8AM, tz_name="UTC", runs=3, seed=1, overrun_distributions={"general": 1.0},
    )
    assert res["all_deadlines_met_probability"] == 1.0
    parts = sorted(res["sample_timeline"]["scheduled"], key=lambda s: s["part"])
    assert [p["duration_minutes"] for p in parts] == [120, 60]
    assert parts[0]["scheduled_end"] == parts[1]["scheduled_start"]


def test_chunk_link_does_not_remove_buffer_between_different_tasks():
    windows = [TimeWindow(start=_U("2026-12-07T09:00"), end=_U("2026-12-07T12:00"))]
    tasks = [{"id": 1, "title": "A", "duration_minutes": 120}, {"id": 2, "title": "B", "duration_minutes": 60}]
    res = allocate_task_slots(tasks, windows, buffer_minutes=15, dependencies={2: [1]}, tz_name="UTC",
                              chunk_predecessor={})
    assert [u["task_id"] for u in res["unassigned"]] == [2]


# --------------------------------------------------------------------------- C7


def test_forecast_scores_once_horizon_tasks_resolve_and_excludes_later_tasks():
    forecast = {
        "timezone": "UTC",
        "horizon_dates": [(date(2026, 12, 7) + timedelta(days=i)).isoformat() for i in range(7)],
        "per_task_predictions": [
            {"task_id": 1, "due": "2026-12-09", "miss_probability": 0.2},
            {"task_id": 2, "due": "2027-02-01", "miss_probability": 0.0},
        ],
    }
    tasks = {
        1: {"id": 1, "status": "done", "due_date": "2026-12-09", "updated_at": "2026-12-08T10:00:00+00:00"},
        2: {"id": 2, "status": "open", "due_date": "2027-02-01"},
    }
    outcome = score_rehearsal_forecast(forecast, tasks_by_id=tasks, events_by_task_id={}, now=_U("2026-12-14T01:00"))
    assert outcome is not None
    statuses = {e["task_id"]: (e["status"], e.get("reason")) for e in outcome["tasks"]}
    assert statuses == {1: ("met", None), 2: ("excluded", "beyond_horizon")}
    assert outcome["scored_tasks"] == 1

    # Before the in-horizon deadline passes the forecast stays pending.
    assert score_rehearsal_forecast(forecast, tasks_by_id=tasks, events_by_task_id={}, now=_U("2026-12-08T12:00")) is None


# --------------------------------------------------------------------------- C8


def _done_event(task_id: int, created_at: str, **extra) -> dict:
    return {"task_id": task_id, "domain": "code", "old_status": "open", "new_status": "done", "created_at": created_at, **extra}


def test_late_completion_counts_as_a_slip():
    events = [_done_event(i, "2026-11-20T12:00:00+00:00", due_date=date(2026, 11, 18)) for i in range(15)]
    res = calibrate_overrun_priors(events, tz_name="UTC")
    assert res.source == "history"
    assert res.per_domain["code"]["slips"] == 15
    assert res.per_domain["code"]["on_time"] == 0
    assert res.tasks_with_outcome == 15

    on_time = [_done_event(i, "2026-11-17T12:00:00+00:00", due_date=date(2026, 11, 18)) for i in range(15)]
    assert calibrate_overrun_priors(on_time, tz_name="UTC").per_domain["code"]["on_time"] == 15


def test_calibration_threshold_counts_distinct_tasks_not_events():
    reschedules = [
        {"task_id": 7, "domain": "code", "old_scheduled_start": f"2026-11-{d:02d}T09:00:00+00:00",
         "new_scheduled_start": f"2026-11-{d + 1:02d}T09:00:00+00:00", "created_at": f"2026-11-{d:02d}T08:00:00+00:00"}
        for d in range(1, 21)
    ]
    res = calibrate_overrun_priors(reschedules)
    assert res.events == 20
    assert res.tasks_with_outcome == 1
    assert res.source == "prior"


# --------------------------------------------------------------------------- S1


def test_duration_and_seed_bounds():
    assert clamp_task_minutes(float("inf")) == MAX_REHEARSAL_TASK_MINUTES
    assert clamp_task_minutes(2_000_000_000) == MAX_REHEARSAL_TASK_MINUTES
    assert clamp_task_minutes(float("nan")) is None
    assert clamp_task_minutes(-5) is None
    assert clamp_task_minutes("90") == 90

    huge_title = {"id": 1, "title": "9" * 400 + " min", "duration_minutes": 0}
    assert _prepare_task_for_rehearsal(huge_title)["duration_minutes"] == MAX_REHEARSAL_TASK_MINUTES
    assert _prepare_task_for_rehearsal({"id": 2, "title": "x", "duration_minutes": 10**12})["duration_minutes"] == MAX_REHEARSAL_TASK_MINUTES

    res = run_rehearsal_simulation(
        [{"id": 1, "title": "Huge", "duration_minutes": 2_000_000_000, "due_date": "2026-12-09"}],
        _daily_windows(MONDAY_8AM, 7), now=MONDAY_8AM, tz_name="UTC", runs=3, seed=1,
    )
    assert res["per_task_miss_probability"][0]["duration_minutes"] == MAX_REHEARSAL_TASK_MINUTES
    assert res["all_deadlines_met_probability"] == 0.0

    with pytest.raises(ValidationError):
        RehearsalRunBody(seed=2**63)
    assert RehearsalRunBody(seed=2**63 - 1).seed == 2**63 - 1
    assert RehearsalRunBody(seed="abc").seed == "abc"

    with pytest.raises(ValidationError):
        CreateTaskRequest(title="x", duration_minutes=10081)
    with pytest.raises(ValidationError):
        UpdateTaskRequest(duration_minutes=10081)
    assert CreateTaskRequest(title="x", duration_minutes=10080).duration_minutes == 10080


# --------------------------------------------------------------------------- Speed refactor


_MIXED_WINDOWS = [
    TimeWindow(start=_U("2026-03-02T09:00"), end=_U("2026-03-02T12:00")),
    TimeWindow(start=_U("2026-03-02T13:00"), end=_U("2026-03-02T17:00")),
    TimeWindow(start=_U("2026-03-03T09:00"), end=_U("2026-03-03T11:00")),
    TimeWindow(start=_U("2026-03-03T14:00"), end=_U("2026-03-03T18:00")),
    TimeWindow(start=_U("2026-03-04T09:00"), end=_U("2026-03-04T18:00")),
]
_MIXED_TASKS = [
    {"id": 1, "title": "A", "priority": "medium", "duration_minutes": 60, "due_date": "2026-03-03"},
    {"id": 2, "title": "B", "priority": "high", "duration_minutes": 60, "due_date": "2026-03-03"},
    {"id": 3, "title": "C", "priority": "high", "duration_minutes": 60, "due_date": "2026-03-03"},
    {"id": 4, "title": "D", "priority": "low", "duration_minutes": 90},
    {"id": 5, "title": "E", "priority": "urgent", "duration_minutes": 45, "due_at": "2026-03-02T11:00:00+00:00"},
    {"id": 6, "title": "F", "priority": "medium", "duration_minutes": 120, "due_date": "2026-03-02"},
    {"id": 7, "title": "G", "priority": "medium", "duration_minutes": 30, "depends_on": [4]},
    {"id": 8, "title": "H", "priority": "high", "duration_minutes": 200, "due_date": "2026-03-02"},
    {"id": 9, "title": "I", "priority": "medium", "duration_minutes": 30, "status": "done"},
    {"id": 10, "title": "J", "priority": "medium", "duration_minutes": 30, "depends_on": [9], "due_date": "2026-03-04"},
    {"id": 11, "title": "K", "priority": "low", "duration_minutes": 60},
    {"id": 12, "title": "L", "priority": "medium", "duration_minutes": 60, "due_date": "2026-03-03"},
    {"id": 13, "title": "M", "priority": "medium", "duration_minutes": 30, "depends_on": [14]},
    {"id": 14, "title": "N", "priority": "medium", "duration_minutes": 30, "depends_on": [13]},
    {"id": 15, "title": "O", "priority": "high", "duration_minutes": 60, "due_at": "2026-03-02T09:30:00+00:00"},
    {"id": 16, "title": "P", "priority": "medium", "duration_minutes": 60, "due_date": "2026-03-03"},
]
# Exact output of the pre-refactor allocator (re-sorting the ready set every iteration).
_EXPECTED_PACKED = [
    (5, "03-02T09:00", "09:45"), (8, "03-02T13:00", "16:20"), (6, "03-02T10:00", "12:00"), (2, "03-03T09:00", "10:00"),
    (3, "03-03T14:00", "15:00"), (1, "03-03T15:15", "16:15"), (12, "03-03T16:30", "17:30"), (10, "03-03T10:15", "10:45"),
    (9, "03-04T09:00", "09:30"), (11, "03-04T09:45", "10:45"), (4, "03-04T11:00", "12:30"), (7, "03-04T12:45", "13:15"),
]
_EXPECTED_SPREAD = _EXPECTED_PACKED[:7] + [
    (10, "03-04T09:00", "09:30"), (9, "03-04T09:45", "10:15"), (11, "03-04T10:30", "11:30"),
    (4, "03-04T11:45", "13:15"), (7, "03-04T13:30", "14:00"),
]


@pytest.mark.parametrize("spread, expected", [(False, _EXPECTED_PACKED), (True, _EXPECTED_SPREAD)])
def test_allocator_refactor_keeps_exact_slots_and_unassigned_order(spread, expected):
    res = allocate_task_slots([dict(t) for t in _MIXED_TASKS], _MIXED_WINDOWS, buffer_minutes=15,
                              dependencies={12: [1], 3: [6]}, tz_name="UTC", now=_U("2026-03-02T08:00"), spread_days=spread)
    got = [(s["task_id"], s["scheduled_start"][5:16], s["scheduled_end"][11:16]) for s in res["scheduled"]]
    assert got == expected
    assert [u["task_id"] for u in res["unassigned"]] == [15, 16, 13, 14]
    assert [c["task_id"] for c in res["conflicts"]] == [15, 16]
    assert res["summary"] == "Scheduled 12 tasks successfully (4 not placed: 2 before deadline, 2 unassigned)."


# --------------------------------------------------------------------------- Review fixes


def test_chunk_reclaims_trailing_remainder_shorter_than_buffer_plus_min_block():
    """A chunked task fits inside a tight window even when the post-buffer tail is < 15 minutes."""
    # 140m task -> [120, 20] inside a 140m window (09:00-11:20); after_start=11:15 leaves only 5m.
    tight = [TimeWindow(start=_U("2026-12-07T09:00"), end=_U("2026-12-07T11:20"))]
    sim = run_rehearsal_simulation(
        [{"id": 1, "title": "Deep work", "duration_minutes": 140, "due_date": "2026-12-07"}],
        tight, now=MONDAY_8AM, tz_name="UTC", runs=3, seed=1, buffer_minutes=15,
        overrun_distributions={"general": 1.0},
    )
    assert sim["all_deadlines_met_probability"] == 1.0
    parts = sorted(sim["sample_timeline"]["scheduled"], key=lambda s: s["part"])
    assert [p["duration_minutes"] for p in parts] == [120, 20]
    assert parts[0]["scheduled_end"] == parts[1]["scheduled_start"] == "2026-12-07T11:00:00+00:00"
    assert parts[1]["scheduled_end"] == "2026-12-07T11:20:00+00:00"

    # Also holds when after_start > b_end (e.g. buffer_minutes=30 -> 11:30 > 11:20), and unrelated tasks cannot steal it.
    res_big_buf = allocate_task_slots(
        [{"id": 1, "title": "P1", "duration_minutes": 120}, {"id": 2, "title": "P2", "duration_minutes": 20}],
        tight, buffer_minutes=30, dependencies={2: [1]}, chunk_predecessor={2: 1}, tz_name="UTC",
    )
    assert res_big_buf["unassigned"] == []
    assert [s["scheduled_start"][11:16] for s in res_big_buf["scheduled"]] == ["09:00", "11:00"]

    res_no_steal = allocate_task_slots(
        [
            {"id": 1, "title": "P1", "duration_minutes": 120, "due_date": "2026-12-07"},
            {"id": 2, "title": "P2", "duration_minutes": 30, "due_date": "2026-12-08"},
            {"id": 3, "title": "Tiny", "duration_minutes": 5, "due_date": "2026-12-08"},
        ],
        tight, buffer_minutes=15, dependencies={2: [1]}, chunk_predecessor={2: 1}, tz_name="UTC",
    )
    assert [s["task_id"] for s in res_no_steal["scheduled"]] == [1]
    assert {u["task_id"] for u in res_no_steal["unassigned"]} == {2, 3}


def test_chunk_never_bridges_separate_windows_or_erases_preceding_buffer():
    """Separate windows with a buffer-sized gap stay separated, and delayed chunks keep predecessor buffers."""
    # Separate input windows separated by a 15m unavailable break (11:00-11:15).
    gapped = [
        TimeWindow(start=_U("2026-12-07T09:00"), end=_U("2026-12-07T11:00")),
        TimeWindow(start=_U("2026-12-07T11:15"), end=_U("2026-12-07T13:00")),
    ]
    res_gap = allocate_task_slots(
        [{"id": 1, "title": "Part 1", "duration_minutes": 120}, {"id": 2, "title": "Part 2", "duration_minutes": 60}],
        gapped, buffer_minutes=15, dependencies={2: [1]}, chunk_predecessor={2: 1}, tz_name="UTC",
    )
    by_id_gap = {s["task_id"]: s for s in res_gap["scheduled"]}
    assert by_id_gap[1]["scheduled_end"] == "2026-12-07T11:00:00+00:00"
    assert by_id_gap[2]["scheduled_start"] == "2026-12-07T11:15:00+00:00"

    # Single window where Part 2 is delayed past link_end by fixed prerequisite 99: [11:00, 11:15] stays protected.
    one_win = [TimeWindow(start=_U("2026-12-07T09:00"), end=_U("2026-12-07T14:00"))]
    existing = {99: {"scheduled_start": "2026-12-07T10:00:00+00:00", "scheduled_end": "2026-12-07T11:30:00+00:00"}}
    res_buf = allocate_task_slots(
        [
            {"id": 1, "title": "Part 1", "priority": "high", "duration_minutes": 120, "due_date": "2026-12-07"},
            {"id": 2, "title": "Part 2", "priority": "high", "duration_minutes": 60, "due_date": "2026-12-07"},
            {"id": 3, "title": "Other", "priority": "low", "duration_minutes": 30},
        ],
        one_win, buffer_minutes=15, dependencies={2: [1, 99]}, existing_scheduled_map=existing,
        chunk_predecessor={2: 1}, tz_name="UTC",
    )
    by_id_buf = {s["task_id"]: s for s in res_buf["scheduled"]}
    assert by_id_buf[1]["scheduled_end"] == "2026-12-07T11:00:00+00:00"
    assert by_id_buf[2]["scheduled_start"] == "2026-12-07T11:45:00+00:00"
    assert by_id_buf[3]["scheduled_start"] == "2026-12-07T11:15:00+00:00"
    assert by_id_buf[3]["scheduled_end"] == "2026-12-07T11:45:00+00:00"


@pytest.mark.asyncio
async def test_global_model_cap_reached_fails_closed_when_pool_is_none(monkeypatch):
    """global_model_cap_reached fails closed (True) when get_pool() returns None or raises."""
    from contextlib import asynccontextmanager
    from backend.config import get_settings
    from backend.memory import db as db_mod
    from backend.services.rehearsal_director_llm import global_model_cap_reached

    monkeypatch.setattr(get_settings(), "GLOBAL_DAILY_MODEL_CALL_CAP", 10)

    async def _none_pool():
        return None

    monkeypatch.setattr(db_mod, "get_pool", _none_pool)
    assert await global_model_cap_reached() is True

    async def _boom_pool():
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(db_mod, "get_pool", _boom_pool)
    assert await global_model_cap_reached() is True

    class _FakeConn:
        def __init__(self, count: int) -> None:
            self._count = count

        async def fetchval(self, *_args, **_kwargs) -> int:
            return self._count

    class _FakePool:
        def __init__(self, count: int) -> None:
            self._count = count

        @asynccontextmanager
        async def acquire(self):
            yield _FakeConn(self._count)

    async def _under_cap():
        return _FakePool(4)

    monkeypatch.setattr(db_mod, "get_pool", _under_cap)
    assert await global_model_cap_reached() is False

    async def _at_cap():
        return _FakePool(10)

    monkeypatch.setattr(db_mod, "get_pool", _at_cap)
    assert await global_model_cap_reached() is True


def test_sample_week_odds_stay_near_forty_percent():
    """SAMPLE_LOAD_FACTOR keeps the demo week at about 40% with seamless chunks and the aligned horizon."""
    from backend.services import rehearsal_sample as rs
    from backend.services.scheduler import ceil_to_quarter_hour
    from backend.services.user_timezone import resolve_zone

    prefs = {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "work_days": [1, 2, 3, 4, 5], "buffer_minutes": 15}
    tz = "Asia/Kolkata"
    start = ceil_to_quarter_hour(datetime(2026, 12, 9, 3, 30, tzinfo=UTC))
    specs = rs._build_sample_specs(rs._choose_sample_schedule_dates(now_utc=start, tz_name=tz, prefs=prefs))
    ids = {s["key"]: i + 1 for i, s in enumerate(specs)}
    tasks = [{**s, "id": ids[s["key"]]} for s in specs]
    deps = {ids[s["key"]]: [ids[k] for k in s["depends_on"]] for s in specs if s["depends_on"]}
    windows = get_available_windows([], start, rehearsal_horizon(start, resolve_zone(tz), 7)[1], tz_name=tz, buffer_minutes=15)
    res = run_rehearsal_simulation(tasks, windows, dependencies=deps, now=start, tz_name=tz, runs=200, seed=42)
    assert 0.3 <= res["all_deadlines_met_probability"] <= 0.5
