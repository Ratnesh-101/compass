"""
Compass — Pure Scoring & Calibration Summary for Week Rehearsal Forecasts.

Zero-DB, zero-LLM functions that compare stored rehearsal predictions against
actual task outcomes using ``task_events`` completion timestamps.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from backend.services.cognitive_conflicts import _ensure_utc
from backend.services.scheduler import _raw_due, normalize_task_deadline
from backend.services.user_timezone import resolve_zone

MIN_CALIBRATION_PREDICTIONS = 20

CALIBRATION_BUCKETS: Tuple[Tuple[str, float, float], ...] = (
    ("0–25%", 0.0, 0.25),
    ("25–50%", 0.25, 0.50),
    ("50–75%", 0.50, 0.75),
    ("75–100%", 0.75, 1.0),
)


def parse_json_value(raw: Any, default: Any) -> Any:
    """Safely parse a JSONB string or copy a mapping/sequence value."""
    if raw is None:
        return default
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return default
        if isinstance(default, dict):
            return parsed if isinstance(parsed, dict) else default
        if isinstance(default, list):
            return parsed if isinstance(parsed, list) else default
        return parsed
    if isinstance(default, dict) and isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(default, list) and isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return list(raw)
    return default


def _parse_utc(val: Any) -> Optional[datetime]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return _ensure_utc(val)
    if isinstance(val, str):
        clean = val.strip()
        if not clean:
            return None
        try:
            return _ensure_utc(clean)
        except (ValueError, TypeError):
            return None
    return None


def _latest_done_event_time(events: Sequence[Mapping[str, Any]]) -> Optional[datetime]:
    """Return the UTC timestamp of the most recent transition into ``done``."""
    ordered = sorted(
        events,
        key=lambda ev: (
            _parse_utc(ev.get("created_at")) or datetime.min.replace(tzinfo=timezone.utc),
            int(ev.get("id") or 0),
        ),
    )
    latest_done: Optional[datetime] = None
    for ev in ordered:
        old_status = str(ev.get("old_status") or "").lower().strip()
        new_status = str(ev.get("new_status") or "").lower().strip()
        if new_status in ("done", "completed") and old_status not in ("done", "completed"):
            ts = _parse_utc(ev.get("created_at"))
            if ts is not None:
                latest_done = ts
    return latest_done


def _build_per_task_entry(
    task_id: Any,
    due: Any,
    miss_prob: float,
    status: str,
    *,
    reason: Optional[str] = None,
    actual_missed: Optional[int] = None,
    done_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    entry: Dict[str, Any] = {
        "task_id": task_id,
        "due": str(due) if due is not None and due != "" else None,
        "miss_probability": round(miss_prob, 6),
        "status": status,
    }
    if reason is not None:
        entry["reason"] = reason
    if actual_missed is not None:
        entry["actual_missed"] = actual_missed
    if status in ("met", "missed"):
        entry["done_at"] = done_at.isoformat() if done_at is not None else None
    return entry


def _horizon_end_date(raw_dates: Any) -> Optional[date]:
    """Last date of a stored forecast horizon (ISO strings or dates); None when absent or unparseable."""
    parsed: List[date] = []
    for d in raw_dates or []:
        try:
            parsed.append(d if isinstance(d, date) else date.fromisoformat(str(d)[:10]))
        except ValueError:
            continue
    return max(parsed) if parsed else None


def score_rehearsal_forecast(
    forecast: Mapping[str, Any],
    *,
    tasks_by_id: Mapping[int, Mapping[str, Any]],
    events_by_task_id: Mapping[int, Sequence[Mapping[str, Any]]],
    now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """Score one stored rehearsal forecast against current task state and ``task_events``.

    Returns ``None`` if at least one non-deleted, non-moved task due inside the forecast's
    horizon still has a deadline in the future relative to ``now``. Otherwise returns the
    resolved ``outcome`` dictionary:
      - done before its deadline => ``met`` (``actual_missed = 0``)
      - overdue or done late     => ``missed`` (``actual_missed = 1``)
      - deleted or deadline moved after the forecast (or no deadline) => ``excluded``
      - due after the last horizon date (never forecast to miss) => ``excluded`` (``beyond_horizon``)
    """
    now_utc = _parse_utc(now) or datetime.now(timezone.utc)
    zone = resolve_zone(forecast.get("timezone"))
    predictions = parse_json_value(forecast.get("per_task_predictions"), [])
    horizon_end = _horizon_end_date(forecast.get("horizon_dates"))

    task_results: List[Dict[str, Any]] = []
    for pred in predictions:
        if not isinstance(pred, Mapping):
            continue
        raw_tid = pred.get("task_id")
        try:
            tid = int(raw_tid)
        except (TypeError, ValueError):
            continue

        try:
            miss_prob = min(max(float(pred.get("miss_probability", 0.0)), 0.0), 1.0)
        except (TypeError, ValueError):
            miss_prob = 0.0

        raw_due = pred.get("due")
        forecast_due_dt = normalize_task_deadline(raw_due, zone=zone)
        if forecast_due_dt is None:
            task_results.append(_build_per_task_entry(tid, raw_due, miss_prob, "excluded", reason="no_deadline"))
            continue

        task = tasks_by_id.get(tid)
        if task is None or task.get("deleted_at") is not None:
            task_results.append(_build_per_task_entry(tid, raw_due, miss_prob, "excluded", reason="deleted"))
            continue

        current_due_dt = normalize_task_deadline(_raw_due(dict(task)), zone=zone)
        if current_due_dt is None or abs((current_due_dt - forecast_due_dt).total_seconds()) > 1.0:
            task_results.append(_build_per_task_entry(tid, raw_due, miss_prob, "excluded", reason="deadline_moved"))
            continue

        if horizon_end is not None and forecast_due_dt.astimezone(zone).date() > horizon_end:
            task_results.append(_build_per_task_entry(tid, raw_due, miss_prob, "excluded", reason="beyond_horizon"))
            continue

        if now_utc < forecast_due_dt:
            return None

        status_str = str(task.get("status") or "").lower().strip()
        if status_str in ("done", "completed"):
            done_at = _latest_done_event_time(events_by_task_id.get(tid, ()))
            if done_at is None:
                done_at = _parse_utc(task.get("updated_at"))
            if done_at is not None and done_at <= forecast_due_dt:
                task_results.append(
                    _build_per_task_entry(tid, raw_due, miss_prob, "met", actual_missed=0, done_at=done_at)
                )
            else:
                task_results.append(
                    _build_per_task_entry(tid, raw_due, miss_prob, "missed", actual_missed=1, done_at=done_at)
                )
        else:
            task_results.append(
                _build_per_task_entry(tid, raw_due, miss_prob, "missed", actual_missed=1, done_at=None)
            )

    scored = [entry for entry in task_results if entry["status"] in ("met", "missed")]
    scored_tasks = len(scored)
    excluded_tasks = sum(1 for entry in task_results if entry["status"] == "excluded")
    met_count = sum(1 for entry in scored if entry["status"] == "met")
    missed_count = sum(1 for entry in scored if entry["status"] == "missed")
    brier_sum = round(sum((entry["miss_probability"] - entry["actual_missed"]) ** 2 for entry in scored), 6)
    brier_score = round(brier_sum / scored_tasks, 6) if scored_tasks > 0 else None
    all_met: Optional[bool] = (missed_count == 0) if scored_tasks > 0 else None

    return {
        "total_tasks": len(task_results),
        "scored_tasks": scored_tasks,
        "excluded_tasks": excluded_tasks,
        "met_count": met_count,
        "missed_count": missed_count,
        "all_met": all_met,
        "brier_sum": brier_sum,
        "brier_score": brier_score,
        "tasks": task_results,
    }


def _bucket_index(miss_probability: float) -> int:
    for idx, (_, low, high) in enumerate(CALIBRATION_BUCKETS):
        is_last = idx == len(CALIBRATION_BUCKETS) - 1
        if (miss_probability >= low and miss_probability <= high) if is_last else (low <= miss_probability < high):
            return idx
    return len(CALIBRATION_BUCKETS) - 1


def summarize_calibration_history(
    resolved_forecasts: Sequence[Mapping[str, Any]],
    *,
    min_predictions: int = MIN_CALIBRATION_PREDICTIONS,
) -> Dict[str, Any]:
    """Compute Brier score and probability buckets across resolved task predictions.

    Below ``min_predictions`` (default 20), returns ``enough_data=False``,
    ``message="Not enough data yet"``, ``brier_score=None``, and empty ``buckets``.
    """
    scored_pairs: List[Tuple[float, int]] = []
    resolved_forecasts_count = 0

    for forecast in resolved_forecasts:
        if forecast.get("resolved_at") is None:
            continue
        resolved_forecasts_count += 1
        outcome = parse_json_value(forecast.get("outcome"), {})
        tasks = outcome.get("tasks") if isinstance(outcome, Mapping) else None
        if not isinstance(tasks, Sequence) or isinstance(tasks, (str, bytes)):
            continue
        for entry in tasks:
            if not isinstance(entry, Mapping):
                continue
            if entry.get("status") not in ("met", "missed"):
                continue
            raw_p = entry.get("miss_probability")
            raw_y = entry.get("actual_missed")
            if raw_p is None or raw_y is None:
                continue
            try:
                p = min(max(float(raw_p), 0.0), 1.0)
                y = 1 if int(raw_y) != 0 else 0
            except (TypeError, ValueError):
                continue
            scored_pairs.append((p, y))

    resolved_predictions = len(scored_pairs)
    if resolved_predictions < min_predictions:
        return {
            "enough_data": False,
            "min_predictions": min_predictions,
            "resolved_predictions": resolved_predictions,
            "resolved_forecasts": resolved_forecasts_count,
            "status": "insufficient_data",
            "message": "Not enough data yet",
            "brier_score": None,
            "buckets": [],
        }

    brier_score = round(sum((p - y) ** 2 for p, y in scored_pairs) / float(resolved_predictions), 4)
    bucket_rows: List[List[Tuple[float, int]]] = [[] for _ in CALIBRATION_BUCKETS]
    for p, y in scored_pairs:
        bucket_rows[_bucket_index(p)].append((p, y))

    buckets: List[Dict[str, Any]] = []
    for idx, (label, low, high) in enumerate(CALIBRATION_BUCKETS):
        items = bucket_rows[idx]
        count = len(items)
        if count == 0:
            buckets.append({
                "label": label,
                "range_low": low,
                "range_high": high,
                "count": 0,
                "predicted_miss_rate": None,
                "actual_miss_rate": None,
                "predicted_met_rate": None,
                "actual_met_rate": None,
                "missed_count": 0,
                "met_count": 0,
            })
            continue

        pred_miss = round(sum(p for p, _ in items) / float(count), 4)
        missed_count = sum(y for _, y in items)
        actual_miss = round(missed_count / float(count), 4)
        buckets.append({
            "label": label,
            "range_low": low,
            "range_high": high,
            "count": count,
            "predicted_miss_rate": pred_miss,
            "actual_miss_rate": actual_miss,
            "predicted_met_rate": round(1.0 - pred_miss, 4),
            "actual_met_rate": round(1.0 - actual_miss, 4),
            "missed_count": missed_count,
            "met_count": count - missed_count,
        })

    return {
        "enough_data": True,
        "min_predictions": min_predictions,
        "resolved_predictions": resolved_predictions,
        "resolved_forecasts": resolved_forecasts_count,
        "status": "ready",
        "message": f"Calibration across {resolved_predictions} resolved task predictions.",
        "brier_score": brier_score,
        "buckets": buckets,
    }


__all__ = [
    "CALIBRATION_BUCKETS",
    "MIN_CALIBRATION_PREDICTIONS",
    "parse_json_value",
    "score_rehearsal_forecast",
    "summarize_calibration_history",
]
