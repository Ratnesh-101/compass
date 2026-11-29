"""
Compass nightly job runner.

Two ways to run the consolidation without blocking the web process:

* In the web process: ``start_background`` schedules ``run_consolidation`` as an asyncio task so
  POST /api/agent/trigger-nightly can return 202 immediately. ``get_status`` reports progress.
* Standalone (Render cron job or any shell): ``python -m backend.jobs.nightly``. Exit code is 1
  when the consolidation reports a failure.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger("compass.nightly")

_task: Optional["asyncio.Task[Any]"] = None
_state: Dict[str, Any] = {"status": "idle", "started_at": None, "finished_at": None, "result": None, "error": None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_status() -> Dict[str, Any]:
    """Return a copy of the last known run state (``idle`` | ``running`` | ``completed`` | ``failed``)."""
    return dict(_state)


def is_running() -> bool:
    return _task is not None and not _task.done()


async def _run(pool: Any) -> None:
    from backend.jobs import consolidate
    from backend.services import budget_context

    # System work: attributed to the nightly identity and not capped by the per-run counter.
    id_token = budget_context.bind_identity(
        budget_context.BudgetIdentity(identity_id="system:nightly", is_admin=True)
    )
    counter_token = budget_context._run_counter_var.set(None)
    try:
        result = await consolidate.run_consolidation(dry_run=False, pool=pool)
        failed = isinstance(result, dict) and result.get("status") == "failed"
        _state.update(status="failed" if failed else "completed", result=result, error=None)
    except Exception as exc:
        logger.error("Nightly consolidation failed: %s", type(exc).__name__, exc_info=True)
        _state.update(status="failed", result=None, error=type(exc).__name__)
    finally:
        _state["finished_at"] = _now()
        budget_context._run_counter_var.reset(counter_token)
        budget_context.reset_identity(id_token)


def start_background(pool: Any) -> bool:
    """Schedule the consolidation on the running loop. Returns False if one is already running here."""
    global _task
    if is_running():
        return False
    _state.update(status="running", started_at=_now(), finished_at=None, result=None, error=None)
    _task = asyncio.get_running_loop().create_task(_run(pool), name="nightly-consolidation")
    return True


async def run_standalone() -> Dict[str, Any]:
    """Run once in a dedicated process, creating and closing its own pool."""
    from backend.memory.db import close_pool, get_pool

    pool = await get_pool()
    try:
        await _run(pool)
    finally:
        await close_pool()
    return get_status()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    state = asyncio.run(run_standalone())
    result = state.get("result") or {}
    ok = state["status"] == "completed" and result.get("radar_sync_status") != "failed"
    if not ok:
        logger.error("Nightly job did not complete cleanly: status=%s error=%s", state["status"], state.get("error"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
