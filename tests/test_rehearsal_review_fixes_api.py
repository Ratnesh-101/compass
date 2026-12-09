"""
DB/API regression tests for the Week Rehearsal review fixes.

C5 done tasks free their slot, C8 due fields on task events, S2 concurrency cap, S4 global model
cap, S5 scoped/bounded queries, S6 postpone check with only due_at, S8 guest-only retention pruning.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from httpx import AsyncClient

from backend.memory import structured
from backend.memory.db import get_pool
from backend.memory.rehearsals import resolve_pending_rehearsals
from backend.memory.rehearsals_guest import prune_expired_guest_rehearsals
from backend.memory.task_events import list_task_events
from backend.routers import rehearsal as rehearsal_router
from backend.routers.auth import create_session


def _auth(user_id: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_session(user_id)}"}


@pytest.mark.asyncio
async def test_done_scheduled_task_does_not_block_free_time(client: AsyncClient):
    user = f"c5_{uuid.uuid4().hex[:6]}@example.com"
    headers = _auth(user)
    pool = await get_pool()
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).date()
    created: list[int] = []
    try:
        async with pool.acquire() as conn:
            await structured.update_scheduling_preferences(
                conn, user_id=user, work_start_time="09:00:00", work_end_time="10:00:00",
                work_days=[1, 2, 3, 4, 5, 6, 7], buffer_minutes=15,
            )
            t_open = await structured.create_task(
                conn, domain="general", title="Open", due_date=tomorrow + timedelta(days=2),
                status="open", duration_minutes=30, user_id=user,
            )
            created.append(t_open["id"])
        before = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 5}, headers=headers)
        assert before.status_code == 200

        async with pool.acquire() as conn:
            t_done = await structured.create_task(
                conn, domain="general", title="Finished early", status="done", duration_minutes=60, user_id=user,
                scheduled_start=datetime.combine(tomorrow, time(9, 0), tzinfo=timezone.utc),
                scheduled_end=datetime.combine(tomorrow, time(10, 0), tzinfo=timezone.utc),
            )
            created.append(t_done["id"])
        after = await client.post("/api/rehearsal/run?tz=UTC", json={"runs": 5}, headers=headers)
        assert after.status_code == 200
        assert after.json()["free_windows_count"] == before.json()["free_windows_count"]
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = $1", user)
            await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created)
            await conn.execute("DELETE FROM rehearsals WHERE LOWER(owner_id) = LOWER($1)", user)


@pytest.mark.asyncio
async def test_huge_integer_seed_is_rejected(client: AsyncClient):
    headers = _auth(f"seed_{uuid.uuid4().hex[:6]}@example.com")
    res = await client.post("/api/rehearsal/run", json={"runs": 5, "seed": 10**40}, headers=headers)
    assert res.status_code == 422


@pytest.mark.asyncio
async def test_concurrency_cap_returns_429_and_releases_slots():
    slots = rehearsal_router._REHEARSAL_SLOTS
    held = 0
    try:
        for _ in range(rehearsal_router.MAX_CONCURRENT_REHEARSALS):
            assert slots.acquire(blocking=False)
            held += 1
        with pytest.raises(HTTPException) as exc:
            await rehearsal_router._run_bounded(lambda: "never runs")
        assert exc.value.status_code == 429
        assert exc.value.headers["Retry-After"] == "5"
    finally:
        for _ in range(held):
            slots.release()
    # Slots come back after work finishes, including when it raises.
    assert await rehearsal_router._run_bounded(lambda x: x * 2, 21) == 42
    with pytest.raises(ZeroDivisionError):
        await rehearsal_router._run_bounded(lambda: 1 / 0)
    for _ in range(rehearsal_router.MAX_CONCURRENT_REHEARSALS):
        assert slots.acquire(blocking=False)
    for _ in range(rehearsal_router.MAX_CONCURRENT_REHEARSALS):
        slots.release()


@pytest.mark.asyncio
async def test_rules_llm_respects_global_daily_model_cap(monkeypatch):
    from backend.config import get_settings
    from backend.services.rehearsal_director import parse_rules_with_director
    from backend.services.rehearsal_director_llm import global_model_cap_reached

    settings = get_settings()
    monkeypatch.setattr(settings, "NEBIUS_API_KEY", "valid-test-key-12345")
    monkeypatch.setattr(settings, "GLOBAL_DAILY_MODEL_CALL_CAP", 0)
    assert await global_model_cap_reached() is True

    client = MagicMock()
    client.with_options.return_value = client
    client.chat.completions.create = AsyncMock()
    with patch("backend.router.get_openai_client", return_value=client):
        res = await parse_rules_with_director(
            "no weekends, keep energy for Friday", [{"id": 1, "title": "Essay"}], identity_id=f"cap_{uuid.uuid4().hex[:6]}",
        )
    client.chat.completions.create.assert_not_called()
    assert res.llm_used is False
    assert res.constraints.allow_weekends is False

    monkeypatch.setattr(settings, "GLOBAL_DAILY_MODEL_CALL_CAP", 10**9)
    assert await global_model_cap_reached() is False


@pytest.mark.asyncio
async def test_dependency_query_is_scoped_and_task_events_carry_due_fields():
    user = f"s5_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    created: list[int] = []
    try:
        async with pool.acquire() as conn:
            a = await structured.create_task(conn, domain="general", title="A", user_id=user)
            b = await structured.create_task(conn, domain="general", title="B", user_id=user)
            c = await structured.create_task(conn, domain="general", title="C", user_id=user,
                                             due_date=date(2026, 11, 18))
            created.extend([a["id"], b["id"], c["id"]])
            await structured.add_task_dependency(conn, b["id"], a["id"])
            await structured.add_task_dependency(conn, c["id"], a["id"])

            assert await structured.get_dependencies_for_tasks(conn, [b["id"]]) == {b["id"]: [a["id"]]}
            assert await structured.get_dependencies_for_tasks(conn, []) == {}

            await structured.update_task_status(conn, c["id"], "done", owner_id=user)
            events = await list_task_events(conn, user)
            done = [e for e in events if e["task_id"] == c["id"] and e["new_status"] == "done"]
            assert done and done[0]["due_date"] == date(2026, 11, 18) and "due_at" in done[0]
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created)


@pytest.mark.asyncio
async def test_resolve_pending_rehearsals_is_bounded_per_pass():
    owner = f"bound_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            for days_ago in (3, 2):
                d = date.today() - timedelta(days=days_ago)
                await conn.execute(
                    """
                    INSERT INTO rehearsals (owner_id, is_guest, forecast_local_date, horizon_dates, timezone,
                                            predicted_all_met_prob, per_task_predictions)
                    VALUES ($1, FALSE, $2, $3::text[], 'UTC', 0.5, '[]'::jsonb)
                    """,
                    owner, d, [d.isoformat()],
                )
            res = await resolve_pending_rehearsals(conn, owner_id=owner, limit=1)
            assert res["checked"] == 1
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM rehearsals WHERE owner_id = $1", owner)


@pytest.mark.asyncio
async def test_postpone_requires_later_date_when_only_due_at_is_set(client: AsyncClient):
    user = f"s6_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    due_at = datetime.combine(date.today() + timedelta(days=5), time(17, 0), tzinfo=timezone.utc)
    created: list[int] = []
    try:
        async with pool.acquire() as conn:
            t = await structured.create_task(conn, domain="general", title="Due at only", status="open",
                                             priority="low", due_at=due_at, user_id=user)
            created.append(t["id"])
            await conn.execute("UPDATE tasks SET due_date = NULL WHERE id = $1", t["id"])
        earlier = (date.today() + timedelta(days=1)).isoformat()
        res = await client.post(
            "/api/rehearsal/apply?tz=UTC",
            json={"option_id": "opt-1", "edits": [{"type": "postpone_task", "task_id": t["id"], "new_due_date": earlier}],
                  "constraints": {"allow_postpone": True}},
            headers=_auth(user),
        )
        assert res.status_code == 422
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT due_date, due_at FROM tasks WHERE id = $1", t["id"])
        assert row["due_date"] is None and row["due_at"] == due_at
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM tasks WHERE id = ANY($1::int[])", created)


@pytest.mark.asyncio
async def test_retention_pruning_deletes_only_rows_flagged_as_guest():
    pool = await get_pool()
    guest_owner = str(uuid.uuid4())
    uuid_user = str(uuid.uuid4())  # an authenticated account whose id happens to look like a UUID
    old_day = date.today() - timedelta(days=45)
    try:
        async with pool.acquire() as conn:
            for owner, is_guest in ((guest_owner, True), (uuid_user, False)):
                await conn.execute(
                    """
                    INSERT INTO rehearsals (owner_id, is_guest, forecast_local_date, created_at, horizon_dates, timezone,
                                            predicted_all_met_prob, per_task_predictions)
                    VALUES ($1, $2, $3, now() - interval '45 days', $4::text[], 'UTC', 0.5, '[]'::jsonb)
                    """,
                    owner, is_guest, old_day, [old_day.isoformat()],
                )
            assert await prune_expired_guest_rehearsals(conn, retention_days=30) >= 1
            assert await conn.fetchval("SELECT COUNT(*) FROM rehearsals WHERE owner_id = $1", guest_owner) == 0
            assert await conn.fetchval("SELECT COUNT(*) FROM rehearsals WHERE owner_id = $1", uuid_user) == 1
    finally:
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM rehearsals WHERE owner_id = ANY($1::text[])", [guest_owner, uuid_user])
