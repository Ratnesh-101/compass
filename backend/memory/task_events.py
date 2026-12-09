"""
Compass — Task Event Log (Postgres trigger + owner-scoped query helpers).

Records transitions of ``status``, ``scheduled_start``, and ``deleted_at`` on ``tasks``
via an idempotent database trigger so every write path (API, skills, undo, nightly jobs)
is captured automatically without duplicating ownership columns.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

import asyncpg
from asyncpg.pool import PoolConnectionProxy

DbConn = Union[asyncpg.Connection, PoolConnectionProxy]

TASK_EVENTS_SQL = """
CREATE TABLE IF NOT EXISTS task_events (
    id                  SERIAL      PRIMARY KEY,
    task_id             INTEGER     NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    old_status          TEXT,
    new_status          TEXT,
    old_scheduled_start TIMESTAMPTZ,
    new_scheduled_start TIMESTAMPTZ,
    old_deleted_at      TIMESTAMPTZ,
    new_deleted_at      TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_task_events_task_created ON task_events(task_id, created_at);

CREATE OR REPLACE FUNCTION log_task_event()
RETURNS TRIGGER AS $$
BEGIN
    IF (OLD.status IS DISTINCT FROM NEW.status)
       OR (OLD.scheduled_start IS DISTINCT FROM NEW.scheduled_start)
       OR (OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
    THEN
        INSERT INTO task_events (
            task_id,
            old_status,
            new_status,
            old_scheduled_start,
            new_scheduled_start,
            old_deleted_at,
            new_deleted_at
        ) VALUES (
            NEW.id,
            OLD.status,
            NEW.status,
            OLD.scheduled_start,
            NEW.scheduled_start,
            OLD.deleted_at,
            NEW.deleted_at
        );
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE TRIGGER trg_tasks_log_event
    AFTER UPDATE OF status, scheduled_start, deleted_at ON tasks
    FOR EACH ROW
    EXECUTE FUNCTION log_task_event();
"""


async def ensure_task_events(conn: DbConn) -> None:
    """Idempotently create the task_events table, index, and trigger."""
    await conn.execute(TASK_EVENTS_SQL)


def _normalize_since(since: Optional[Union[datetime, str]]) -> Optional[datetime]:
    if since is None:
        return None
    if isinstance(since, datetime):
        return since if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)
    if isinstance(since, str):
        clean = since.strip()
        if not clean:
            return None
        parsed = datetime.fromisoformat(clean.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    raise TypeError("since must be a datetime, ISO string, or None")


MAX_TASK_EVENTS_FETCH = 2000


async def list_task_events(
    conn: DbConn,
    user_id: Optional[str],
    since: Optional[Union[datetime, str]] = None,
) -> List[Dict[str, Any]]:
    """List task events owned by ``user_id`` via join on ``tasks``, optionally since ``since``."""
    if not user_id or not str(user_id).strip():
        return []

    since_dt = _normalize_since(since)
    # Bounded to the most recent MAX_TASK_EVENTS_FETCH rows, returned oldest first.
    rows = await conn.fetch(
        """
        SELECT * FROM (
            SELECT e.id,
                   e.task_id,
                   t.domain,
                   t.due_date,
                   t.due_at,
                   e.old_status,
                   e.new_status,
                   e.old_scheduled_start,
                   e.new_scheduled_start,
                   e.old_deleted_at,
                   e.new_deleted_at,
                   e.created_at
            FROM task_events e
            JOIN tasks t ON t.id = e.task_id
            WHERE LOWER(t.user_id) = LOWER($1)
              AND ($2::timestamptz IS NULL OR e.created_at >= $2)
            ORDER BY e.created_at DESC, e.id DESC
            LIMIT $3
        ) recent
        ORDER BY created_at ASC, id ASC
        """,
        user_id,
        since_dt,
        MAX_TASK_EVENTS_FETCH,
    )
    return [dict(r) for r in rows]
