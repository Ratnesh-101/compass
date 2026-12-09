"""
Compass — Database Trigger & Ownership Tests for task_events.

Covers:
  - Status transitions via structured helpers
  - scheduled_start transitions (set, push-back, clear)
  - Soft delete and restore via chat_pending helpers
  - No-op and unrelated-column updates produce zero event rows
  - Raw-SQL overdue flagging in backend.jobs.consolidate.flag_overdue_tasks
  - Idempotent re-application of TASK_EVENTS_SQL / ensure_task_events
  - Cascade deletion of task_events when parent task is hard-deleted
  - Owner scoping, since filtering, and guest-to-account migration via tasks join
"""

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.jobs.consolidate import flag_overdue_tasks
from backend.memory.chat_pending import soft_delete_tasks, undo_soft_deleted_tasks
from backend.memory.db import get_pool
from backend.memory.structured import (
    create_task,
    update_task,
    update_task_status,
)
from backend.memory.task_events import (
    TASK_EVENTS_SQL,
    ensure_task_events,
    list_task_events,
)


def _owner(prefix: str) -> str:
    return f"test_te_{prefix}_{uuid.uuid4().hex[:10]}"


@pytest.mark.asyncio
async def test_task_events_logs_status_change():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("status")

    async with pool.acquire() as conn:
        try:
            task = await create_task(conn, "code", "Implement trigger", status="open", user_id=owner)
            assert await list_task_events(conn, owner) == []

            await update_task(conn, task["id"], owner_id=owner, status="in_progress")
            await update_task_status(conn, task["id"], "done", owner_id=owner)

            events = await list_task_events(conn, owner)
            assert len(events) == 2

            assert events[0]["task_id"] == task["id"]
            assert events[0]["domain"] == "code"
            assert events[0]["old_status"] == "open"
            assert events[0]["new_status"] == "in_progress"
            assert events[0]["old_scheduled_start"] is None
            assert events[0]["new_scheduled_start"] is None
            assert events[0]["old_deleted_at"] is None
            assert events[0]["new_deleted_at"] is None
            assert events[0]["created_at"] is not None

            assert events[1]["task_id"] == task["id"]
            assert events[1]["old_status"] == "in_progress"
            assert events[1]["new_status"] == "done"
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_logs_scheduled_start_change():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("sched")
    t1 = datetime(2026, 12, 15, 14, 0, tzinfo=timezone.utc)
    t2 = t1 + timedelta(hours=3)

    async with pool.acquire() as conn:
        try:
            task = await create_task(conn, "coursework", "Lab writeup", user_id=owner)

            await update_task(conn, task["id"], owner_id=owner, scheduled_start=t1)
            await update_task(conn, task["id"], owner_id=owner, scheduled_start=t2)
            await update_task(conn, task["id"], owner_id=owner, scheduled_start=None)

            events = await list_task_events(conn, owner)
            assert len(events) == 3

            assert events[0]["old_scheduled_start"] is None
            assert events[0]["new_scheduled_start"] == t1
            assert events[0]["old_status"] == "open"
            assert events[0]["new_status"] == "open"

            assert events[1]["old_scheduled_start"] == t1
            assert events[1]["new_scheduled_start"] == t2

            assert events[2]["old_scheduled_start"] == t2
            assert events[2]["new_scheduled_start"] is None
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_logs_soft_delete_and_restore():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("softdel")

    async with pool.acquire() as conn:
        try:
            task = await create_task(conn, "general", "Temporary task", user_id=owner)

            deleted = await soft_delete_tasks(conn, [task["id"]], owner)
            assert len(deleted) == 1

            restored = await undo_soft_deleted_tasks(conn, owner)
            assert len(restored) == 1

            events = await list_task_events(conn, owner)
            assert len(events) == 2

            assert events[0]["task_id"] == task["id"]
            assert events[0]["old_deleted_at"] is None
            assert events[0]["new_deleted_at"] is not None

            assert events[1]["task_id"] == task["id"]
            assert events[1]["old_deleted_at"] is not None
            assert events[1]["new_deleted_at"] is None
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_ignores_noop_and_title_only_updates():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("noop")
    slot = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)

    async with pool.acquire() as conn:
        try:
            task = await create_task(
                conn,
                "code",
                "Original title",
                status="open",
                scheduled_start=slot,
                user_id=owner,
            )

            # Updating unrelated columns must not create an event row
            await update_task(conn, task["id"], owner_id=owner, title="Updated title", notes="New notes", priority="high")
            assert await list_task_events(conn, owner) == []

            # Updating watched columns to identical values must not create an event row
            await update_task(conn, task["id"], owner_id=owner, status="open", scheduled_start=slot)
            assert await list_task_events(conn, owner) == []

            await conn.execute(
                "UPDATE tasks SET status = status, scheduled_start = scheduled_start, deleted_at = deleted_at WHERE id = $1",
                task["id"],
            )
            assert await list_task_events(conn, owner) == []
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_captures_flag_overdue_tasks():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("overdue")
    yesterday = date.today() - timedelta(days=1)
    next_week = date.today() + timedelta(days=7)

    async with pool.acquire() as conn:
        try:
            overdue_task = await create_task(
                conn, "hackathon", "Past due milestone", due_date=yesterday, status="open", user_id=owner
            )
            future_task = await create_task(
                conn, "hackathon", "Future milestone", due_date=next_week, status="open", user_id=owner
            )

            flagged = await flag_overdue_tasks(conn, dry_run=False)
            assert flagged >= 1

            events = await list_task_events(conn, owner)
            assert len(events) == 1
            assert events[0]["task_id"] == overdue_task["id"]
            assert events[0]["old_status"] == "open"
            assert events[0]["new_status"] == "overdue"
            assert all(e["task_id"] != future_task["id"] for e in events)

            # Running again does not log duplicate overdue transitions
            await flag_overdue_tasks(conn, dry_run=False)
            assert len(await list_task_events(conn, owner)) == 1
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_idempotent_reapply():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("idem")

    async with pool.acquire() as conn:
        try:
            await ensure_task_events(conn)
            await ensure_task_events(conn)
            await conn.execute(TASK_EVENTS_SQL)

            task = await create_task(conn, "code", "Idempotent check", status="open", user_id=owner)
            await update_task_status(conn, task["id"], "done", owner_id=owner)

            events = await list_task_events(conn, owner)
            assert len(events) == 1
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_task_events_cascade_on_hard_delete():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner = _owner("cascade")

    async with pool.acquire() as conn:
        try:
            task = await create_task(conn, "code", "Cascade target", status="open", user_id=owner)
            await update_task_status(conn, task["id"], "in_progress", owner_id=owner)

            before = await conn.fetchval("SELECT COUNT(*) FROM task_events WHERE task_id = $1", task["id"])
            assert before == 1

            await conn.execute("DELETE FROM tasks WHERE id = $1", task["id"])

            after = await conn.fetchval("SELECT COUNT(*) FROM task_events WHERE task_id = $1", task["id"])
            assert after == 0
            assert await list_task_events(conn, owner) == []
        finally:
            await conn.execute("DELETE FROM tasks WHERE user_id = $1", owner)


@pytest.mark.asyncio
async def test_list_task_events_owner_scoping_since_and_migration():
    pool = await get_pool()
    assert pool is not None, "Database pool must be available"
    owner_a = _owner("alice")
    owner_b = _owner("bob")
    migrated_user = _owner("migrated")

    async with pool.acquire() as conn:
        try:
            task_a = await create_task(conn, "code", "Alice task", status="open", user_id=owner_a)
            task_b = await create_task(conn, "code", "Bob task", status="open", user_id=owner_b)

            await update_task_status(conn, task_a["id"], "in_progress", owner_id=owner_a)
            await update_task_status(conn, task_b["id"], "done", owner_id=owner_b)

            events_a = await list_task_events(conn, owner_a)
            events_b = await list_task_events(conn, owner_b)

            assert [e["task_id"] for e in events_a] == [task_a["id"]]
            assert [e["task_id"] for e in events_b] == [task_b["id"]]
            assert await list_task_events(conn, None) == []
            assert await list_task_events(conn, "   ") == []

            # since filters out earlier events
            await asyncio.sleep(0.02)
            await update_task_status(conn, task_a["id"], "done", owner_id=owner_a)
            all_a = await list_task_events(conn, owner_a)
            assert len(all_a) == 2

            cutoff = all_a[0]["created_at"] + timedelta(microseconds=1)
            recent_a = await list_task_events(conn, owner_a, since=cutoff)
            assert len(recent_a) == 1
            assert recent_a[0]["new_status"] == "done"

            # Guest-to-account migration: reassigning tasks.user_id exposes prior events to new owner
            await conn.execute("UPDATE tasks SET user_id = $1 WHERE id = $2", migrated_user, task_a["id"])
            assert await list_task_events(conn, owner_a) == []
            migrated_events = await list_task_events(conn, migrated_user)
            assert len(migrated_events) == 2
        finally:
            await conn.execute(
                "DELETE FROM tasks WHERE user_id = ANY($1::text[])",
                [owner_a, owner_b, migrated_user],
            )
