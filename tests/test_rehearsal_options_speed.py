"""
The fix search's fast outcome path returns exactly what the original per-run simulation returns,
and stays fast enough for a demo on a slow server.

``use_fast_path=False`` runs the original code (chunk + allocate_task_slots + remap + score per run),
so comparing both paths on the same inputs proves the options did not change.
"""

from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone

import pytest

from backend.services.rehearsal_search import RehearsalConstraints, search_rehearsal_options
from backend.services.rehearsal_sim import rehearsal_horizon
from backend.services.scheduler import get_available_windows
from backend.services.user_timezone import resolve_zone
from scripts.bench_rehearsal_options import CASES


def _strip_timing(res: dict) -> dict:
    out = dict(res)
    out["search_stats"] = {k: v for k, v in res["search_stats"].items() if k != "elapsed_ms"}
    return out


def _both(kwargs: dict) -> tuple[dict, dict]:
    fast = search_rehearsal_options(**kwargs, use_fast_path=True)
    slow = search_rehearsal_options(**kwargs, use_fast_path=False)
    return _strip_timing(fast), _strip_timing(slow)


@pytest.mark.parametrize("name", sorted(CASES))
def test_benchmark_weeks_give_identical_options(name):
    fast, slow = _both(CASES[name]())
    assert fast == slow


def _random_case(seed: int) -> dict:
    rng = random.Random(seed)
    tz = rng.choice(["UTC", "Asia/Kolkata", "America/New_York"])
    now = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc) + timedelta(hours=rng.randint(0, 72), minutes=rng.choice([0, 7, 30]))
    zone = resolve_zone(tz)
    dates, end = rehearsal_horizon(now, zone, 7)
    busy = []
    for _ in range(rng.randint(0, 6)):
        s = now + timedelta(hours=rng.randint(0, 160))
        busy.append({"start": s, "end": s + timedelta(minutes=rng.choice([30, 60, 90, 180]))})
    buffer = rng.choice([0, 10, 15, 30])
    work_days = rng.choice([[1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6], [2, 4, 6, 7]])
    start_t, end_t = rng.choice([("09:00:00", "18:00:00"), ("10:00:00", "14:00:00"), ("18:00:00", "23:00:00")])
    windows = get_available_windows(busy, now, end, work_start_time=start_t, work_end_time=end_t, work_days=work_days,
                                    buffer_minutes=buffer, tz_name=tz)
    n = rng.randint(2, 12)
    tasks = []
    for i in range(1, n + 1):
        t = {"id": i * 3, "title": f"T{i}", "priority": rng.choice(["low", "medium", "high", "urgent", None]),
             "domain": rng.choice(["code", "coursework", "general", "hackathon"]),
             "duration_minutes": rng.choice([15, 45, 60, 90, 130, 180, 250, 400])}
        k = rng.random()
        if k < 0.55:
            t["due_date"] = (dates[0] + timedelta(days=rng.randint(-1, 9))).isoformat()
        elif k < 0.75:
            t["due_at"] = (now + timedelta(hours=rng.randint(-5, 200))).isoformat()
        if rng.random() < 0.08:
            t["status"] = "done"
        tasks.append(t)
    ids = [t["id"] for t in tasks]
    deps = {}
    for _ in range(rng.randint(0, 4)):
        child, parent = rng.sample(ids, 2) if len(ids) > 1 else (ids[0], ids[0])
        deps.setdefault(child, []).append(parent)
    fixed = {}
    if rng.random() < 0.4:
        fs = now + timedelta(hours=rng.randint(2, 120))
        fixed[999] = {"scheduled_start": fs, "scheduled_end": fs + timedelta(hours=1)}
        deps.setdefault(rng.choice(ids), []).append(999)
        if rng.random() < 0.5:
            deps[999] = [rng.choice(ids)]
    constraints = RehearsalConstraints(latest_end_time=rng.choice(["22:00", "20:00", "18:00", "23:30"]),
                                       protected_task_ids=tuple(rng.sample(ids, min(len(ids), rng.randint(0, 2)))),
                                       allow_weekends=rng.random() < 0.6, allow_postpone=rng.random() < 0.8)
    return dict(tasks=tasks, free_windows=windows, busy_blocks=busy, work_start_time=start_t, work_end_time=end_t, work_days=work_days,
                buffer_minutes=buffer, constraints=constraints, dependencies=deps, now=now, tz_name=tz, runs=rng.choice([20, 30]),
                seed=seed, fixed_slots=fixed)


@pytest.mark.parametrize("seed", range(40))
def test_random_weeks_give_identical_options(seed):
    fast, slow = _both(_random_case(seed))
    assert fast == slow


def test_find_fixes_stays_fast():
    """Generous bound (about 10x the measured local time) so a real regression shows up, not CI noise."""
    timings = {}
    for name in ("sample_week", "week25"):
        kwargs = CASES[name]()
        t0 = time.perf_counter()
        search_rehearsal_options(**kwargs)
        timings[name] = time.perf_counter() - t0
    assert timings["sample_week"] < 1.0, timings
    assert timings["week25"] < 2.5, timings
