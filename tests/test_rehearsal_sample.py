"""
API, isolation, idempotency, demo-lifecycle, and rate-limit tests for POST /api/rehearsal/sample.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient

from backend.dependencies import _RATE_LIMIT_MAX_REQUESTS, generate_guest_token
from backend.memory import structured
from backend.memory.db import get_pool
from backend.routers.auth import create_session
from backend.services.rehearsal_sample import SAMPLE_URL_PREFIX


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_session(user_id)}"}


@pytest.mark.asyncio
@pytest.mark.route("POST /api/rehearsal/sample")
async def test_neg_post_rehearsal_sample_isolation(client: AsyncClient):
    """Sample week enforces 401, 422 extra fields, strict owner scoping, and demo clear isolation."""
    user_a = f"alice_sample_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_sample_{uuid.uuid4().hex[:6]}@example.com"

    # Unauthenticated -> 401
    res_unauth = await client.post("/api/rehearsal/sample")
    assert res_unauth.status_code == 401

    # Extra spoofed user_id field -> 422
    res_spoof = await client.post(
        "/api/rehearsal/sample",
        json={"user_id": user_a},
        headers=_auth(user_b),
    )
    assert res_spoof.status_code == 422

    pool = await get_pool()
    try:
        # User A loads a sample week -> 6 demo-labelled tasks with dependencies for User A only
        res_a = await client.post("/api/rehearsal/sample?tz=UTC", headers=_auth(user_a))
        assert res_a.status_code == 200
        body_a = res_a.json()
        assert body_a["created"] is True
        assert body_a["tasks_created"] == 6
        assert body_a["dependencies_created"] == 4
        assert len(body_a["task_ids"]) == 6

        # User B still sees 0 tasks in Rehearsal (even with include_demo=True) and can load their own sample
        res_run_b_empty = await client.post(
            "/api/rehearsal/run?tz=UTC",
            json={"runs": 20, "include_demo": True},
            headers=_auth(user_b),
        )
        assert res_run_b_empty.status_code == 200
        assert res_run_b_empty.json()["considered_tasks"] == 0

        res_b = await client.post("/api/rehearsal/sample?tz=UTC", headers=_auth(user_b))
        assert res_b.status_code == 200
        assert res_b.json()["tasks_created"] == 6

        # User A's demo status is active; rehearsal with include_demo=False excludes them, include_demo=True includes them and hits a break day
        status_a = await client.get("/api/demo/status", headers=_auth(user_a))
        assert status_a.status_code == 200
        assert status_a.json()["active"] is True
        assert status_a.json()["task_count"] == 6

        res_no_demo = await client.post(
            "/api/rehearsal/run?tz=UTC",
            json={"runs": 40, "seed": 42, "include_demo": False},
            headers=_auth(user_a),
        )
        assert res_no_demo.status_code == 200
        assert res_no_demo.json()["considered_tasks"] == 0

        res_with_demo = await client.post(
            "/api/rehearsal/run?tz=UTC",
            json={"runs": 60, "seed": 42, "include_demo": True},
            headers=_auth(user_a),
        )
        assert res_with_demo.status_code == 200
        sim_a = res_with_demo.json()
        assert sim_a["considered_tasks"] == 6
        assert sim_a["most_likely_break_day"] is not None
        assert sim_a["all_deadlines_met_probability"] < 1.0

        # Clearing demo data for User A removes User A's sample tasks while leaving User B's untouched
        res_clear_a = await client.post("/api/demo/clear", headers=_auth(user_a))
        assert res_clear_a.status_code == 200
        assert res_clear_a.json()["deleted_count"] == 6

        status_a_after = await client.get("/api/demo/status", headers=_auth(user_a))
        assert status_a_after.json()["active"] is False

        status_b_after = await client.get("/api/demo/status", headers=_auth(user_b))
        assert status_b_after.json()["active"] is True
        assert status_b_after.json()["task_count"] == 6
    finally:
        async with pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM task_dependencies WHERE task_id IN (SELECT id FROM tasks WHERE LOWER(user_id) = ANY($1::text[]))",
                [user_a.lower(), user_b.lower()],
            )
            await conn.execute(
                "DELETE FROM rehearsals WHERE LOWER(owner_id) = ANY($1::text[])",
                [user_a.lower(), user_b.lower()],
            )
            await conn.execute(
                "DELETE FROM tasks WHERE LOWER(user_id) = ANY($1::text[])",
                [user_a.lower(), user_b.lower()],
            )


@pytest.mark.asyncio
async def test_rehearsal_sample_idempotent_and_refuses_when_open_tasks_exist(client: AsyncClient):
    """Sample endpoint is idempotent on repeat calls and refuses (409) if caller already has open tasks."""
    _, guest_tok = generate_guest_token()
    guest_headers = {"x-guest-token": guest_tok}
    user_with_task = f"alice_existing_{uuid.uuid4().hex[:6]}@example.com"

    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=2)).date()

    try:
        # 1. Fresh guest loads sample week -> 6 tasks created
        r1 = await client.post("/api/rehearsal/sample?tz=UTC", headers=guest_headers)
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["created"] is True
        assert b1["tasks_created"] == 6
        created_ids.extend(b1["task_ids"])

        # 2. Second call is idempotent -> 200, 0 new tasks created
        r2 = await client.post("/api/rehearsal/sample?tz=UTC", headers=guest_headers)
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["created"] is False
        assert b2["already_present"] is True
        assert b2["tasks_created"] == 0
        assert b2["task_ids"] == b1["task_ids"]

        async with pool.acquire() as conn:
            guest_rows = await conn.fetch(
                "SELECT id, trusted_event_url FROM tasks WHERE id = ANY($1::int[]) AND deleted_at IS NULL",
                b1["task_ids"],
            )
            assert len(guest_rows) == 6
            assert all(str(r["trusted_event_url"] or "").startswith(SAMPLE_URL_PREFIX) for r in guest_rows)

            # 3. User with an existing real open task -> 409 and zero sample tasks added
            t_real = await structured.create_task(
                conn,
                domain="code",
                title="Existing User Task",
                due_date=due_soon,
                status="open",
                priority="high",
                duration_minutes=60,
                user_id=user_with_task,
            )
            created_ids.append(t_real["id"])

        r_refused = await client.post("/api/rehearsal/sample?tz=UTC", headers=_auth(user_with_task))
        assert r_refused.status_code == 409

        async with pool.acquire() as conn:
            user_rows = await conn.fetch(
                "SELECT id FROM tasks WHERE LOWER(user_id) = LOWER($1) AND deleted_at IS NULL",
                user_with_task,
            )
            assert [int(r["id"]) for r in user_rows] == [t_real["id"]]
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute(
                    "DELETE FROM task_dependencies WHERE task_id = ANY($1::int[]) OR depends_on_task_id = ANY($1::int[])",
                    created_ids,
                )
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_sample_rate_limited(client: AsyncClient):
    """POST /api/rehearsal/sample enforces rate_limit (429 after burst cap)."""
    user = f"alice_rl_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    pool = await get_pool()
    try:
        for _ in range(_RATE_LIMIT_MAX_REQUESTS):
            res = await client.post("/api/rehearsal/sample?tz=UTC", headers=headers)
            assert res.status_code in (200, 429)
        res_limited = await client.post("/api/rehearsal/sample?tz=UTC", headers=headers)
        assert res_limited.status_code == 429
    finally:
        async with pool.acquire() as conn:
            await conn.execute(
                "DELETE FROM task_dependencies WHERE task_id IN (SELECT id FROM tasks WHERE LOWER(user_id) = LOWER($1))",
                user,
            )
            await conn.execute("DELETE FROM tasks WHERE LOWER(user_id) = LOWER($1)", user)


def test_sample_week_is_at_risk_but_not_hopeless():
    """The demo sample must neither always fail nor always succeed on default working hours."""
    from datetime import datetime, timedelta, timezone

    from backend.services import rehearsal_sample as rs
    from backend.services.rehearsal_sim import run_rehearsal_simulation
    from backend.services.scheduler import get_available_windows

    prefs = {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "work_days": [1, 2, 3, 4, 5], "buffer_minutes": 15}
    now = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
    specs = rs._build_sample_specs(rs._choose_sample_schedule_dates(now_utc=now, tz_name="Asia/Kolkata", prefs=prefs))
    ids = {s["key"]: i + 1 for i, s in enumerate(specs)}
    tasks = [{**s, "id": ids[s["key"]]} for s in specs]
    deps = {ids[s["key"]]: [ids[k] for k in s["depends_on"]] for s in specs if s["depends_on"]}
    windows = get_available_windows([], now, now + timedelta(days=7), tz_name="Asia/Kolkata")
    result = run_rehearsal_simulation(tasks, windows, dependencies=deps, now=now, tz_name="Asia/Kolkata", runs=200, seed=42)
    assert 0.1 <= result["all_deadlines_met_probability"] <= 0.9
