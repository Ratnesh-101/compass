#!/usr/bin/env python3
"""
Benchmark the Week Rehearsal fix search (POST /api/rehearsal/options) on fixed weeks.

Pure local benchmark: no database, no network, no LLM. Each case mirrors what the router
passes to ``search_rehearsal_options`` (free windows from saved hours, busy blocks, deps).

Usage:
    python scripts/bench_rehearsal_options.py            # time every case
    python scripts/bench_rehearsal_options.py --profile  # cProfile the slowest case
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.services import rehearsal_sample as rs  # noqa: E402
from backend.services.rehearsal_search import RehearsalConstraints, search_rehearsal_options  # noqa: E402
from backend.services.rehearsal_sim import rehearsal_horizon  # noqa: E402
from backend.services.scheduler import ceil_to_quarter_hour, get_available_windows  # noqa: E402
from backend.services.user_timezone import resolve_zone  # noqa: E402

TZ = "Asia/Kolkata"
NOW = datetime(2026, 12, 9, 3, 30, tzinfo=timezone.utc)  # Wednesday morning in India
PREFS = {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "work_days": [1, 2, 3, 4, 5], "buffer_minutes": 15}


def _windows(start: datetime, busy: List[Dict[str, Any]]) -> list:
    _, end = rehearsal_horizon(start, resolve_zone(TZ), 7)
    return get_available_windows(busy, start, end, work_start_time=PREFS["work_start_time"], work_end_time=PREFS["work_end_time"],
                                 work_days=PREFS["work_days"], buffer_minutes=PREFS["buffer_minutes"], tz_name=TZ)


def sample_week_case(constraints: RehearsalConstraints | None = None) -> Dict[str, Any]:
    """The demo sample week exactly as rehearsal_sample builds it."""
    start = ceil_to_quarter_hour(NOW)
    specs = rs._build_sample_specs(rs._choose_sample_schedule_dates(now_utc=start, tz_name=TZ, prefs=PREFS))
    ids = {s["key"]: i + 1 for i, s in enumerate(specs)}
    tasks = [{**{k: v for k, v in s.items() if k not in ("key", "slug", "depends_on")}, "id": ids[s["key"]]} for s in specs]
    deps = {ids[s["key"]]: [ids[k] for k in s["depends_on"]] for s in specs if s["depends_on"]}
    return _call_kwargs(tasks, deps, [], start, constraints)


def week25_case(constraints: RehearsalConstraints | None = None) -> Dict[str, Any]:
    """The 25-task week from scripts/bench_scheduler.py, on 09:00-18:00 weekdays with a few busy blocks (at risk)."""
    from scripts.bench_scheduler import build_synthetic_week

    tasks, deps, _, _ = build_synthetic_week(TZ)
    start = ceil_to_quarter_hour(NOW)
    base = start.astimezone(resolve_zone(TZ)).date()
    shifted = []
    for t in tasks:
        t2 = dict(t)
        if t2.get("due_date"):
            # Re-anchor due dates (built for 2026-12-14) to this horizon; keep their spread.
            offset = (datetime.fromisoformat(t2["due_date"]).date() - datetime(2026, 12, 14).date()).days
            t2["due_date"] = (base + timedelta(days=offset)).isoformat()
        shifted.append(t2)
    busy = []
    for d in range(7):
        day = start + timedelta(days=d)
        busy.append({"start": day.replace(hour=7, minute=30), "end": day.replace(hour=8, minute=30)})  # 13:00-14:00 IST
    return _call_kwargs(shifted, deps, busy, start, constraints)


def _call_kwargs(tasks, deps, busy, start, constraints) -> Dict[str, Any]:
    return dict(
        tasks=tasks, free_windows=_windows(start, busy), busy_blocks=busy,
        work_start_time=PREFS["work_start_time"], work_end_time=PREFS["work_end_time"], work_days=PREFS["work_days"],
        buffer_minutes=PREFS["buffer_minutes"], constraints=constraints, dependencies=deps, now=start, tz_name=TZ,
        runs=200, seed=42,
    )


NO_WEEKENDS_NO_EVENINGS = RehearsalConstraints(latest_end_time="18:00", allow_weekends=False, allow_postpone=True)
CASES: Dict[str, Callable[[], Dict[str, Any]]] = {
    "sample_week": lambda: sample_week_case(),
    "sample_week_strict_rules": lambda: sample_week_case(NO_WEEKENDS_NO_EVENINGS),
    "week25": lambda: week25_case(),
    "week25_strict_rules": lambda: week25_case(NO_WEEKENDS_NO_EVENINGS),
}


def run_case(name: str) -> Tuple[Dict[str, Any], float]:
    kwargs = CASES[name]()
    t0 = time.perf_counter()
    res = search_rehearsal_options(**kwargs)
    return res, time.perf_counter() - t0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", action="store_true")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    for name in CASES:
        times = []
        for _ in range(args.repeat):
            res, dt = run_case(name)
            times.append(dt)
        stats = res["search_stats"]
        print(f"{name:26s} best {min(times) * 1000:7.1f} ms  evals={stats['evaluations']:3d} sim_runs={stats['total_sim_runs']:5d} "
              f"stop={stats['stopped_reason']} baseline={res['baseline']['all_deadlines_met_probability']} options={len(res['options'])}")
    if args.profile:
        import cProfile
        import pstats
        kwargs = CASES["week25"]()
        prof = cProfile.Profile()
        prof.enable()
        search_rehearsal_options(**kwargs)
        prof.disable()
        pstats.Stats(prof).sort_stats("cumulative").print_stats(25)


if __name__ == "__main__":
    main()
