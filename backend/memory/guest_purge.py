"""
Compass — Guest-owned task data purge (explicit guest delete and expiry pruning).

Deletes a guest's ``tasks`` (``task_dependencies`` and ``task_events`` cascade),
``scheduling_preferences`` and ``agent_audit_log`` rows. Only exact guest ids are ever
matched: the verified guest token id on explicit delete, and ids from ``guest_mint_log``
with no recent activity on expiry. A signed-in account id is never used.
"""

from __future__ import annotations

import re
import uuid
from typing import Dict, List, Union

import asyncpg
from asyncpg.pool import PoolConnectionProxy

DbConn = Union[asyncpg.Connection, PoolConnectionProxy]

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Guests minted before the cutoff with ANY of these activity signals after it are kept.
EXPIRED_GUEST_IDS_SQL = """
SELECT DISTINCT g.guest_id
FROM guest_mint_log g
WHERE g.created_at < now() - ($1 || ' days')::interval
  AND g.guest_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
  AND NOT EXISTS (SELECT 1 FROM guest_mint_log g2
                  WHERE g2.guest_id = g.guest_id AND g2.created_at >= now() - ($1 || ' days')::interval)
  AND NOT EXISTS (SELECT 1 FROM sessions s WHERE lower(s.user_id) IN (g.guest_id, 'guest_' || g.guest_id))
  AND NOT EXISTS (SELECT 1 FROM tasks t
                  WHERE t.user_id IN (g.guest_id, 'guest_' || g.guest_id)
                    AND GREATEST(t.created_at, t.updated_at) >= now() - ($1 || ' days')::interval)
  AND NOT EXISTS (SELECT 1 FROM conversations c
                  WHERE c.guest_id IN (g.guest_id, 'guest_' || g.guest_id)
                    AND c.last_active_at >= now() - ($1 || ' days')::interval)
  AND NOT EXISTS (SELECT 1 FROM rehearsals r
                  WHERE lower(r.owner_id) IN (g.guest_id, 'guest_' || g.guest_id)
                    AND r.created_at >= now() - ($1 || ' days')::interval)
  AND NOT EXISTS (SELECT 1 FROM agent_audit_log a
                  WHERE lower(COALESCE(a.args->>'user_id', a.approved_by, '')) IN (g.guest_id, 'guest_' || g.guest_id)
                    AND a.created_at >= now() - ($1 || ' days')::interval)
"""


def guest_id_aliases(guest_id: str) -> List[str]:
    """The bare UUID and its ``guest_`` form. Raises ValueError unless the id is a guest UUID."""
    clean = str(guest_id or "").strip().lower()
    bare = clean[6:] if clean.startswith("guest_") else clean
    if not _UUID_RE.match(bare):
        raise ValueError("not a guest id")
    uuid.UUID(bare)
    return [bare, f"guest_{bare}"]


def _count(status: str) -> int:
    parts = (status or "").split()
    return int(parts[-1]) if parts and parts[-1].isdigit() else 0


async def delete_guest_owned_rows(conn: DbConn, guest_id: str) -> Dict[str, int]:
    """Delete one guest's tasks (dependencies/events cascade), preferences and audit rows.

    Anything that is not a guest UUID deletes nothing.
    """
    try:
        ids = guest_id_aliases(guest_id)
    except ValueError:
        return {"deleted_tasks": 0, "deleted_preferences": 0, "deleted_audit_entries": 0}
    async with conn.transaction():
        tasks = _count(await conn.execute("DELETE FROM tasks WHERE lower(user_id) = ANY($1::text[])", ids))
        prefs = _count(await conn.execute("DELETE FROM scheduling_preferences WHERE lower(user_id) = ANY($1::text[])", ids))
        audit = _count(await conn.execute(
            "DELETE FROM agent_audit_log WHERE lower(COALESCE(args->>'user_id', approved_by, '')) = ANY($1::text[])", ids,
        ))
    return {"deleted_tasks": tasks, "deleted_preferences": prefs, "deleted_audit_entries": audit}


async def expired_guest_ids(conn: DbConn, retention_days: int) -> List[str]:
    """Guest ids minted before the cutoff with no activity of any kind since (read-only)."""
    rows = await conn.fetch(EXPIRED_GUEST_IDS_SQL, str(int(retention_days)))
    return [r["guest_id"] for r in rows]


async def purge_expired_guest_rows(conn: DbConn, retention_days: int, *, dry_run: bool = False) -> int:
    """Delete owned rows of every expired, inactive guest. Must run BEFORE guest_mint_log is pruned."""
    total = 0
    for gid in await expired_guest_ids(conn, retention_days):
        if dry_run:
            ids = guest_id_aliases(gid)
            total += int(await conn.fetchval(
                "SELECT (SELECT COUNT(*) FROM tasks WHERE lower(user_id) = ANY($1::text[]))"
                " + (SELECT COUNT(*) FROM scheduling_preferences WHERE lower(user_id) = ANY($1::text[]))"
                " + (SELECT COUNT(*) FROM agent_audit_log WHERE lower(COALESCE(args->>'user_id', approved_by, '')) = ANY($1::text[]))",
                ids,
            ) or 0)
        else:
            total += sum((await delete_guest_owned_rows(conn, gid)).values())
    return total


__all__ = [
    "EXPIRED_GUEST_IDS_SQL",
    "delete_guest_owned_rows",
    "expired_guest_ids",
    "guest_id_aliases",
    "purge_expired_guest_rows",
]
