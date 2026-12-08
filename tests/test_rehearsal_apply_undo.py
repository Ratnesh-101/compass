"""
API, transaction, ownership, staleness, rate-limit, and options-rules tests for
POST /api/rehearsal/apply, POST /api/rehearsal/undo, and POST /api/rehearsal/options (rules_text).
"""

from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone

import pytest
from httpx import AsyncClient

from backend.dependencies import _RATE_LIMIT_MAX_REQUESTS
from backend.memory import structured
from backend.memory.db import get_pool
from backend.routers.auth import create_session


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_session(user_id)}"}


def _next_saturday_iso() -> str:
    today = datetime.now(timezone.utc).date()
    days_ahead = (5 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (today + timedelta(days=days_ahead)).isoformat()


def _next_wednesday_iso() -> str:
    today = datetime.now(timezone.utc).date()
    days_ahead = (2 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (today + timedelta(days=days_ahead)).isoformat()


@pytest.mark.asyncio
@pytest.mark.route("POST /api/rehearsal/apply")
async def test_neg_post_rehearsal_apply_isolation(client: AsyncClient):
    """Enforces 401, 422 extra/constraint checks, cross-identity 404, and atomic rollback."""
    user_a = f"alice_app_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_app_{uuid.uuid4().hex[:6]}@example.com"

    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    later_due = (due_soon + timedelta(days=5)).isoformat()

    # Unauthenticated -> 401
    res_unauth = await client.post(
        "/api/rehearsal/apply",
        json={"edits": [{"type": "postpone_task", "task_id": 1, "new_due_date": later_due}]},
    )
    assert res_unauth.status_code == 401

    pool = await get_pool()
    created_ids: list[int] = []
    try:
        async with pool.acquire() as conn:
            t_a = await structured.create_task(
                conn, domain="code", title="Alice Protected Secret", due_date=due_soon,
                status="open", priority="medium", duration_minutes=60, user_id=user_a,
            )
            t_b = await structured.create_task(
                conn, domain="coursework", title="Bob Essay", due_date=due_soon,
                status="open", priority="medium", duration_minutes=60, user_id=user_b,
            )
            created_ids.extend([t_a["id"], t_b["id"]])

        # Extra spoofed user_id field -> 422
        res_spoof = await client.post(
            "/api/rehearsal/apply",
            json={
                "user_id": user_a,
                "edits": [{"type": "postpone_task", "task_id": t_b["id"], "new_due_date": later_due}],
            },
            headers=_auth(user_b),
        )
        assert res_spoof.status_code == 422

        # Cross-identity postpone on Alice's task -> 404, Alice's task untouched
        res_foreign = await client.post(
            "/api/rehearsal/apply",
            json={"edits": [{"type": "postpone_task", "task_id": t_a["id"], "new_due_date": later_due}]},
            headers=_auth(user_b),
        )
        assert res_foreign.status_code == 404

        # Mixed batch [Bob valid edit, Alice foreign edit] rolls back atomically -> Bob's task untouched
        res_mixed = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [
                    {"type": "postpone_task", "task_id": t_b["id"], "new_due_date": later_due},
                    {"type": "postpone_task", "task_id": t_a["id"], "new_due_date": later_due},
                ]
            },
            headers=_auth(user_b),
        )
        assert res_mixed.status_code == 404

        # Server re-validates edits against constraints (never trusts client)
        sat_iso = _next_saturday_iso()
        wed_iso = _next_wednesday_iso()

        # allow_postpone=False rejects postpone_task
        r1 = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [{"type": "postpone_task", "task_id": t_b["id"], "new_due_date": later_due}],
                "constraints": {"allow_postpone": False},
            },
            headers=_auth(user_b),
        )
        assert r1.status_code == 422

        # protected_task_ids rejects postpone_task on protected id
        r2 = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [{"type": "postpone_task", "task_id": t_b["id"], "new_due_date": later_due}],
                "constraints": {"protected_task_ids": [t_b["id"]]},
            },
            headers=_auth(user_b),
        )
        assert r2.status_code == 422

        # allow_weekends=False rejects add_weekend_day
        r3 = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [{"type": "add_weekend_day", "date": sat_iso, "start_time": "09:00", "end_time": "18:00"}],
                "constraints": {"allow_weekends": False},
            },
            headers=_auth(user_b),
        )
        assert r3.status_code == 422

        # latest_end_time='20:00' rejects evening block ending at 21:30
        r4 = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [{"type": "add_evening_block", "date": wed_iso, "start_time": "18:00", "end_time": "21:30"}],
                "constraints": {"latest_end_time": "20:00"},
            },
            headers=_auth(user_b),
        )
        assert r4.status_code == 422

        # Weekday masquerading as add_weekend_day -> 422
        r5 = await client.post(
            "/api/rehearsal/apply",
            json={
                "edits": [{"type": "add_weekend_day", "date": wed_iso, "start_time": "09:00", "end_time": "18:00"}],
                "constraints": {"allow_weekends": True},
            },
            headers=_auth(user_b),
        )
        assert r5.status_code == 422

        async with pool.acquire() as conn:
            row_a = await structured.get_task(conn, t_a["id"])
            row_b = await structured.get_task(conn, t_b["id"])
            assert row_a is not None and row_a["due_date"] == due_soon
            assert row_b is not None and row_b["due_date"] == due_soon
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = ANY($1::text[])", [user_a, user_b])
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
@pytest.mark.route("POST /api/rehearsal/undo")
async def test_neg_post_rehearsal_undo_isolation(client: AsyncClient):
    """Undo enforces 401, rejects foreign audit_log_id (403), and scopes default undo to caller."""
    user_a = f"alice_undo_{uuid.uuid4().hex[:6]}@example.com"
    user_b = f"bob_undo_{uuid.uuid4().hex[:6]}@example.com"
    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    later_due = (due_soon + timedelta(days=4)).isoformat()

    res_unauth = await client.post("/api/rehearsal/undo", json={})
    assert res_unauth.status_code == 401

    pool = await get_pool()
    created_ids: list[int] = []
    audit_ids: list[int] = []
    try:
        async with pool.acquire() as conn:
            t_a = await structured.create_task(
                conn, domain="code", title="Alice Task", due_date=due_soon,
                status="open", priority="low", duration_minutes=60, user_id=user_a,
            )
            created_ids.append(t_a["id"])

        res_apply = await client.post(
            "/api/rehearsal/apply",
            json={"edits": [{"type": "postpone_task", "task_id": t_a["id"], "new_due_date": later_due}]},
            headers=_auth(user_a),
        )
        assert res_apply.status_code == 200
        audit_id = res_apply.json()["audit_log_id"]
        audit_ids.append(audit_id)

        # Extra field rejected
        res_spoof = await client.post(
            "/api/rehearsal/undo",
            json={"audit_log_id": audit_id, "user_id": user_a},
            headers=_auth(user_b),
        )
        assert res_spoof.status_code == 422

        # User B targeting Alice's audit_log_id -> 403
        res_cross = await client.post(
            "/api/rehearsal/undo",
            json={"audit_log_id": audit_id},
            headers=_auth(user_b),
        )
        assert res_cross.status_code == 403

        # User B omitting audit_log_id -> 404 (never undoes Alice's record)
        res_empty = await client.post("/api/rehearsal/undo", json={}, headers=_auth(user_b))
        assert res_empty.status_code == 404

        async with pool.acquire() as conn:
            row_a = await structured.get_task(conn, t_a["id"])
            assert row_a is not None and row_a["due_date"].isoformat() == later_due
    finally:
        async with pool.acquire() as conn:
            if audit_ids:
                await conn.execute("DELETE FROM agent_audit_log WHERE id = ANY($1::int[])", audit_ids)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_apply_and_undo_roundtrip_tasks_and_preferences(client: AsyncClient):
    """Apply updates task due_date/due_at and scheduling_preferences atomically; undo restores both."""
    user = f"alice_rt_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    old_due_at = datetime.combine(due_soon, time(17, 0), tzinfo=timezone.utc)
    later_due = due_soon + timedelta(days=5)
    sat_iso = _next_saturday_iso()
    wed_iso = _next_wednesday_iso()

    pool = await get_pool()
    created_ids: list[int] = []
    audit_ids: list[int] = []
    try:
        async with pool.acquire() as conn:
            await structured.update_scheduling_preferences(
                conn, user_id=user, work_start_time="09:00:00", work_end_time="18:00:00",
                work_days=[1, 2, 3, 4, 5], buffer_minutes=15,
            )
            t = await structured.create_task(
                conn, domain="coursework", title="Problem Set 1", due_date=due_soon,
                due_at=old_due_at, status="open", priority="low", duration_minutes=90, user_id=user,
            )
            created_ids.append(t["id"])

        res_apply = await client.post(
            "/api/rehearsal/apply?tz=UTC",
            json={
                "option_id": "opt-1",
                "edits": [
                    {"type": "postpone_task", "task_id": t["id"], "new_due_date": later_due.isoformat()},
                    {"type": "add_evening_block", "date": wed_iso, "start_time": "18:00", "end_time": "21:00"},
                    {"type": "add_weekend_day", "date": sat_iso, "start_time": "09:00", "end_time": "18:00"},
                ],
                "constraints": {"latest_end_time": "22:00", "allow_weekends": True, "allow_postpone": True},
            },
            headers=headers,
        )
        assert res_apply.status_code == 200
        body = res_apply.json()
        assert body["status"] == "ok"
        assert body["applied_count"] == 3
        assert body["preferences_updated"] is True
        audit_id = body["audit_log_id"]
        audit_ids.append(audit_id)

        async with pool.acquire() as conn:
            t_after = await structured.get_task(conn, t["id"])
            prefs_after = await structured.get_scheduling_preferences(conn, user_id=user)
            assert t_after is not None and t_after["due_date"] == later_due
            assert t_after["due_at"] == datetime.combine(later_due, time(17, 0), tzinfo=timezone.utc)
            assert prefs_after["work_end_time"] == "21:00:00"
            assert 6 in prefs_after["work_days"]

        # Undo restores exact previous task due_date/due_at and preferences
        res_undo = await client.post("/api/rehearsal/undo", json={"audit_log_id": audit_id}, headers=headers)
        assert res_undo.status_code == 200
        assert res_undo.json()["restored_preferences"] is True
        assert t["id"] in res_undo.json()["restored_task_ids"]

        async with pool.acquire() as conn:
            t_restored = await structured.get_task(conn, t["id"])
            prefs_restored = await structured.get_scheduling_preferences(conn, user_id=user)
            audit_row = await conn.fetchrow("SELECT is_reverted, status FROM agent_audit_log WHERE id = $1", audit_id)
            assert t_restored is not None and t_restored["due_date"] == due_soon
            assert t_restored["due_at"] == old_due_at
            assert prefs_restored["work_end_time"] == "18:00:00"
            assert prefs_restored["work_days"] == [1, 2, 3, 4, 5]
            assert audit_row["is_reverted"] is True
            assert audit_row["status"] == "reverted"

        # Double-undo rejected (409)
        res_twice = await client.post("/api/rehearsal/undo", json={"audit_log_id": audit_id}, headers=headers)
        assert res_twice.status_code == 409
    finally:
        async with pool.acquire() as conn:
            if audit_ids:
                await conn.execute("DELETE FROM agent_audit_log WHERE id = ANY($1::int[])", audit_ids)
            await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = $1", user)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_undo_rejects_when_rows_changed_since_apply(client: AsyncClient):
    """Undo returns 409 and refuses to overwrite newer edits to tasks or preferences."""
    user = f"alice_stale_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    later_due = (due_soon + timedelta(days=3)).isoformat()
    sat_iso = _next_saturday_iso()

    pool = await get_pool()
    created_ids: list[int] = []
    audit_ids: list[int] = []
    try:
        async with pool.acquire() as conn:
            t = await structured.create_task(
                conn, domain="code", title="Mutable Task", due_date=due_soon,
                status="open", priority="low", duration_minutes=60, user_id=user,
            )
            created_ids.append(t["id"])

        # Case 1: task edited after apply -> undo blocked with 409
        r_app1 = await client.post(
            "/api/rehearsal/apply",
            json={"edits": [{"type": "postpone_task", "task_id": t["id"], "new_due_date": later_due}]},
            headers=headers,
        )
        assert r_app1.status_code == 200
        a1 = r_app1.json()["audit_log_id"]
        audit_ids.append(a1)

        r_patch = await client.patch(f"/api/tasks/{t['id']}", json={"title": "Edited Later"}, headers=headers)
        assert r_patch.status_code == 200

        r_undo1 = await client.post("/api/rehearsal/undo", json={"audit_log_id": a1}, headers=headers)
        assert r_undo1.status_code == 409

        # Case 2: preferences edited after apply -> undo blocked with 409
        r_app2 = await client.post(
            "/api/rehearsal/apply",
            json={"edits": [{"type": "add_weekend_day", "date": sat_iso, "start_time": "09:00", "end_time": "18:00"}]},
            headers=headers,
        )
        assert r_app2.status_code == 200
        a2 = r_app2.json()["audit_log_id"]
        audit_ids.append(a2)

        r_pref = await client.put(
            "/api/calendar/preferences",
            json={"work_end_time": "17:00:00"},
            headers=headers,
        )
        assert r_pref.status_code == 200

        r_undo2 = await client.post("/api/rehearsal/undo", json={"audit_log_id": a2}, headers=headers)
        assert r_undo2.status_code == 409
    finally:
        async with pool.acquire() as conn:
            if audit_ids:
                await conn.execute("DELETE FROM agent_audit_log WHERE id = ANY($1::int[])", audit_ids)
            await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = $1", user)
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_rehearsal_options_rules_text_and_apply_rate_limit(client: AsyncClient):
    """POST /options parses rules_text into chips/unparsed/question; /apply enforces rate_limit."""
    user = f"alice_rules_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    due_soon = (datetime.now(timezone.utc) + timedelta(days=1)).date()

    pool = await get_pool()
    created_ids: list[int] = []
    try:
        async with pool.acquire() as conn:
            t1 = await structured.create_task(
                conn, domain="coursework", title="History Essay", due_date=due_soon,
                status="open", priority="medium", duration_minutes=300, user_id=user,
            )
            t2 = await structured.create_task(
                conn, domain="coursework", title="English Essay", due_date=due_soon,
                status="open", priority="medium", duration_minutes=300, user_id=user,
            )
            created_ids.extend([t1["id"], t2["id"]])

        res = await client.post(
            "/api/rehearsal/options?tz=UTC",
            json={
                "runs": 20,
                "seed": 5,
                "rules_text": "stop by 21:00, no weekends, don't move the essay, custom unparsed rule",
            },
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()
        assert body["constraints"]["latest_end_time"] == "21:00"
        assert body["constraints"]["allow_weekends"] is False
        assert body["constraints"]["protected_task_ids"] == []
        assert body["question"] is not None
        assert "History Essay" in body["question"]
        assert body["unparsed_fragments"] == ["custom unparsed rule"]
        assert len(body["chips"]) >= 2

        # Rate limit enforcement on /apply
        probe_payload = {"edits": [{"type": "postpone_task", "task_id": 99999999, "new_due_date": "2026-12-20"}]}
        for _ in range(_RATE_LIMIT_MAX_REQUESTS):
            r = await client.post("/api/rehearsal/apply", json=probe_payload, headers=headers)
            assert r.status_code in (404, 429)
        r_limited = await client.post("/api/rehearsal/apply", json=probe_payload, headers=headers)
        assert r_limited.status_code == 429
    finally:
        async with pool.acquire() as conn:
            if created_ids:
                await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created_ids)


@pytest.mark.asyncio
async def test_generic_agent_undo_leaves_rehearsal_changes_alone():
    """The chat/agent undo cannot restore a rehearsal snapshot, so it must not claim to or mark it reverted."""
    from backend.agent_persistence import record_audit_log, undo_last_agent_action

    owner = f"gen_undo_{uuid.uuid4().hex[:8]}@example.com"
    pool = await get_pool()
    audit_id = await record_audit_log(
        pool=pool, tool="rehearsal_apply", args={"user_id": owner}, run_id=f"rehearsal_{uuid.uuid4().hex[:12]}",
        affected_table="tasks", previous_state={"tasks": []}, new_state={"tasks": []},
    )
    try:
        result = await undo_last_agent_action(pool, owner_id=owner)
        assert result["status"] == "error"
        assert "Rehearsal" in result["message"]
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT is_reverted FROM agent_audit_log WHERE id = $1", audit_id) is False
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM agent_audit_log WHERE id = $1", audit_id)
