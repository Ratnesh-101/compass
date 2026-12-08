"""
Compass — Guest Lifecycle Helpers for Week Rehearsal Forecast Ledger.

Handles guest-to-account migration, privacy deletion, and retention pruning
for the ``rehearsals`` table.
"""

from __future__ import annotations

import logging
from typing import Union

import asyncpg
from asyncpg.pool import PoolConnectionProxy

DbConn = Union[asyncpg.Connection, PoolConnectionProxy]

logger = logging.getLogger("compass.memory.rehearsals_guest")


def _norm_owner(owner_id: str) -> str:
    return str(owner_id or "").strip().lower()


def _guest_variants(guest_id: str) -> tuple[str, str]:
    clean = str(guest_id or "").strip()
    alt = clean[6:] if clean.startswith("guest_") else f"guest_{clean}"
    return clean, alt


async def count_guest_rehearsals(conn: DbConn, guest_id: str, user_id: str) -> tuple[int, int]:
    """Return ``(total_guest_rehearsals, already_imported_count)`` safely."""
    try:
        has_table = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'rehearsals')"
        )
        if not has_table:
            return 0, 0
        gid, guest_alt = _guest_variants(guest_id)
        clean_user = _norm_owner(user_id)
        total = int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM rehearsals WHERE LOWER(owner_id) = LOWER($1) OR LOWER(owner_id) = LOWER($2)",
                gid,
                guest_alt,
            )
            or 0
        )
        already = 0
        if total > 0:
            has_log = await conn.fetchval(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'guest_migration_log')"
            )
            if has_log:
                already = int(
                    await conn.fetchval(
                        """
                        SELECT COUNT(*) FROM guest_migration_log gml
                        JOIN rehearsals r ON r.id::text = gml.entity_key
                        WHERE (gml.guest_id = $1 OR gml.guest_id = $2)
                          AND gml.user_id = $3
                          AND gml.entity_type = 'rehearsal'
                        """,
                        gid,
                        guest_alt,
                        clean_user,
                    )
                    or 0
                )
        return total, already
    except Exception as exc:
        logger.warning("Could not inspect guest rehearsals for %s: %s", guest_id, exc)
        return 0, 0


async def migrate_guest_rehearsals(conn: DbConn, guest_id: str, user_id: str) -> int:
    """Clone guest rehearsal forecasts to the user account (non-destructive, idempotent)."""
    try:
        has_table = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'rehearsals')"
        )
        if not has_table:
            return 0
        gid, guest_alt = _guest_variants(guest_id)
        clean_user = _norm_owner(user_id)
        rows = await conn.fetch(
            """
            SELECT r.id, r.forecast_local_date, r.created_at, r.horizon_dates, r.timezone,
                   r.predicted_all_met_prob, r.predicted_interval, r.calibration_source,
                   r.per_task_predictions, r.resolved_at, r.outcome
            FROM rehearsals r
            WHERE (LOWER(r.owner_id) = LOWER($1) OR LOWER(r.owner_id) = LOWER($2))
              AND NOT EXISTS (
                  SELECT 1 FROM guest_migration_log gml
                  WHERE (gml.guest_id = $1 OR gml.guest_id = $2)
                    AND gml.user_id = $3
                    AND gml.entity_type = 'rehearsal'
                    AND gml.entity_key = r.id::text
              )
            ORDER BY r.forecast_local_date ASC, r.id ASC
            """,
            gid,
            guest_alt,
            clean_user,
        )
        if not rows:
            return 0

        migrated = 0
        for row in rows:
            claim_res = await conn.execute(
                """
                INSERT INTO guest_migration_log (guest_id, user_id, entity_type, entity_key, detail)
                VALUES ($1, $2, 'rehearsal', $3, json_build_object('forecast_local_date', $4::text))
                ON CONFLICT (guest_id, user_id, entity_type, entity_key) WHERE entity_key IS NOT NULL DO NOTHING
                """,
                gid,
                clean_user,
                str(row["id"]),
                row["forecast_local_date"].isoformat(),
            )
            if "INSERT 0 1" in claim_res:
                ins_res = await conn.execute(
                    """
                    INSERT INTO rehearsals (
                        owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                        timezone, predicted_all_met_prob, predicted_interval, calibration_source,
                        per_task_predictions, resolved_at, outcome
                    ) VALUES (
                        $1, FALSE, $2, $3, $4::text[], $5, $6, $7::jsonb, $8, $9::jsonb, $10, $11::jsonb
                    )
                    ON CONFLICT (owner_id, forecast_local_date) DO NOTHING
                    """,
                    clean_user,
                    row["forecast_local_date"],
                    row["created_at"],
                    row["horizon_dates"],
                    row["timezone"],
                    row["predicted_all_met_prob"],
                    row["predicted_interval"],
                    row["calibration_source"],
                    row["per_task_predictions"],
                    row["resolved_at"],
                    row["outcome"],
                )
                if "INSERT 0 1" in ins_res:
                    migrated += 1
        return migrated
    except Exception as exc:
        logger.warning("Could not migrate guest rehearsals from %s to %s: %s", guest_id, user_id, exc)
        return 0


async def delete_guest_rehearsals(conn: DbConn, guest_id: str) -> int:
    """Permanently delete all rehearsal forecasts belonging to a guest."""
    try:
        has_table = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'rehearsals')"
        )
        if not has_table:
            return 0
        gid, guest_alt = _guest_variants(guest_id)
        res = await conn.execute(
            """
            DELETE FROM rehearsals
            WHERE LOWER(owner_id) = LOWER($1) OR LOWER(owner_id) = LOWER($2)
            """,
            gid,
            guest_alt,
        )
        parts = res.split()
        return int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0
    except Exception as exc:
        logger.warning("Could not delete guest rehearsals for %s: %s", guest_id, exc)
        return 0


async def prune_expired_guest_rehearsals(
    conn: DbConn,
    retention_days: int = 30,
    *,
    dry_run: bool = False,
) -> int:
    """Delete (or count in dry_run) guest rehearsal rows older than ``retention_days``."""
    try:
        has_table = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'rehearsals')"
        )
        if not has_table:
            return 0
        interval = str(retention_days)
        if dry_run:
            return int(
                await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM rehearsals
                    WHERE created_at < now() - ($1 || ' days')::interval
                      AND (
                          is_guest = TRUE
                          OR owner_id LIKE 'guest_%'
                          OR owner_id IN (SELECT guest_id FROM guest_mint_log)
                          OR owner_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                      )
                    """,
                    interval,
                )
                or 0
            )
        res = await conn.execute(
            """
            DELETE FROM rehearsals
            WHERE created_at < now() - ($1 || ' days')::interval
              AND (
                  is_guest = TRUE
                  OR owner_id LIKE 'guest_%'
                  OR owner_id IN (SELECT guest_id FROM guest_mint_log)
                  OR owner_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              )
            """,
            interval,
        )
        parts = res.split()
        return int(parts[1]) if len(parts) == 2 and parts[1].isdigit() else 0
    except Exception as exc:
        logger.warning("Could not prune expired guest rehearsals: %s", exc)
        return 0


__all__ = [
    "count_guest_rehearsals",
    "delete_guest_rehearsals",
    "migrate_guest_rehearsals",
    "prune_expired_guest_rehearsals",
]
