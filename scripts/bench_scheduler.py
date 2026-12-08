#!/usr/bin/env python3
"""
Benchmark `allocate_task_slots` on a realistic synthetic student week.

Pure local benchmark: no database, no network, no LLM.
Times 100, 200, and 800 runs with seeded duration perturbations to measure
CPU cost for Dress Rehearsal Monte Carlo simulation.

Usage:
    python scripts/bench_scheduler.py
    python scripts/bench_scheduler.py --seed 123 --no-spread-days
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple
from zoneinfo import ZoneInfo

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.services.scheduler import (
    TimeWindow,
    allocate_task_slots,
    get_available_windows,
)

DEFAULT_TZ = "Asia/Kolkata"
DEFAULT_RUN_COUNTS = (100, 200, 800)


def _local_window(day: date, start_hhmm: Tuple[int, int], end_hhmm: Tuple[int, int], zone: ZoneInfo, label: str) -> TimeWindow:
    s = datetime.combine(day, dt_time(*start_hhmm), tzinfo=zone).astimezone(timezone.utc)
    e = datetime.combine(day, dt_time(*end_hhmm), tzinfo=zone).astimezone(timezone.utc)
    return TimeWindow(start=s, end=e, label=label, is_busy=True)


def build_synthetic_week(
    tz_name: str = DEFAULT_TZ,
) -> Tuple[List[Dict[str, Any]], Dict[int, List[int]], List[TimeWindow], datetime]:
    """Construct ~25 synthetic tasks, dependencies, and weekly free windows."""
    zone = ZoneInfo(tz_name)
    monday = date(2026, 12, 14)
    search_start = datetime.combine(monday, dt_time(8, 0), tzinfo=timezone.utc)
    search_end = search_start + timedelta(days=7)

    busy: List[TimeWindow] = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        weekday = day.isoweekday()
        busy.append(_local_window(day, (13, 0), (13, 45), zone, "Lunch"))
        if weekday <= 5:
            busy.append(_local_window(day, (10, 0), (10, 30), zone, "Standup"))
        if weekday in (1, 3, 5):
            busy.append(_local_window(day, (11, 0), (12, 30), zone, "Lecture"))
        if weekday in (2, 4):
            busy.append(_local_window(day, (14, 30), (17, 0), zone, "Lab"))
        if weekday == 3:
            busy.append(_local_window(day, (19, 0), (20, 30), zone, "Evening Seminar"))
        if weekday == 6:
            busy.append(_local_window(day, (15, 0), (16, 30), zone, "Study Group"))

    free_windows = get_available_windows(
        busy_intervals=busy,
        search_start=search_start,
        search_end=search_end,
        work_start_time="09:00:00",
        work_end_time="22:00:00",
        work_days=[1, 2, 3, 4, 5, 6, 7],
        buffer_minutes=15,
        tz_name=tz_name,
    )

    specs: List[Tuple[int, str, str, str, int, int | None]] = [
        (1, "Design DB trigger schema", "code", "urgent", 60, 0),
        (2, "Write trigger integration tests", "code", "urgent", 90, 1),
        (3, "CS 61C Lab 4 pre-lab", "coursework", "high", 75, 1),
        (4, "Review OS concurrency notes", "coursework", "medium", 60, 1),
        (5, "Draft hackathon architecture diagram", "hackathon", "high", 60, 2),
        (6, "Build simulator prototype", "hackathon", "urgent", 120, 2),
        (7, "Benchmark scheduler latency", "code", "high", 45, 2),
        (8, "Submit internship application", "general", "urgent", 60, 2),
        (9, "Problem Set 5 exercises", "coursework", "high", 120, 3),
        (10, "Prepare Thursday lab report", "coursework", "medium", 90, 3),
        (11, "Verify lab output waveforms", "coursework", "high", 60, 3),
        (12, "Refactor calendar conflict check", "code", "medium", 75, 4),
        (13, "Write API contract doc", "code", "low", 45, 4),
        (14, "Record rehearsal demo clip", "hackathon", "high", 90, 4),
        (15, "Review demo clip audio", "hackathon", "medium", 30, 5),
        (16, "DBMS normalization practice", "coursework", "high", 90, 5),
        (17, "Algorithms DP problem set", "coursework", "medium", 120, 5),
        (18, "Update resume project bullets", "general", "low", 45, 5),
        (19, "Prepare pitch deck outline", "hackathon", "high", 60, 6),
        (20, "Polish pitch deck slides", "hackathon", "high", 90, 6),
        (21, "Team dry-run presentation", "hackathon", "urgent", 60, 6),
        (22, "Clean up test fixtures", "code", "low", 45, 6),
        (23, "Weekly retrospective notes", "general", "low", 30, 6),
        (24, "Read pgvector HNSW tuning guide", "code", "low", 60, None),
        (25, "Organize semester flashcards", "coursework", "low", 60, None),
    ]

    tasks: List[Dict[str, Any]] = []
    for tid, title, domain, priority, duration, due_offset in specs:
        tasks.append({
            "id": tid,
            "title": title,
            "domain": domain,
            "priority": priority,
            "duration_minutes": duration,
            "due_date": (monday + timedelta(days=due_offset)).isoformat() if due_offset is not None else None,
            "status": "open",
        })

    dependencies: Dict[int, List[int]] = {
        2: [1],
        6: [5],
        11: [10],
        15: [14],
        20: [19],
        21: [20],
    }

    return tasks, dependencies, free_windows, search_start


def _vary_tasks(base_tasks: Sequence[Dict[str, Any]], rng: random.Random) -> List[Dict[str, Any]]:
    varied: List[Dict[str, Any]] = []
    for task in base_tasks:
        factor = rng.uniform(0.75, 1.40)
        mins = max(15, int(round((int(task["duration_minutes"]) * factor) / 15.0)) * 15)
        varied.append({**task, "duration_minutes": mins})
    return varied


def run_benchmark(
    run_counts: Sequence[int] = DEFAULT_RUN_COUNTS,
    seed: int = 42,
    spread_days: bool = True,
    tz_name: str = DEFAULT_TZ,
) -> None:
    base_tasks, dependencies, free_windows, start_dt = build_synthetic_week(tz_name=tz_name)
    free_hours = sum(w.duration_minutes for w in free_windows) / 60.0
    print(
        f"Synthetic week: {len(base_tasks)} tasks, {len(dependencies)} dependency edges, "
        f"{len(free_windows)} free windows ({free_hours:.1f}h free), "
        f"spread_days={spread_days}, seed={seed}"
    )

    for n_runs in run_counts:
        rng = random.Random(seed)
        variants = [_vary_tasks(base_tasks, rng) for _ in range(n_runs)]

        placed_counts: List[int] = []
        t0 = time.perf_counter()
        for task_list in variants:
            res = allocate_task_slots(
                tasks=task_list,
                available_windows=free_windows,
                buffer_minutes=15,
                dependencies=dependencies,
                not_before=start_dt,
                tz_name=tz_name,
                now=start_dt,
                spread_days=spread_days,
            )
            placed_counts.append(len(res["scheduled"]))
        elapsed_s = time.perf_counter() - t0

        ms_per_run = (elapsed_s * 1000.0) / n_runs
        total_placed = sum(placed_counts)
        avg_placed = total_placed / n_runs
        print(
            f"runs={n_runs:4d} | total={elapsed_s:.4f}s | per_run={ms_per_run:.3f}ms | "
            f"placed={avg_placed:.1f}/{len(base_tasks)} avg "
            f"(min={min(placed_counts)}, max={max(placed_counts)}, total={total_placed})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark Compass allocate_task_slots")
    parser.add_argument("--seed", type=int, default=42, help="PRNG seed for duration perturbations")
    parser.add_argument(
        "--no-spread-days",
        action="store_true",
        help="Disable spread_days balancing (default: enabled)",
    )
    args = parser.parse_args()
    run_benchmark(seed=args.seed, spread_days=not args.no_spread_days)


if __name__ == "__main__":
    main()
