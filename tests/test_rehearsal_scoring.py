"""
Pure unit tests for Week 6 Dress Rehearsal forecast scoring and calibration summary.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from backend.services.rehearsal_scoring import (
    MIN_CALIBRATION_PREDICTIONS,
    score_rehearsal_forecast,
    summarize_calibration_history,
)


def test_score_rehearsal_forecast_pure_outcomes_and_exclusions():
    """Scores met/overdue/late/deleted/deadline-moved tasks and waits on future deadlines."""
    now_after = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc)
    now_before = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    forecast = {
        "timezone": "UTC",
        "per_task_predictions": [
            {"task_id": 1, "due": "2026-12-10", "miss_probability": 0.2},
            {"task_id": 2, "due": "2026-12-10", "miss_probability": 0.7},
            {"task_id": 3, "due": "2026-12-10", "miss_probability": 0.3},
            {"task_id": 4, "due": "2026-12-10", "miss_probability": 0.5},
            {"task_id": 5, "due": "2026-12-11", "miss_probability": 0.4},
            {"task_id": 6, "due": "2026-12-11", "miss_probability": 0.1},
        ],
    }

    tasks_by_id = {
        # 1: done before deadline (2026-12-10T23:59:59Z) -> met
        1: {"id": 1, "status": "done", "due_date": date(2026, 12, 10), "due_at": None, "deleted_at": None},
        # 2: overdue -> missed
        2: {"id": 2, "status": "overdue", "due_date": date(2026, 12, 10), "due_at": None, "deleted_at": None},
        # 3: done late (2026-12-11T02:00:00Z > 2026-12-10T23:59:59Z) -> missed
        3: {"id": 3, "status": "done", "due_date": date(2026, 12, 10), "due_at": None, "deleted_at": None},
        # 4: soft-deleted -> excluded
        4: {
            "id": 4,
            "status": "open",
            "due_date": date(2026, 12, 10),
            "due_at": None,
            "deleted_at": datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc),
        },
        # 5: deadline moved after forecast (Dec 11 -> Dec 15) -> excluded
        5: {"id": 5, "status": "open", "due_date": date(2026, 12, 15), "due_at": None, "deleted_at": None},
        # 6: missing from tasks (hard-deleted) -> excluded
    }

    events_by_task_id = {
        1: [
            {
                "id": 10,
                "task_id": 1,
                "old_status": "open",
                "new_status": "done",
                "created_at": datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc),
            }
        ],
        3: [
            # Completed early, reopened, then completed late -> latest done wins
            {
                "id": 11,
                "task_id": 3,
                "old_status": "open",
                "new_status": "done",
                "created_at": datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc),
            },
            {
                "id": 12,
                "task_id": 3,
                "old_status": "done",
                "new_status": "open",
                "created_at": datetime(2026, 12, 10, 11, 0, tzinfo=timezone.utc),
            },
            {
                "id": 13,
                "task_id": 3,
                "old_status": "open",
                "new_status": "done",
                "created_at": datetime(2026, 12, 11, 2, 0, tzinfo=timezone.utc),
            },
        ],
    }

    # Before 2026-12-10T23:59:59Z, non-excluded tasks 1..3 have not passed deadline yet -> None
    assert (
        score_rehearsal_forecast(
            forecast,
            tasks_by_id=tasks_by_id,
            events_by_task_id=events_by_task_id,
            now=now_before,
        )
        is None
    )

    outcome = score_rehearsal_forecast(
        forecast,
        tasks_by_id=tasks_by_id,
        events_by_task_id=events_by_task_id,
        now=now_after,
    )
    assert outcome is not None
    assert outcome["total_tasks"] == 6
    assert outcome["scored_tasks"] == 3
    assert outcome["excluded_tasks"] == 3
    assert outcome["met_count"] == 1
    assert outcome["missed_count"] == 2
    assert outcome["all_met"] is False

    by_id = {entry["task_id"]: entry for entry in outcome["tasks"]}
    assert by_id[1]["status"] == "met"
    assert by_id[1]["actual_missed"] == 0
    assert by_id[2]["status"] == "missed"
    assert by_id[2]["actual_missed"] == 1
    assert by_id[3]["status"] == "missed"
    assert by_id[3]["actual_missed"] == 1
    assert by_id[4]["status"] == "excluded"
    assert by_id[4]["reason"] == "deleted"
    assert by_id[5]["status"] == "excluded"
    assert by_id[5]["reason"] == "deadline_moved"
    assert by_id[6]["status"] == "excluded"
    assert by_id[6]["reason"] == "deleted"

    expected_brier = round(((0.2 - 0) ** 2 + (0.7 - 1) ** 2 + (0.3 - 1) ** 2) / 3.0, 6)
    assert outcome["brier_score"] == pytest.approx(expected_brier, abs=1e-6)


def test_summarize_calibration_history_threshold_and_buckets():
    """Withholds score below 20 predictions; computes Brier score and buckets at >=20."""
    below_rows = [
        {
            "resolved_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
            "outcome": {
                "tasks": [
                    {"task_id": i, "miss_probability": 0.2, "status": "met", "actual_missed": 0}
                    for i in range(MIN_CALIBRATION_PREDICTIONS - 1)
                ]
            },
        }
    ]
    insufficient = summarize_calibration_history(below_rows)
    assert insufficient["enough_data"] is False
    assert insufficient["resolved_predictions"] == 19
    assert insufficient["message"] == "Not enough data yet"
    assert insufficient["brier_score"] is None
    assert insufficient["buckets"] == []

    # 20 predictions: 10 in [0, 0.25) with 1 miss; 10 in [0.75, 1.0] with 8 misses
    tasks_20 = [
        {"task_id": i, "miss_probability": 0.1, "status": "missed" if i == 0 else "met", "actual_missed": 1 if i == 0 else 0}
        for i in range(10)
    ] + [
        {"task_id": 100 + i, "miss_probability": 0.8, "status": "missed" if i < 8 else "met", "actual_missed": 1 if i < 8 else 0}
        for i in range(10)
    ]
    ready = summarize_calibration_history([
        {"resolved_at": datetime(2026, 12, 11, tzinfo=timezone.utc), "outcome": {"tasks": tasks_20}},
    ])
    assert ready["enough_data"] is True
    assert ready["resolved_predictions"] == 20
    assert ready["resolved_forecasts"] == 1
    expected_brier = round((9 * (0.1**2) + 1 * (0.9**2) + 8 * (0.2**2) + 2 * (0.8**2)) / 20.0, 4)
    assert ready["brier_score"] == pytest.approx(expected_brier, abs=1e-4)

    buckets = {b["label"]: b for b in ready["buckets"]}
    assert buckets["0–25%"]["count"] == 10
    assert buckets["0–25%"]["predicted_miss_rate"] == pytest.approx(0.1, abs=1e-4)
    assert buckets["0–25%"]["actual_miss_rate"] == pytest.approx(0.1, abs=1e-4)
    assert buckets["75–100%"]["count"] == 10
    assert buckets["75–100%"]["predicted_miss_rate"] == pytest.approx(0.8, abs=1e-4)
    assert buckets["75–100%"]["actual_miss_rate"] == pytest.approx(0.8, abs=1e-4)
    assert buckets["25–50%"]["count"] == 0
    assert buckets["25–50%"]["actual_miss_rate"] is None
