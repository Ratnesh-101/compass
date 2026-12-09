"""
Guest-owned task data purge: DELETE /api/guest/data and expiry pruning remove a guest's tasks
(dependencies/events cascade), scheduling_preferences and agent_audit_log rows, and nothing else.
"""

from __future__ import annotations

import json
import uuid

import pytest
from httpx import AsyncClient

from backend.dependencies import generate_guest_token
from backend.memory import structured
from backend.memory.db import get_pool
from backend.memory.guest_purge import expired_guest_ids
from backend.routers.auth import create_session
from backend.services.budgets import prune_expired_guests


async def _seed_owner(conn, owner: str, *, days_ago: int = 0) -> dict:
    """Two dependent tasks (with a task_event), preferences and one audit row for ``owner``."""
    a = await structured.create_task(conn, domain="general", title=f"{owner} A", user_id=owner)
    b = await structured.create_task(conn, domain="general", title=f"{owner} B", user_id=owner)
    await structured.add_task_dependency(conn, b["id"], a["id"])
    await structured.update_task_status(conn, a["id"], "in_progress", owner_id=owner)
    await structured.update_scheduling_preferences(conn, user_id=owner, buffer_minutes=10)
    await conn.execute(
        "INSERT INTO agent_audit_log (tool, args, approved_by, created_at) VALUES ('create_task', $1::jsonb, 'user', now() - ($2 || ' days')::interval)",
        json.dumps({"user_id": owner}), str(days_ago),
    )
    if days_ago:
        await _age_tasks(conn, [a["id"], b["id"]], days_ago)
    return {"task_ids": [a["id"], b["id"]]}


async def _age_tasks(conn, task_ids: list[int], days_ago: int) -> None:
    """Backdate tasks; the update_tasks_modtime trigger is bypassed for this one statement."""
    async with conn.transaction():
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(
            "UPDATE tasks SET created_at = now() - ($2 || ' days')::interval, updated_at = now() - ($2 || ' days')::interval WHERE id = ANY($1::int[])",
            task_ids, str(days_ago),
        )


async def _counts(conn, owner: str) -> dict:
    return {
        "tasks": await conn.fetchval("SELECT COUNT(*) FROM tasks WHERE user_id = $1", owner),
        "deps": await conn.fetchval(
            "SELECT COUNT(*) FROM task_dependencies d JOIN tasks t ON t.id = d.task_id WHERE t.user_id = $1", owner),
        "events": await conn.fetchval(
            "SELECT COUNT(*) FROM task_events e JOIN tasks t ON t.id = e.task_id WHERE t.user_id = $1", owner),
        "prefs": await conn.fetchval("SELECT COUNT(*) FROM scheduling_preferences WHERE user_id = $1", owner),
        "audit": await conn.fetchval("SELECT COUNT(*) FROM agent_audit_log WHERE args->>'user_id' = $1", owner),
    }


async def _cleanup(conn, owners: list[str]) -> None:
    await conn.execute("DELETE FROM tasks WHERE user_id = ANY($1::text[])", owners)
    await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = ANY($1::text[])", owners)
    await conn.execute("DELETE FROM agent_audit_log WHERE args->>'user_id' = ANY($1::text[])", owners)
    await conn.execute("DELETE FROM guest_mint_log WHERE guest_id = ANY($1::text[])", owners)
    await conn.execute("DELETE FROM sessions WHERE user_id = ANY($1::text[])", owners)
    await conn.execute("DELETE FROM conversations WHERE user_id = ANY($1::text[]) OR guest_id = ANY($1::text[])", owners)


@pytest.mark.asyncio
async def test_explicit_delete_removes_guest_task_data_and_leaves_others(client: AsyncClient):
    gid, g_tok = generate_guest_token()
    other_gid, _ = generate_guest_token()
    user = f"keep_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            for owner in (gid, other_gid, user):
                await _seed_owner(conn, owner)
            assert await _counts(conn, gid) == {"tasks": 2, "deps": 1, "events": 1, "prefs": 1, "audit": 1}

        res = await client.delete("/api/guest/data", headers={"x-guest-token": g_tok})
        assert res.status_code == 200
        body = res.json()
        assert (body["deleted_tasks"], body["deleted_preferences"], body["deleted_audit_entries"]) == (2, 1, 1)

        async with pool.acquire() as conn:
            assert await _counts(conn, gid) == {"tasks": 0, "deps": 0, "events": 0, "prefs": 0, "audit": 0}
            for owner in (other_gid, user):
                assert await _counts(conn, owner) == {"tasks": 2, "deps": 1, "events": 1, "prefs": 1, "audit": 1}
    finally:
        async with pool.acquire() as conn:
            await _cleanup(conn, [gid, other_gid, user])


@pytest.mark.asyncio
async def test_signed_in_user_with_guest_cookie_keeps_own_rows(client: AsyncClient):
    gid, g_tok = generate_guest_token()
    user = f"signed_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            await _seed_owner(conn, gid)
            await _seed_owner(conn, user)
        res = await client.delete(
            "/api/guest/data", headers={"Authorization": f"Bearer {create_session(user)}", "x-guest-token": g_tok},
        )
        assert res.status_code == 200
        async with pool.acquire() as conn:
            assert await _counts(conn, user) == {"tasks": 2, "deps": 1, "events": 1, "prefs": 1, "audit": 1}
            assert (await _counts(conn, gid))["tasks"] == 0
    finally:
        async with pool.acquire() as conn:
            await _cleanup(conn, [gid, user])


@pytest.mark.asyncio
async def test_expiry_purges_only_inactive_expired_guests():
    inactive = str(uuid.uuid4())
    active = str(uuid.uuid4())
    uuid_account = str(uuid.uuid4())  # a signed-in account whose id looks like a guest UUID
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            for gid_, minted_days_ago in ((inactive, 45), (active, 31), (uuid_account, 45)):
                await conn.execute(
                    "INSERT INTO guest_mint_log (guest_id, client_ip, created_at) VALUES ($1, '127.0.0.1', now() - ($2 || ' days')::interval)",
                    gid_, str(minted_days_ago),
                )
            await _seed_owner(conn, inactive, days_ago=45)
            await _seed_owner(conn, active, days_ago=40)
            await conn.execute("UPDATE tasks SET updated_at = now() - interval '1 day' WHERE user_id = $1", active)
            await _seed_owner(conn, uuid_account, days_ago=45)
            await conn.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES ($1, $2, now() + interval '1 day')",
                uuid.uuid4().hex, uuid_account,
            )

        async with pool.acquire() as conn:
            expired = set(await expired_guest_ids(conn, 30))
        assert inactive in expired and active not in expired and uuid_account not in expired

        assert await prune_expired_guests(retention_days=30, pool=pool, dry_run=True) >= 4
        async with pool.acquire() as conn:
            assert (await _counts(conn, inactive))["tasks"] == 2  # dry run deletes nothing
        await prune_expired_guests(retention_days=30, pool=pool, dry_run=False)

        async with pool.acquire() as conn:
            assert await _counts(conn, inactive) == {"tasks": 0, "deps": 0, "events": 0, "prefs": 0, "audit": 0}
            assert (await _counts(conn, active))["tasks"] == 2
            assert await _counts(conn, uuid_account) == {"tasks": 2, "deps": 1, "events": 1, "prefs": 1, "audit": 1}
    finally:
        async with pool.acquire() as conn:
            await _cleanup(conn, [inactive, active, uuid_account])


@pytest.mark.asyncio
async def test_migrate_then_delete_keeps_migrated_data(client: AsyncClient):
    gid, g_tok = generate_guest_token()
    user = f"mig_{uuid.uuid4().hex[:6]}@example.com"
    user_auth = {"Authorization": f"Bearer {create_session(user)}"}
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            await _seed_owner(conn, gid)
            await _seed_owner(conn, user)
            await conn.execute(
                "INSERT INTO conversations (id, title, guest_id, user_id) VALUES ($1, 'Guest chat', $2, NULL)",
                str(uuid.uuid4()), gid,
            )
        mig = await client.post("/api/migration/import-all", headers={**user_auth, "x-guest-token": g_tok})
        assert mig.status_code == 200
        assert mig.json()["imported_conversations"] == 1

        res = await client.delete("/api/guest/data", headers={"x-guest-token": g_tok})
        assert res.status_code == 200
        async with pool.acquire() as conn:
            assert await conn.fetchval("SELECT COUNT(*) FROM conversations WHERE user_id = $1", user) == 1
            assert await _counts(conn, user) == {"tasks": 2, "deps": 1, "events": 1, "prefs": 1, "audit": 1}
            assert (await _counts(conn, gid))["tasks"] == 0
    finally:
        async with pool.acquire() as conn:
            await _cleanup(conn, [gid, user])


@pytest.mark.asyncio
async def test_non_guest_ids_never_match():
    from backend.memory.guest_purge import delete_guest_owned_rows, guest_id_aliases

    user = f"plain_{uuid.uuid4().hex[:6]}@example.com"
    pool = await get_pool()
    try:
        async with pool.acquire() as conn:
            await _seed_owner(conn, user)
            assert await delete_guest_owned_rows(conn, user) == {"deleted_tasks": 0, "deleted_preferences": 0, "deleted_audit_entries": 0}
            assert (await _counts(conn, user))["tasks"] == 2
        with pytest.raises(ValueError):
            guest_id_aliases("admin")
        gid = str(uuid.uuid4())
        assert guest_id_aliases(f"guest_{gid}") == [gid, f"guest_{gid}"]
    finally:
        async with pool.acquire() as conn:
            await _cleanup(conn, [user])
