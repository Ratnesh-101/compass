"""
Tests for Week 6 Dress Rehearsal forecast ledger, GET /api/rehearsal/history isolation,
nightly consolidation, guest migration/deletion, and retention purge.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient

from backend.dependencies import generate_guest_token
from backend.jobs.consolidate import score_rehearsal_forecasts
from backend.memory import structured
from backend.memory.db import get_pool
from backend.memory.rehearsals import ensure_rehearsals, upsert_rehearsal_forecast
from backend.routers.auth import create_session
from backend.services.budgets import prune_expired_guests


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_session(user_id)}"}


@pytest.mark.asyncio
@pytest.mark.route("GET /api/rehearsal/history")
async def test_neg_get_rehearsal_history_isolation(client: AsyncClient):
    """History enforces 401, owner scoping, and lazy resolution scoped to caller only."""
    user_a = f"alice_hist_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_hist_{uuid.uuid4().hex[:6]}@example.com"

    assert (await client.get("/api/rehearsal/history")).status_code == 401

    pool = await get_pool()
    created_ids: list[int] = []
    past_due = (datetime.now(timezone.utc) - timedelta(days=2)).date()

    try:
        async with pool.acquire() as conn:
            await ensure_rehearsals(conn)
            t_a = await structured.create_task(
                conn,
                domain="code",
                title="Alice Past Task",
                due_date=past_due,
                status="open",
                priority="high",
                duration_minutes=60,
                user_id=user_a,
            )
            created_ids.append(t_a["id"])
            await conn.execute(
                """
                INSERT INTO rehearsals (
                    owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                    timezone, predicted_all_met_prob, predicted_interval, calibration_source,
                    per_task_predictions
                ) VALUES (
                    $1, FALSE, $2, now() - interval '3 days', $3::text[], 'UTC', 0.8,
                    '{"low": 0.7, "high": 0.9, "confidence": 0.9}'::jsonb, 'prior', $4::jsonb
                )
                """,
                user_a.lower(),
                past_due - timedelta(days=1),
                [past_due.isoformat()],
                f'[{{"task_id": {t_a["id"]}, "due": "{past_due.isoformat()}", "miss_probability": 0.2}}]',
            )

        # User B reads history -> sees 0 forecasts and NEVER resolves User A's pending forecast
        res_b = await client.get("/api/rehearsal/history", headers=_auth(user_b))
        assert res_b.status_code == 200
        body_b = res_b.json()
        assert body_b["forecasts"] == []
        assert body_b["total_forecasts"] == 0
        assert body_b["calibration_summary"]["enough_data"] is False
        assert body_b["calibration_summary"]["message"] == "Not enough data yet"
        assert body_b["calibration_summary"]["brier_score"] is None

        async with pool.acquire() as conn:
            a_resolved = await conn.fetchval(
                "SELECT resolved_at FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)",
                user_a,
            )
            assert a_resolved is None

        # Guest cannot see User A's forecasts either
        _, guest_tok = generate_guest_token()
        res_g = await client.get("/api/rehearsal/history", headers={"x-guest-token": guest_tok})
        assert res_g.status_code == 200
        assert res_g.json()["forecasts"] == []

        # User A reads own history -> lazily resolves User A's past-due forecast
        res_a = await client.get("/api/rehearsal/history", headers=_auth(user_a))
        assert res_a.status_code == 200
        body_a = res_a.json()
        assert body_a["total_forecasts"] == 1
        assert body_a["forecasts"][0]["resolved_at"] is not None
        assert body_a["forecasts"][0]["outcome"]["missed_count"] == 1
        assert body_a["calibration_summary"]["enough_data"] is False
        assert body_a["calibration_summary"]["resolved_predictions"] == 1
        assert body_a["calibration_summary"]["brier_score"] is None
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM rehearsals WHERE LOWER(owner_id) = ANY($1::text[])", [user_a.lower(), user_b.lower()])
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_run_upserts_per_local_day_and_storage_failure_never_fails_run(
    client: AsyncClient,
    monkeypatch,
):
    """POST /api/rehearsal/run stores at most one row per local day and survives storage errors."""
    user = f"alice_upsert_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=2)).date()

    try:
        async with pool.acquire() as conn:
            t = await structured.create_task(
                conn,
                domain="code",
                title="Upsert Target Task",
                due_date=due_soon,
                status="open",
                priority="high",
                duration_minutes=60,
                user_id=user,
            )
            created_ids.append(t["id"])

        r1 = await client.post("/api/rehearsal/run?tz=Asia/Kolkata", json={"runs": 15, "seed": 1}, headers=headers)
        r2 = await client.post("/api/rehearsal/run?tz=Asia/Kolkata", json={"runs": 25, "seed": 2}, headers=headers)
        assert r1.status_code == 200
        assert r2.status_code == 200

        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, forecast_local_date, timezone, per_task_predictions FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)",
                user,
            )
            assert len(rows) == 1
            assert rows[0]["timezone"] == "Asia/Kolkata"

        # Storage failure must never fail /api/rehearsal/run
        async def _boom(*_args, **_kwargs):
            raise RuntimeError("simulated DB outage")

        monkeypatch.setattr("backend.routers.rehearsal._persist_rehearsal_forecast", _boom)
        r3 = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 15, "seed": 3}, headers=headers)
        assert r3.status_code == 200
        assert r3.json()["runs"] == 15
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)", user)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_nightly_consolidation_scoring_idempotent_with_dry_run():
    """Nightly consolidation scores passed forecasts once, honoring dry_run and task_events."""
    user = f"alice_con_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    created_ids: list[int] = []
    past_due = (datetime.now(timezone.utc) - timedelta(days=1)).date()

    try:
        async with pool.acquire() as conn:
            await ensure_rehearsals(conn)
            t_done = await structured.create_task(
                conn,
                domain="coursework",
                title="Done Before Deadline",
                due_date=past_due,
                status="open",
                priority="high",
                duration_minutes=45,
                user_id=user,
            )
            t_late = await structured.create_task(
                conn,
                domain="code",
                title="Still Overdue",
                due_date=past_due,
                status="overdue",
                priority="high",
                duration_minutes=45,
                user_id=user,
            )
            created_ids.extend([t_done["id"], t_late["id"]])

            # Trigger writes task_events row; backdate its created_at before past_due end-of-day
            await structured.update_task_status(conn, t_done["id"], "done", owner_id=user)
            before_due = datetime.combine(past_due, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=12)
            await conn.execute(
                "UPDATE task_events SET created_at = $1 WHERE task_id = $2 AND new_status = 'done'",
                before_due,
                t_done["id"],
            )

            sim_payload = {
                "timezone": "UTC",
                "now": (before_due - timedelta(days=1)).isoformat(),
                "horizon_days": [past_due.isoformat()],
                "all_deadlines_met_probability": 0.5,
                "wilson_90": {"low": 0.35, "high": 0.65, "confidence": 0.9},
                "calibration_source": "prior",
                "per_task_miss_probability": [
                    {"task_id": t_done["id"], "due_date": past_due.isoformat(), "miss_probability": 0.2},
                    {"task_id": t_late["id"], "due_date": past_due.isoformat(), "miss_probability": 0.6},
                ],
            }
            stored = await upsert_rehearsal_forecast(
                conn,
                owner_id=user,
                is_guest=False,
                sim_result=sim_payload,
                created_at=before_due - timedelta(days=1),
            )

            dry = await score_rehearsal_forecasts(conn, dry_run=True)
            assert dry["resolved"] >= 1
            still_null = await conn.fetchval("SELECT resolved_at FROM rehearsals WHERE id = $1", stored["id"])
            assert still_null is None

            real = await score_rehearsal_forecasts(conn, dry_run=False)
            assert real["resolved"] >= 1
            row = await conn.fetchrow("SELECT resolved_at, outcome FROM rehearsals WHERE id = $1", stored["id"])
            assert row["resolved_at"] is not None

            # Idempotent on second run
            again = await score_rehearsal_forecasts(conn, dry_run=False)
            assert again["resolved"] == 0
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)", user)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_guest_rehearsal_migration_deletion_and_retention_purge(client: AsyncClient):
    """Covers guest-to-account migration, DELETE /api/guest/data, and prune_expired_guests."""
    gid, g_tok = generate_guest_token()
    user = f"alice_mig_{uuid.uuid4().hex[:6]}@example.com"
    user_auth = _auth(user)
    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=3)).date()
    expired_gid = str(uuid.uuid4())

    try:
        async with pool.acquire() as conn:
            t = await structured.create_task(
                conn,
                domain="code",
                title="Guest Rehearsal Task",
                due_date=due_soon,
                status="open",
                priority="medium",
                duration_minutes=60,
                user_id=gid,
            )
            created_ids.append(t["id"])

        run_res = await client.post(
            "/api/rehearsal/run",
            json={"runs": 15, "seed": 4},
            headers={"x-guest-token": g_tok, "x-guest-id": gid},
        )
        assert run_res.status_code == 200

        status_res = await client.get(
            "/api/migration/status",
            headers={**user_auth, "x-guest-token": g_tok, "x-guest-id": gid},
        )
        assert status_res.status_code == 200
        assert status_res.json()["eligible"] is True
        assert status_res.json()["total_rehearsals"] == 1

        mig1 = await client.post(
            "/api/migration/import-all",
            headers={**user_auth, "x-guest-token": g_tok, "x-guest-id": gid},
        )
        assert mig1.status_code == 200
        assert mig1.json()["imported_rehearsals"] == 1

        # Idempotent re-import
        mig2 = await client.post(
            "/api/migration/import-all",
            headers={**user_auth, "x-guest-token": g_tok, "x-guest-id": gid},
        )
        assert mig2.status_code == 200
        assert mig2.json()["imported_rehearsals"] == 0

        # Delete guest data wipes guest row while keeping migrated user row
        del_res = await client.delete(
            "/api/guest/data",
            headers={"x-guest-token": g_tok, "x-guest-id": gid},
        )
        assert del_res.status_code == 200
        assert del_res.json()["deleted_rehearsals"] == 1

        hist_user = await client.get("/api/rehearsal/history", headers=user_auth)
        assert hist_user.status_code == 200
        assert hist_user.json()["total_forecasts"] == 1

        # Retention purge: expired guest row deleted, old authenticated user row preserved
        async with pool.acquire() as conn:
            old_day = (datetime.now(timezone.utc) - timedelta(days=45)).date()
            await conn.execute(
                """
                INSERT INTO rehearsals (
                    owner_id, is_guest, forecast_local_date, created_at, horizon_dates,
                    timezone, predicted_all_met_prob, predicted_interval, calibration_source, per_task_predictions
                ) VALUES (
                    $1, TRUE, $2, now() - interval '45 days', $3::text[], 'UTC', 0.5,
                    '{"low": 0.4, "high": 0.6, "confidence": 0.9}'::jsonb, 'prior', '[]'::jsonb
                ), (
                    $4, FALSE, $2, now() - interval '45 days', $3::text[], 'UTC', 0.5,
                    '{"low": 0.4, "high": 0.6, "confidence": 0.9}'::jsonb, 'prior', '[]'::jsonb
                )
                ON CONFLICT (owner_id, forecast_local_date) DO NOTHING
                """,
                expired_gid,
                old_day,
                [old_day.isoformat()],
                user.lower(),
            )

        dry_pruned = await prune_expired_guests(retention_days=30, pool=pool, dry_run=True)
        assert dry_pruned >= 1
        real_pruned = await prune_expired_guests(retention_days=30, pool=pool, dry_run=False)
        assert real_pruned >= 1

        async with pool.acquire() as conn:
            guest_left = await conn.fetchval("SELECT COUNT(*) FROM rehearsals WHERE owner_id = $1", expired_gid)
            user_left = await conn.fetchval("SELECT COUNT(*) FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)", user)
            assert guest_left == 0
            assert user_left >= 1
    finally:
        async with pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM guest_migration_log WHERE guest_id = $1 OR user_id = $2",
                gid,
                user.lower(),
            )
            await conn.execute(
                "DELETE FROM rehearsals WHERE LOWER(owner_id) = ANY($1::text[])",
                [gid.lower(), expired_gid.lower(), user.lower()],
            )
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)
