"""
Compass — Week Rehearsal Forecast Ledger (schema, upsert, lazy/batch scoring, guest lifecycle).

Stores at most one forecast per owner per local calendar day in ``rehearsals``,
resolves forecasts lazily for a single owner or in batch during nightly consolidation,
and supports guest data deletion, migration, and retention pruning.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Union

import asyncpg
from asyncpg.pool import PoolConnectionProxy

from backend.services.rehearsal_scoring import parse_json_value, score_rehearsal_forecast
from backend.services.user_timezone import resolve_timezone_name, resolve_zone
from backend.memory.rehearsals_guest import (
    count_guest_rehearsals,
    delete_guest_rehearsals,
    migrate_guest_rehearsals,
    prune_expired_guest_rehearsals,
)

DbConn = Union[asyncpg.Connection, PoolConnectionProxy]

logger = logging.getLogger("compass.memory.rehearsals")

REHEARSALS_SQL = """
CREATE TABLE IF NOT EXISTS rehearsals (
    id                      SERIAL           PRIMARY KEY,
    owner_id                TEXT             NOT NULL,
    is_guest                BOOLEAN          NOT NULL DEFAULT FALSE,
    forecast_local_date     DATE             NOT NULL,
    created_at              TIMESTAMPTZ      NOT NULL DEFAULT now(),
    horizon_dates           TEXT[]           NOT NULL DEFAULT '{}'::text[],
    timezone                TEXT             NOT NULL DEFAULT 'UTC',
    predicted_all_met_prob  DOUBLE PRECISION NOT NULL,
    predicted_interval      JSONB            NOT NULL DEFAULT '{}'::jsonb,
    calibration_source      TEXT             NOT NULL DEFAULT 'prior',
    per_task_predictions    JSONB            NOT NULL DEFAULT '[]'::jsonb,
    resolved_at             TIMESTAMPTZ,
    outcome                 JSONB,
    UNIQUE(owner_id, forecast_local_date)
);
CREATE INDEX IF NOT EXISTS idx_rehearsals_owner_created ON rehearsals(owner_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_rehearsals_owner_local_date ON rehearsals(owner_id, forecast_local_date DESC);
CREATE INDEX IF NOT EXISTS idx_rehearsals_unresolved ON rehearsals(resolved_at) WHERE resolved_at IS NULL;
"""


async def ensure_rehearsals(conn: DbConn) -> None:
    """Idempotently create the rehearsals table and indexes."""
    await conn.execute(REHEARSALS_SQL)


def _norm_owner(owner_id: str) -> str:
    return str(owner_id or "").strip().lower()


def _row_to_forecast(row: Mapping[str, Any]) -> Dict[str, Any]:
    created_at = row["created_at"]
    resolved_at = row["resolved_at"]
    local_date = row["forecast_local_date"]
    interval = parse_json_value(row["predicted_interval"], {})
    per_task = parse_json_value(row["per_task_predictions"], [])
    outcome = parse_json_value(row["outcome"], {}) if row["outcome"] is not None else None
    return {
        "id": int(row["id"]),
        "owner_id": str(row["owner_id"]),
        "is_guest": bool(row.get("is_guest", False)),
        "forecast_local_date": local_date.isoformat() if hasattr(local_date, "isoformat") else str(local_date),
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
        "horizon_dates": [str(d) for d in (row["horizon_dates"] or [])],
        "timezone": str(row["timezone"] or "UTC"),
        "predicted_all_met_probability": float(row["predicted_all_met_prob"]),
        "wilson_90": interval,
        "calibration_source": str(row["calibration_source"] or "prior"),
        "task_count": len(per_task),
        "per_task_predictions": per_task,
        "resolved_at": resolved_at.isoformat() if resolved_at and hasattr(resolved_at, "isoformat") else None,
        "outcome": outcome,
    }


def _extract_per_task_predictions(sim_result: Mapping[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for item in sim_result.get("per_task_miss_probability") or []:
        if not isinstance(item, Mapping):
            continue
        tid = item.get("task_id")
        if tid is None:
            continue
        due_val = item.get("due_at") or item.get("due_date") or item.get("due")
        out.append({
            "task_id": int(tid),
            "due": str(due_val) if due_val is not None and due_val != "" else None,
            "miss_probability": round(min(max(float(item.get("miss_probability", 0.0)), 0.0), 1.0), 6),
        })
    return out


async def upsert_rehearsal_forecast(
    conn: DbConn,
    *,
    owner_id: str,
    is_guest: bool,
    sim_result: Mapping[str, Any],
    created_at: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Store or replace the caller's rehearsal forecast for today's local calendar date."""
    clean_owner = _norm_owner(owner_id)
    if not clean_owner:
        raise ValueError("owner_id is required")

    tz_name = resolve_timezone_name(sim_result.get("timezone"))
    zone = resolve_zone(tz_name)
    now_utc = created_at
    if now_utc is None:
        raw_now = sim_result.get("now")
        if isinstance(raw_now, str) and raw_now.strip():
            now_utc = datetime.fromisoformat(raw_now.strip().replace("Z", "+00:00"))
        else:
            now_utc = datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    local_date: date = now_utc.astimezone(zone).date()
    horizon_dates = [str(d) for d in (sim_result.get("horizon_days") or [])]
    predicted_all_met = float(sim_result.get("all_deadlines_met_probability", 0.0))
    wilson_raw = sim_result.get("wilson_90") or {}
    predicted_interval = {
        "low": float(wilson_raw.get("low", 0.0)),
        "high": float(wilson_raw.get("high", 0.0)),
        "confidence": float(wilson_raw.get("confidence", 0.90)),
    }
    calibration_source = str(sim_result.get("calibration_source") or "prior")
    per_task = _extract_per_task_predictions(sim_result)

    row = await conn.fetchrow(
        """
        INSERT INTO rehearsals (
            owner_id,
            is_guest,
            forecast_local_date,
            created_at,
            horizon_dates,
            timezone,
            predicted_all_met_prob,
            predicted_interval,
            calibration_source,
            per_task_predictions,
            resolved_at,
            outcome
        ) VALUES (
            $1, $2, $3, $4, $5::text[], $6, $7, $8::jsonb, $9, $10::jsonb, NULL, NULL
        )
        ON CONFLICT (owner_id, forecast_local_date)
        DO UPDATE SET
            is_guest = EXCLUDED.is_guest,
            created_at = EXCLUDED.created_at,
            horizon_dates = EXCLUDED.horizon_dates,
            timezone = EXCLUDED.timezone,
            predicted_all_met_prob = EXCLUDED.predicted_all_met_prob,
            predicted_interval = EXCLUDED.predicted_interval,
            calibration_source = EXCLUDED.calibration_source,
            per_task_predictions = EXCLUDED.per_task_predictions,
            resolved_at = NULL,
            outcome = NULL
        RETURNING id, owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                  timezone, predicted_all_met_prob, predicted_interval, calibration_source,
                  per_task_predictions, resolved_at, outcome
        """,
        clean_owner,
        bool(is_guest),
        local_date,
        now_utc,
        horizon_dates,
        tz_name,
        predicted_all_met,
        json.dumps(predicted_interval),
        calibration_source,
        json.dumps(per_task),
    )
    return _row_to_forecast(row)


RESOLVE_BATCH_LIMIT = 500
RESOLVED_HISTORY_LIMIT = 500


async def resolve_pending_rehearsals(
    conn: DbConn,
    *,
    owner_id: Optional[str] = None,
    now: Optional[datetime] = None,
    dry_run: bool = False,
    limit: int = RESOLVE_BATCH_LIMIT,
) -> Dict[str, int]:
    """Score unresolved rehearsals whose task deadlines have passed (owner-scoped or all owners)."""
    now_utc = now if now is not None else datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    else:
        now_utc = now_utc.astimezone(timezone.utc)

    if owner_id is not None:
        clean_owner = _norm_owner(owner_id)
        if not clean_owner:
            return {"checked": 0, "resolved": 0, "skipped_pending": 0}
        pending_rows = await conn.fetch(
            """
            SELECT id, owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                   timezone, predicted_all_met_prob, predicted_interval, calibration_source,
                   per_task_predictions, resolved_at, outcome
            FROM rehearsals
            WHERE resolved_at IS NULL AND LOWER(owner_id) = LOWER($1)
            ORDER BY created_at ASC, id ASC
            LIMIT $2
            """,
            clean_owner,
            limit,
        )
    else:
        pending_rows = await conn.fetch(
            """
            SELECT id, owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                   timezone, predicted_all_met_prob, predicted_interval, calibration_source,
                   per_task_predictions, resolved_at, outcome
            FROM rehearsals
            WHERE resolved_at IS NULL
            ORDER BY created_at ASC, id ASC
            LIMIT $1
            """,
            limit,
        )

    if not pending_rows:
        return {"checked": 0, "resolved": 0, "skipped_pending": 0}

    task_id_set: set[int] = set()
    forecasts: List[Dict[str, Any]] = []
    for r in pending_rows:
        f_dict = dict(r)
        f_dict["per_task_predictions"] = parse_json_value(r["per_task_predictions"], [])
        forecasts.append(f_dict)
        for item in f_dict["per_task_predictions"]:
            if isinstance(item, Mapping) and item.get("task_id") is not None:
                try:
                    task_id_set.add(int(item["task_id"]))
                except (TypeError, ValueError):
                    pass

    tasks_by_id: Dict[int, Dict[str, Any]] = {}
    events_by_task_id: Dict[int, List[Dict[str, Any]]] = {}
    if task_id_set:
        task_ids = sorted(task_id_set)
        task_rows = await conn.fetch(
            """
            SELECT id, status, due_date, due_at, deleted_at, updated_at, user_id
            FROM tasks
            WHERE id = ANY($1::int[])
            """,
            task_ids,
        )
        tasks_by_id = {int(t["id"]): dict(t) for t in task_rows}

        event_rows = await conn.fetch(
            """
            SELECT id, task_id, old_status, new_status, old_deleted_at, new_deleted_at, created_at
            FROM task_events
            WHERE task_id = ANY($1::int[])
            ORDER BY created_at ASC, id ASC
            """,
            task_ids,
        )
        for ev in event_rows:
            events_by_task_id.setdefault(int(ev["task_id"]), []).append(dict(ev))

    resolved_count = 0
    for f_dict in forecasts:
        outcome = score_rehearsal_forecast(
            f_dict,
            tasks_by_id=tasks_by_id,
            events_by_task_id=events_by_task_id,
            now=now_utc,
        )
        if outcome is None:
            continue
        if dry_run:
            resolved_count += 1
        else:
            res = await conn.execute(
                """
                UPDATE rehearsals
                SET resolved_at = $2, outcome = $3::jsonb
                WHERE id = $1 AND resolved_at IS NULL
                """,
                int(f_dict["id"]),
                now_utc,
                json.dumps(outcome),
            )
            if "UPDATE 1" in res:
                resolved_count += 1

    return {
        "checked": len(pending_rows),
        "resolved": resolved_count,
        "skipped_pending": len(pending_rows) - resolved_count,
    }


async def list_owner_rehearsals(
    conn: DbConn,
    owner_id: str,
    *,
    limit: int = 20,
) -> Dict[str, Any]:
    """Return recent forecasts (up to ``limit``) and the latest resolved forecasts (bounded) for calibration."""
    clean_owner = _norm_owner(owner_id)
    if not clean_owner:
        return {"forecasts": [], "total_forecasts": 0, "resolved_forecasts": []}

    total_forecasts = int(
        await conn.fetchval(
            "SELECT COUNT(*) FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)",
            clean_owner,
        )
        or 0
    )
    recent_rows = await conn.fetch(
        """
        SELECT id, owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
               timezone, predicted_all_met_prob, predicted_interval, calibration_source,
               per_task_predictions, resolved_at, outcome
        FROM rehearsals
        WHERE LOWER(owner_id) = LOWER($1)
        ORDER BY forecast_local_date DESC, created_at DESC, id DESC
        LIMIT $2
        """,
        clean_owner,
        limit,
    )
    resolved_rows = await conn.fetch(
        """
        SELECT id, resolved_at, outcome
        FROM rehearsals
        WHERE LOWER(owner_id) = LOWER($1) AND resolved_at IS NOT NULL
        ORDER BY forecast_local_date DESC, id DESC
        LIMIT $2
        """,
        clean_owner,
        RESOLVED_HISTORY_LIMIT,
    )
    return {
        "forecasts": [_row_to_forecast(r) for r in recent_rows],
        "total_forecasts": total_forecasts,
        "resolved_forecasts": [dict(r) for r in resolved_rows],
    }


__all__ = [
    "REHEARSALS_SQL",
    "count_guest_rehearsals",
    "delete_guest_rehearsals",
    "ensure_rehearsals",
    "list_owner_rehearsals",
    "migrate_guest_rehearsals",
    "prune_expired_guest_rehearsals",
    "resolve_pending_rehearsals",
    "upsert_rehearsal_forecast",
]
