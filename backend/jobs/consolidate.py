"""
Compass — Nightly Memory & State Consolidation Worker.

Executed nightly via Nebius Serverless Job (deploy/serverless_job.yaml) or standalone.
Responsibilities:
  1. Overdue Task Flagger: Finds open tasks past their due_date and marks them 'overdue'.
  2. Vector Deduplication: Finds memory chunks with cosine similarity > threshold and prunes duplicates.
  3. Thread Archival: Condenses conversations inactive for > 7 days into summarized memory_chunks using Nemotron.

Usage:
    python -m backend.jobs.consolidate [--similarity-threshold 0.95] [--stale-thread-days 7] [--dry-run]
"""

import sys
import os
import math
import logging
import argparse
import asyncio
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import Optional, Any, Dict, List, Tuple

# Add project root to path
_project_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(_project_root))

if sys.platform == "win32":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

from dotenv import load_dotenv
load_dotenv(_project_root / ".env")

import asyncpg
from pgvector.asyncpg import register_vector
from backend.config import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("compass.consolidate")
settings = get_settings()


# ---------------------------------------------------------------------------
# Helper: Embeddings & LLM Summarization
from backend.services.embeddings import get_embedding


async def summarize_messages(client, messages: list[dict]) -> str:
    """Condense conversation messages using Nemotron Ultra (synthesis model) or fallback."""
    formatted = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in messages)
    if client and settings.NEBIUS_API_KEY:
        try:
            prompt = (
                "You are an archival intelligence assistant. Summarize the following "
                "conversation into 2-3 concise sentences focusing strictly on key decisions, "
                "tasks created or completed, and relevant technical context.\n\n"
                f"{formatted}"
            )
            resp = await client.chat.completions.create(
                model=settings.SYNTHESIS_MODEL,
                messages=[
                    {"role": "system", "content": "You produce concise, factual conversation summaries."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=256,
            )
            content = resp.choices[0].message.content
            if content:
                return content.strip()
        except Exception as e:
            logger.warning(f"Nemotron conversation summarization failed ({e}); using extractive summary")

    # Extractive fallback
    first = messages[0]["content"] if messages else "No content"
    last = messages[-1]["content"] if len(messages) > 1 else ""
    return f"Archived conversation summary. Began with: '{first[:100]}...'. Concluded with: '{last[:100]}...'."


# ---------------------------------------------------------------------------
# Task 1: Overdue Task Flagger
# ---------------------------------------------------------------------------

async def flag_overdue_tasks(conn: asyncpg.Connection, dry_run: bool = False) -> int:
    """Find open/in_progress tasks past due_date and update them to 'overdue'."""
    today = date.today()
    overdue_tasks = await conn.fetch(
        """
        SELECT id, title, domain, due_date, status, priority
        FROM tasks
        WHERE status IN ('open', 'in_progress')
          AND deleted_at IS NULL
          AND due_date IS NOT NULL
          AND due_date < $1
        ORDER BY due_date ASC
        """,
        today
    )

    count = len(overdue_tasks)
    if not overdue_tasks:
        logger.info("  [1/3] Overdue tasks check: 0 tasks overdue.")
        return 0

    logger.info(f"  [1/3] Found {count} overdue task(s):")
    for i, t in enumerate(overdue_tasks):
        if i % 200 == 199:
            await asyncio.sleep(0)
        days_late = (today - t["due_date"]).days
        logger.info(f"    ⚠️  [#{t['id']}] '{t['title']}' ({t['domain']}) was due {t['due_date']} ({days_late}d ago)")

    if not dry_run:
        task_ids = [t["id"] for t in overdue_tasks]
        await conn.execute(
            """
            UPDATE tasks
            SET status = 'overdue', updated_at = now()
            WHERE id = ANY($1::int[])
            """,
            task_ids
        )
        logger.info(f"    ✅ Marked {count} task(s) as 'overdue'.")
    else:
        logger.info(f"    [DRY-RUN] Would mark {count} task(s) as 'overdue'.")

    return count


# ---------------------------------------------------------------------------
# Task 1b: Soft-Deleted Task Purge (Hard Purge after retention window)
# ---------------------------------------------------------------------------

async def purge_soft_deleted_tasks(conn: asyncpg.Connection, older_than_hours: int = 24, dry_run: bool = False) -> int:
    """Permanently delete soft-deleted tasks whose deleted_at is older than the retention window (default: 24 hours)."""
    cutoff = datetime.now(timezone.utc) - timedelta(hours=older_than_hours)
    stale_tasks = await conn.fetch(
        "SELECT id, title, deleted_at FROM tasks WHERE deleted_at IS NOT NULL AND deleted_at < $1",
        cutoff,
    )
    count = len(stale_tasks)
    if not stale_tasks:
        logger.info(f"  [Purge] Soft-deleted tasks: 0 tasks older than {older_than_hours}h.")
        return 0

    if not dry_run:
        await conn.execute(
            "DELETE FROM tasks WHERE deleted_at IS NOT NULL AND deleted_at < $1",
            cutoff,
        )
        logger.info(f"  [Purge] Permanently deleted {count} soft-deleted task(s) older than {older_than_hours}h.")
    else:
        logger.info(f"  [DRY-RUN] Would permanently delete {count} task(s) with deleted_at < {cutoff}.")
    return count


async def purge_expired_chat_pending_actions(conn: asyncpg.Connection, dry_run: bool = False) -> int:
    """Clean up expired pending actions (TTL: 5 minutes, cleanup after expiration)."""
    now = datetime.now(timezone.utc)
    if not dry_run:
        res = await conn.execute(
            "DELETE FROM chat_pending_actions WHERE expires_at < $1",
            now,
        )
        try:
            return int(res.split(" ")[-1])
        except Exception:
            return 0
    else:
        count = await conn.fetchval(
            "SELECT COUNT(*) FROM chat_pending_actions WHERE expires_at < $1",
            now,
        )
        return int(count or 0)


# ---------------------------------------------------------------------------
# Task 2: Vector Deduplication
# ---------------------------------------------------------------------------

async def deduplicate_vectors(
    conn: asyncpg.Connection,
    threshold: float = 0.95,
    dry_run: bool = False
) -> int:
    """Find memory_chunks with cosine similarity > threshold and remove older duplicates."""
    # Query pairs with cosine similarity > threshold
    # Note: in pgvector, embedding <=> embedding is cosine distance (0 = identical, 2 = opposite).
    # Cosine similarity = 1 - (embedding <=> embedding).
    # Similarity > threshold <=> distance < (1 - threshold).
    max_distance = 1.0 - threshold

    # Optimized LATERAL join using pgvector HNSW index rather than quadratic Cartesian product.
    # Note: Nightly job bounds candidate chunks to the last 30 days to keep runtimes predictable;
    # older chunks should be handled via a separate, less frequent reconciliation pass.
    duplicates = await conn.fetch(
        """
        SELECT
            a.id AS keep_id,
            b.id AS remove_id,
            a.source AS keep_source,
            b.source AS remove_source,
            1.0 - (a.embedding <=> b.embedding) AS similarity
        FROM memory_chunks a
        CROSS JOIN LATERAL (
            SELECT id, source, embedding
            FROM memory_chunks b
            WHERE b.id > a.id
              AND b.user_id IS NOT DISTINCT FROM a.user_id
              AND COALESCE(b.source, '') NOT LIKE 'archive/%'
              AND (a.embedding <=> b.embedding) < $1
            ORDER BY b.embedding <=> a.embedding ASC
            LIMIT 1
        ) b
        WHERE a.created_at > now() - interval '30 days'
          AND COALESCE(a.source, '') NOT LIKE 'archive/%'
        ORDER BY similarity DESC
        """,
        max_distance
    )

    if not duplicates:
        logger.info(f"  [2/3] Vector deduplication (similarity > {threshold}): No duplicates found.")
        return 0

    to_remove = set()
    logger.info(f"  [2/3] Found {len(duplicates)} duplicate vector pair(s):")
    for i, d in enumerate(duplicates):
        if i % 200 == 199:
            await asyncio.sleep(0)  # keep the event loop responsive on large result sets
        to_remove.add(d["remove_id"])
        sim_pct = round(d["similarity"] * 100, 2)
        logger.info(f"    🔄 Chunk #{d['remove_id']} is {sim_pct}% similar to #{d['keep_id']} (pruning #{d['remove_id']})")

    if not dry_run and to_remove:
        await conn.execute(
            "DELETE FROM memory_chunks WHERE id = ANY($1::int[])",
            list(to_remove)
        )
        logger.info(f"    ✅ Pruned {len(to_remove)} duplicate memory chunk(s).")
    elif dry_run:
        logger.info(f"    [DRY-RUN] Would prune {len(to_remove)} duplicate chunk(s).")

    return len(to_remove)


# ---------------------------------------------------------------------------
# Task 3: Thread Archival & Summarization
# ---------------------------------------------------------------------------

# Constant SQL fragments; _conversation_owner_expr only ever returns one of these.
_OWNER_EXPR_BOTH = "COALESCE(c.user_id, c.guest_id)"
_OWNER_EXPR_USER = "c.user_id"
_OWNER_EXPR_GUEST = "c.guest_id"
_OWNER_EXPR_NONE = "NULL::text"


async def _conversation_owner_expr(conn: asyncpg.Connection) -> str:
    """SQL expression for a conversation's owner; the owner columns are added lazily by the app at startup."""
    cols = {
        r["column_name"]
        for r in await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'conversations'"
        )
    }
    if {"user_id", "guest_id"} <= cols:
        return _OWNER_EXPR_BOTH
    if "user_id" in cols:
        return _OWNER_EXPR_USER
    if "guest_id" in cols:
        return _OWNER_EXPR_GUEST
    return _OWNER_EXPR_NONE


async def archive_stale_threads(
    conn: asyncpg.Connection,
    client,
    stale_days: int = 7,
    dry_run: bool = False
) -> int:
    """Condense conversations inactive for > stale_days into summarized memory chunks."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=stale_days)
    owner_expr = await _conversation_owner_expr(conn)

    stale_convs = await conn.fetch(
        f"""
        SELECT c.id, c.started_at, c.last_active_at, COUNT(m.id) AS msg_count, {owner_expr} AS owner_id
        FROM conversations c
        LEFT JOIN messages m ON m.conversation_id = c.id
        WHERE c.last_active_at < $1
          AND NOT EXISTS (
              SELECT 1 FROM memory_chunks mc WHERE mc.source = 'archive/conversation/' || c.id::text
          )
        GROUP BY c.id
        HAVING COUNT(m.id) > 0
        ORDER BY c.last_active_at ASC
        LIMIT 5
        """,  # nosec B608 - owner_expr is a constant fragment from _conversation_owner_expr
        cutoff
    )

    if not stale_convs:
        logger.info(f"  [3/3] Thread archival (> {stale_days}d inactive): No stale conversations found.")
        return 0

    logger.info(f"  [3/3] Found {len(stale_convs)} stale conversation(s) to archive:")
    archived_count = 0

    for c in stale_convs:
        await asyncio.sleep(0)  # yield between conversations (summarize/embed are slow)
        cid = c["id"]
        rows = await conn.fetch(
            "SELECT role, content FROM messages WHERE conversation_id = $1 ORDER BY created_at ASC",
            cid
        )
        messages = [{"role": r["role"], "content": r["content"]} for r in rows]

        # Check if already archived to avoid duplicate memory chunks
        archive_source = f"archive/conversation/{cid}"
        existing = await conn.fetchval(
            "SELECT id FROM memory_chunks WHERE source = $1",
            archive_source
        )
        if existing:
            logger.info(f"    - Conversation {cid} already archived as chunk #{existing}.")
            continue

        if dry_run:
            archived_count += 1
            logger.info(f"    - [DRY-RUN] Would summarize and archive conv {cid} ({len(messages)} msgs).")
            continue

        summary = await summarize_messages(client, messages)
        emb = await get_embedding(summary)
        if emb is None:
            logger.warning(f"Embedding service unavailable for archived conv {cid}. Skipping memory_chunks insert.")
            continue

        logger.info(f"    📦 Archiving conv {cid} ({len(messages)} msgs, last active {c['last_active_at'].date()}):")
        logger.info(f"       Summary: {summary[:120]}...")

        await conn.execute(
            """
            INSERT INTO memory_chunks (domain, project_id, content, embedding, source, tags, user_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            "general",
            None,
            summary,
            emb,
            archive_source,
            ["archived", "conversation_summary", f"conv_{cid}"],
            c["owner_id"],
        )
        archived_count += 1
        logger.info(f"       ✅ Created consolidated memory chunk for {cid}.")

    return archived_count


# ---------------------------------------------------------------------------
# Task 4: Autonomous Initiation (Proactive Nightly Briefing)
# ---------------------------------------------------------------------------

PROACTIVE_NIGHTLY_GOAL = (
    "Nightly Proactive Consolidation: Audit cross-domain deadlines using detect_deadline_conflicts, "
    "check for deadline conflicts between hackathon and coursework, and synthesize tomorrow's executive briefing. "
    "Additionally, for any task in the HACKATHON domain with a due date within 30 days, use verify_deadline to confirm "
    "the stored date still matches public sources. Report any drift you find. Do not modify any task without confirmation."
)


async def trigger_proactive_nightly_run(
    conn: Optional[asyncpg.Connection] = None,
    client: Any = None,
    dry_run: bool = False,
    pool: Any = None,
) -> Optional[dict]:
    """
    Task 4: Autonomous Initiation.
    Trigger a proactive agent run that audits cross-domain deadlines,
    flags upcoming conflicts, and persists the completed run into agent_runs
    so the user sees a ready-to-read executive briefing upon opening Compass.
    """
    if dry_run:
        logger.info("  [4/4] Proactive Nightly Briefing: [DRY-RUN] Would execute autonomous agent run.")
        return {"status": "dry_run", "goal": PROACTIVE_NIGHTLY_GOAL}

    from backend.agent import run_agent

    run_id = f"proactive_nightly_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    logger.info(f"  [4/4] Triggering Proactive Nightly Briefing (Run ID: {run_id})...")

    created_pool = False
    if pool is None:
        try:
            pool = await asyncpg.create_pool(settings.DATABASE_URL, min_size=1, max_size=2)
            created_pool = True
        except Exception as e:
            logger.warning(f"Failed to create pool for proactive run: {e}")
            return None

    try:
        if client is None and settings.NEBIUS_API_KEY:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=settings.NEBIUS_API_KEY, base_url=settings.NEBIUS_BASE_URL, timeout=30.0)

        steps = []
        async for step in run_agent(
            goal=PROACTIVE_NIGHTLY_GOAL,
            client=client,
            settings=settings,
            pool=pool,
            run_id=run_id,
            max_steps=6,
            wait_for_confirmation=False,
            enable_critic=False,
        ):
            steps.append(step)
            await asyncio.sleep(0)

        logger.info(f"  [4/4] ✅ Completed Proactive Nightly Briefing ({len(steps)} steps). Persisted as {run_id}.")
        return {
            "run_id": run_id,
            "status": "completed",
            "steps_count": len(steps),
            "goal": PROACTIVE_NIGHTLY_GOAL,
        }
    except Exception as e:
        logger.error(f"Proactive nightly run failed: {e}")
        return {"run_id": run_id, "status": "failed", "error": str(e)}
    finally:
        if created_pool and pool:
            await pool.close()


# ---------------------------------------------------------------------------
# Task 5: Reactive Slipped Schedule Check
# ---------------------------------------------------------------------------

async def check_slipped_schedules(conn: asyncpg.Connection, pool: Any = None, dry_run: bool = False) -> dict:
    """Find scheduled tasks that passed uncompleted, detect slipped downstream tasks, and log or stage re-plan."""
    from backend.memory.structured import list_tasks, get_all_dependencies_map
    from backend.services.scheduler import find_slipped_tasks, replan_slipped_tasks, get_available_windows
    from backend.services.calendar import get_calendar_freebusy

    tasks = await list_tasks(conn, include_demo=False, all_tenants=True)  # internal cross-tenant maintenance job
    slipped = await asyncio.to_thread(find_slipped_tasks, tasks)
    if not slipped:
        logger.info("  [5/5] Slipped schedule check: 0 tasks slipped past end time.")
        return {"slipped_count": 0, "affected_count": 0, "rescheduled_count": 0}

    logger.info(f"  [5/5] Found {len(slipped)} slipped task(s) past scheduled_end!")
    dep_map = await get_all_dependencies_map(conn)
    now = datetime.now(timezone.utc)
    busy = await get_calendar_freebusy(now, now + timedelta(days=7), pool=pool, all_tenants=True)  # internal job
    windows = get_available_windows(busy, now, now + timedelta(days=7))
    replan = await asyncio.to_thread(
        replan_slipped_tasks, slipped, tasks, dependencies=dep_map, available_windows=windows
    )
    logger.info(f"    ⚡ Reactive re-plan computed: {replan['summary']}")
    return {
        "slipped_count": len(slipped),
        "slipped_task_ids": replan["slipped_task_ids"],
        "affected_count": len(replan["affected_task_ids"]),
        "rescheduled_count": len(replan["rescheduled"]),
    }


async def score_rehearsal_forecasts(conn: asyncpg.Connection, dry_run: bool = False) -> dict:
    """Idempotently resolve stored rehearsal forecasts whose task deadlines have passed."""
    has_table = await conn.fetchval(
        "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = 'rehearsals')"
    )
    if not has_table:
        return {"checked": 0, "resolved": 0, "skipped_pending": 0}
    from backend.memory.rehearsals import resolve_pending_rehearsals
    res = await resolve_pending_rehearsals(conn, owner_id=None, dry_run=dry_run)
    logger.info(
        "  [Rehearsal] %s %d/%d pending forecast(s).",
        "[DRY-RUN] Would resolve" if dry_run else "Resolved",
        res["resolved"],
        res["checked"],
    )
    return res


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------

CONSOLIDATION_LOCK_KEY = 7_283_461_902


async def run_consolidation(
    similarity_threshold: float = 0.95,
    stale_thread_days: int = 7,
    dry_run: bool = False,
    pool: Any = None,
) -> dict:
    logger.info("=" * 60)
    logger.info("🧭 Compass — Starting Nightly Memory Consolidation Job")
    logger.info(f"   Similarity Threshold : {similarity_threshold}")
    logger.info(f"   Stale Thread Days    : {stale_thread_days}")
    logger.info(f"   Dry-Run Mode         : {dry_run}")
    logger.info("=" * 60)

    # Initialize OpenAI client if credentials exist
    client = None
    if settings.NEBIUS_API_KEY:
        try:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=settings.NEBIUS_API_KEY, base_url=settings.NEBIUS_BASE_URL, timeout=30.0)
        except Exception as e:
            logger.warning(f"Could not load OpenAI client: {e}")

    conn = await asyncpg.connect(settings.DATABASE_URL)
    await register_vector(conn)

    # Single-flight: a cron run and an on-demand /admin/consolidate call must never overlap.
    if not await conn.fetchval("SELECT pg_try_advisory_lock($1)", CONSOLIDATION_LOCK_KEY):
        await conn.close()
        logger.warning("Consolidation already running; skipping this invocation.")
        return {"status": "skipped", "reason": "already_running"}

    try:
        # Yield to the event loop between stages so the web server keeps serving requests when this
        # runs in-process. Stages are async I/O; CPU-bound scheduling is offloaded to a thread.
        overdue_count = await flag_overdue_tasks(conn, dry_run=dry_run)
        await asyncio.sleep(0)
        pruned_count = await deduplicate_vectors(conn, threshold=similarity_threshold, dry_run=dry_run)
        await asyncio.sleep(0)
        archived_count = await archive_stale_threads(conn, client, stale_days=stale_thread_days, dry_run=dry_run)
        await asyncio.sleep(0)
        proactive_res = await trigger_proactive_nightly_run(conn, client, dry_run=dry_run, pool=pool)
        await asyncio.sleep(0)
        slipped_res = await check_slipped_schedules(conn, pool=pool, dry_run=dry_run)
        await asyncio.sleep(0)
        rehearsal_res = await score_rehearsal_forecasts(conn, dry_run=dry_run)
        await asyncio.sleep(0)

        # Cleanup stale rate limit buckets and expired guest sessions
        from backend.services.rate_limiter import cleanup_stale_rate_limit_buckets
        from backend.services.budgets import prune_expired_guests
        stale_buckets = await cleanup_stale_rate_limit_buckets(older_than_hours=24, dry_run=dry_run)
        pruned_guests = await prune_expired_guests(
            retention_days=int(getattr(settings, "GUEST_RETENTION_DAYS", 30)), pool=pool, dry_run=dry_run
        )

        # Permanent purge of soft-deleted tasks older than 24h & expired chat pending actions
        purged_tasks = await purge_soft_deleted_tasks(conn, older_than_hours=24, dry_run=dry_run)
        purged_pending = await purge_expired_chat_pending_actions(conn, dry_run=dry_run)

        # Radar synchronization & autonomous opportunity discovery (including JobSpy)
        radar_sync_res = None
        radar_sync_error = None
        try:
            from backend.services.radar_sync import run_radar_sync
            if dry_run:
                logger.info("[DRY-RUN] Nightly consolidation executing JobSpy discovery adapter in dry-run mode (no DB writes)")
            radar_sync_res = await run_radar_sync("all", dry_run=dry_run)
            if radar_sync_res and radar_sync_res.get("status") == "failed":
                radar_sync_error = radar_sync_res.get("error_summary") or "Radar sync returned failed status"
        except Exception as r_err:
            logger.warning(f"Nightly radar synchronization error: {r_err}")
            radar_sync_error = str(r_err)

        logger.info("=" * 60)
        logger.info("SUMMARY OF CONSOLIDATION:")
        logger.info(f"  • Overdue tasks flagged  : {overdue_count}")
        logger.info(f"  • Duplicate chunks pruned: {pruned_count}")
        logger.info(f"  • Stale threads archived : {archived_count}")
        logger.info(f"  • Rate limit buckets pruned: {stale_buckets}")
        logger.info(f"  • Expired guests pruned  : {pruned_guests}")
        logger.info(f"  • Soft-deleted tasks purged : {purged_tasks}")
        logger.info(f"  • Expired actions purged : {purged_pending}")
        if radar_sync_res:
            logger.info(f"  • Radar Sync / JobSpy    : {radar_sync_res.get('status')} ({radar_sync_res.get('records_updated', 0)} updated)")
        if proactive_res:
            logger.info(f"  • Proactive agent run    : {proactive_res.get('status')} ({proactive_res.get('run_id')})")
        logger.info(f"  • Slipped tasks detected : {slipped_res.get('slipped_count')}")
        logger.info(f"  • Rehearsals resolved    : {rehearsal_res.get('resolved', 0)}")
        logger.info("=" * 60)

        consolidate_status = "failed" if (radar_sync_error and not dry_run) else "completed"
        return {
            "status": consolidate_status,
            "radar_sync": radar_sync_res,
            "radar_sync_status": "failed" if radar_sync_error else (radar_sync_res.get("status") if radar_sync_res else "skipped"),
            "radar_sync_error": radar_sync_error,
            "overdue_tasks_flagged": overdue_count,
            "duplicate_chunks_merged": pruned_count,
            "stale_conversations_rolled_up": archived_count,
            "proactive_nightly_run": proactive_res,
            "slipped_schedules": slipped_res,
            "rehearsals_resolved": rehearsal_res,
            "purged_tasks": purged_tasks,
            "purged_pending": purged_pending,
            # Backwards compatibility aliases
            "overdue_tasks": overdue_count,
            "pruned_chunks": pruned_count,
            "archived_threads": archived_count,
        }
    finally:
        await conn.close()


def main():
    parser = argparse.ArgumentParser(description="Compass Nightly Consolidation Worker")
    parser.add_argument("--similarity-threshold", type=float, default=0.95, help="Cosine similarity threshold for deduplication (default: 0.95)")
    parser.add_argument("--stale-thread-days", type=int, default=7, help="Inactivity days before archiving a conversation (default: 7)")
    parser.add_argument("--dry-run", action="store_true", help="Report actions without modifying the database")
    args = parser.parse_args()

    result = asyncio.run(run_consolidation(
        similarity_threshold=args.similarity_threshold,
        stale_thread_days=args.stale_thread_days,
        dry_run=args.dry_run,
    ))
    if result.get("status") == "failed" or result.get("radar_sync_status") == "failed":
        import sys
        logger.error(f"Nightly consolidation job failed: radar_sync_error={result.get('radar_sync_error')}")
        sys.exit(1)


if __name__ == "__main__":
    main()
