"""
API & cross-identity isolation tests for POST /api/rehearsal/run.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient

from backend.dependencies import generate_guest_token
from backend.memory import structured
from backend.memory.db import get_pool
from backend.routers.auth import create_session
from backend.services.rehearsal_sim import MAX_REHEARSAL_TASKS


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_session(user_id)}"}


@pytest.mark.asyncio
@pytest.mark.route("POST /api/rehearsal/run")
async def test_neg_post_rehearsal_run_isolation(client: AsyncClient):
    """Caller sees only own tasks; unauth gets 401; body user_id is rejected; victim data untouched."""
    user_a = f"alice_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_{uuid.uuid4().hex[:6]}@example.com"

    # Unauthenticated request returns 401
    res_unauth = await client.post("/api/rehearsal/run", json={"runs": 20})
    assert res_unauth.status_code == 401

    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=2)).date()

    try:
        async with pool.acquire() as conn:
            t_a = await structured.create_task(
                conn,
                domain="code",
                title="Alice Secret Prototype",
                due_date=due_soon,
                status="open",
                priority="high",
                duration_minutes=60,
                user_id=user_a,
            )
            t_b = await structured.create_task(
                conn,
                domain="coursework",
                title="Bob Own Homework",
                due_date=due_soon,
                status="in_progress",
                priority="medium",
                duration_minutes=45,
                user_id=user_b,
            )
            created_ids.extend([t_a["id"], t_b["id"]])

        # User B runs rehearsal: receives ONLY Bob's task, never Alice's
        res_b = await client.post("/api/rehearsal/run", json={"runs": 25, "seed": 7}, headers=_auth(user_b))
        assert res_b.status_code == 200
        data_b = res_b.json()
        task_ids_b = {item["task_id"] for item in data_b["per_task_miss_probability"]}
        titles_b = {item["title"] for item in data_b["per_task_miss_probability"]}
        assert t_b["id"] in task_ids_b
        assert t_a["id"] not in task_ids_b
        assert "Alice Secret Prototype" not in titles_b

        # Body never accepts a user_id field (422)
        res_spoof = await client.post(
            "/api/rehearsal/run",
            json={"runs": 20, "user_id": user_a},
            headers=_auth(user_b),
        )
        assert res_spoof.status_code == 422

        # Fresh guest session sees 0 tasks and never leaks Alice's or Bob's tasks
        _, guest_tok = generate_guest_token()
        res_guest = await client.post(
            "/api/rehearsal/run",
            json={"runs": 15},
            headers={"x-guest-token": guest_tok},
        )
        assert res_guest.status_code == 200
        guest_data = res_guest.json()
        assert guest_data["considered_tasks"] == 0
        assert guest_data["per_task_miss_probability"] == []

        # Read-only verification: Alice's task remains untouched
        async with pool.acquire() as conn:
            alice_task = await structured.get_task(conn, t_a["id"])
            assert alice_task is not None
            assert alice_task["status"] == "open"
            assert alice_task["scheduled_start"] is None
            assert alice_task["scheduled_end"] is None
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_run_bounds_and_task_truncation(client: AsyncClient):
    """Rejects runs > 500 or < 1, and truncates > MAX_REHEARSAL_TASKS with explicit metadata."""
    user = f"alice_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)

    res_too_many = await client.post("/api/rehearsal/run", json={"runs": 501}, headers=headers)
    assert res_too_many.status_code == 422

    res_too_few = await client.post("/api/rehearsal/run", json={"runs": 0}, headers=headers)
    assert res_too_few.status_code == 422

    pool = await get_pool()
    created_ids: list[int] = []
    total_to_create = MAX_REHEARSAL_TASKS + 5
    due_soon = (datetime.now(timezone.utc) + timedelta(days=4)).date()

    try:
        async with pool.acquire() as conn:
            for i in range(total_to_create):
                t = await structured.create_task(
                    conn,
                    domain="general",
                    title=f"Bounded Task {i}",
                    due_date=due_soon,
                    status="open",
                    priority="medium",
                    duration_minutes=30,
                    user_id=user,
                )
                created_ids.append(t["id"])

        res = await client.post("/api/rehearsal/run", json={"runs": 10, "seed": 11}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["total_open_tasks"] == total_to_create
        assert body["considered_tasks"] == MAX_REHEARSAL_TASKS
        assert body["tasks_truncated"] is True
        assert body["truncation_note"]
        assert body["runs"] == 10
        assert body["is_prior_based"] is True
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_uses_preferences_and_excludes_inactive_or_deleted_tasks(client: AsyncClient):
    """Includes open/in_progress tasks, excludes done/deleted, and honors saved preferences without Google."""
    user = f"alice_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    pool = await get_pool()
    created_ids: list[int] = []
    due_week = (datetime.now(timezone.utc) + timedelta(days=6)).date()

    try:
        async with pool.acquire() as conn:
            await structured.update_scheduling_preferences(
                conn,
                user_id=user,
                work_start_time="10:00:00",
                work_end_time="21:00:00",
                work_days=[1, 2, 3, 4, 5, 6, 7],
                buffer_minutes=15,
            )
            t_active = await structured.create_task(
                conn,
                domain="hackathon",
                title="Active Sprint Task",
                due_date=due_week,
                status="in_progress",
                priority="high",
                duration_minutes=60,
                user_id=user,
            )
            t_done = await structured.create_task(
                conn,
                domain="code",
                title="Finished Task",
                due_date=due_week,
                status="done",
                priority="high",
                duration_minutes=60,
                user_id=user,
            )
            t_deleted = await structured.create_task(
                conn,
                domain="code",
                title="Deleted Task",
                due_date=due_week,
                status="open",
                priority="high",
                duration_minutes=60,
                user_id=user,
            )
            created_ids.extend([t_active["id"], t_done["id"], t_deleted["id"]])
            await conn.execute("UPDATE tasks SET deleted_at = now() WHERE id = $1", t_deleted["id"])

        res = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 20, "seed": 3}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["considered_tasks"] == 1
        assert body["per_task_miss_probability"][0]["task_id"] == t_active["id"]
        assert body["preferences_used"]["work_days"] == [1, 2, 3, 4, 5, 6, 7]
        assert body["preferences_used"]["work_end_time"] == "21:00:00"
        assert body["calendar_warning"] is None
        assert body["calibration"]["source"] == "prior"
        assert body["calibration"]["events"] == 0
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = $1", user)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_calibration_history_and_cross_user_isolation(client: AsyncClient):
    """Caller's >=15 task_events calibrate priors; another user's events never leak into caller."""
    alice = f"alice_cal_{uuid.uuid4().hex[:6]}@example.com"
    bob = f"bob_cal_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=3)).date()

    try:
        async with pool.acquire() as conn:
            # Create 16 events for Alice (via 16 tasks pushed to overdue) + 1 open task to rehearse
            for i in range(16):
                t = await structured.create_task(
                    conn,
                    domain="code",
                    title=f"Alice Past {i}",
                    due_date=due_soon,
                    status="open",
                    priority="medium",
                    duration_minutes=60,
                    user_id=alice,
                )
                created_ids.append(t["id"])
                await structured.update_task_status(conn, t["id"], "overdue", owner_id=alice)

            t_alice_open = await structured.create_task(
                conn,
                domain="code",
                title="Alice Active",
                due_date=due_soon,
                status="open",
                priority="high",
                duration_minutes=90,
                user_id=alice,
            )
            t_bob_open = await structured.create_task(
                conn,
                domain="code",
                title="Bob Active",
                due_date=due_soon,
                status="open",
                priority="high",
                duration_minutes=90,
                user_id=bob,
            )
            created_ids.extend([t_alice_open["id"], t_bob_open["id"]])

        # Alice has 16 events -> history-calibrated
        res_alice = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 20, "seed": 5}, headers=_auth(alice))
        assert res_alice.status_code == 200
        body_a = res_alice.json()
        assert body_a["is_prior_based"] is False
        assert body_a["calibration_source"] == "history"
        assert body_a["calibration"]["source"] == "history"
        assert body_a["calibration"]["events"] == 16
        assert body_a["calibration"]["per_domain"]["code"]["n"] == 16
        assert body_a["calibration"]["per_domain"]["code"]["slips"] == 16

        # Bob has 0 events -> Alice's 16 events MUST NOT affect Bob
        res_bob = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 20, "seed": 5}, headers=_auth(bob))
        assert res_bob.status_code == 200
        body_b = res_bob.json()
        assert body_b["is_prior_based"] is True
        assert body_b["calibration_source"] == "prior"
        assert body_b["calibration"]["source"] == "prior"
        assert body_b["calibration"]["events"] == 0
        assert body_b["calibration"]["per_domain"]["code"]["n"] == 0
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
@pytest.mark.route("POST /api/rehearsal/options")
async def test_neg_post_rehearsal_options_isolation(client: AsyncClient):
    """Options route enforces auth, ignores foreign protected_task_ids, rejects extra fields, and stays read-only."""
    user_a = f"alice_opt_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_opt_{uuid.uuid4().hex[:6]}@example.com"

    res_unauth = await client.post("/api/rehearsal/options", json={"runs": 20})
    assert res_unauth.status_code == 401

    pool = await get_pool()
    created_ids: list[int] = []
    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()

    try:
        async with pool.acquire() as conn:
            t_a = await structured.create_task(
                conn, domain="code", title="Alice Protected Secret", due_date=due_soon,
                status="open", priority="medium", duration_minutes=180, user_id=user_a,
            )
            t_b1 = await structured.create_task(
                conn, domain="coursework", title="Bob Heavy Essay", due_date=due_soon,
                status="open", priority="medium", duration_minutes=420, user_id=user_b,
            )
            t_b2 = await structured.create_task(
                conn, domain="code", title="Bob Secondary Task", due_date=due_soon,
                status="in_progress", priority="low", duration_minutes=420, user_id=user_b,
            )
            created_ids.extend([t_a["id"], t_b1["id"], t_b2["id"]])

        # Foreign protected_task_ids (Alice's task id) are silently ignored; only Bob's own id is kept
        res_b = await client.post(
            "/api/rehearsal/options?tz=UTC",
            json={
                "runs": 25,
                "seed": 7,
                "constraints": {
                    "latest_end_time": "21:00",
                    "protected_task_ids": [t_a["id"], t_b1["id"]],
                    "allow_weekends": True,
                    "allow_postpone": True,
                },
            },
            headers=_auth(user_b),
        )
        assert res_b.status_code == 200
        data_b = res_b.json()
        assert data_b["constraints"]["protected_task_ids"] == [t_b1["id"]]
        assert t_a["id"] not in data_b["constraints"]["protected_task_ids"]
        baseline_ids = {item["task_id"] for item in data_b["baseline"]["per_task_miss_probability"]}
        assert t_a["id"] not in baseline_ids
        assert {t_b1["id"], t_b2["id"]} <= baseline_ids
        all_moved = {e.get("task_id") for opt in data_b["options"] for e in opt["edits"] if e["type"] == "postpone_task"}
        assert t_b1["id"] not in all_moved
        assert t_a["id"] not in all_moved

        # Extra fields on root body or constraints are forbidden (422)
        res_spoof = await client.post(
            "/api/rehearsal/options",
            json={"runs": 20, "user_id": user_a},
            headers=_auth(user_b),
        )
        assert res_spoof.status_code == 422

        res_bad_constraint = await client.post(
            "/api/rehearsal/options",
            json={"runs": 20, "constraints": {"latest_end_time": "25:99"}},
            headers=_auth(user_b),
        )
        assert res_bad_constraint.status_code == 422

        res_extra_constraint = await client.post(
            "/api/rehearsal/options",
            json={"runs": 20, "constraints": {"owner": user_a}},
            headers=_auth(user_b),
        )
        assert res_extra_constraint.status_code == 422

        # Fresh guest session sees 0 tasks and never leaks Alice's or Bob's tasks
        _, guest_tok = generate_guest_token()
        res_guest = await client.post(
            "/api/rehearsal/options",
            json={"runs": 15},
            headers={"x-guest-token": guest_tok},
        )
        assert res_guest.status_code == 200
        guest_data = res_guest.json()
        assert guest_data["considered_tasks"] == 0
        assert guest_data["is_safe"] is True
        assert guest_data["options"] == []

        # Read-only check: Alice's and Bob's tasks are untouched in DB
        async with pool.acquire() as conn:
            alice_row = await structured.get_task(conn, t_a["id"])
            bob_row = await structured.get_task(conn, t_b1["id"])
            assert alice_row is not None and alice_row["due_date"] == due_soon and alice_row["scheduled_start"] is None
            assert bob_row is not None and bob_row["due_date"] == due_soon and bob_row["scheduled_start"] is None
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)
