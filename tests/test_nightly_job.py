"""
Compass — Nightly job auth tests.

POST /api/agent/trigger-nightly accepts the scoped NIGHTLY_JOB_TOKEN or the master AUTH_TOKEN.
The scoped token must not unlock any other route. Fully mocked: no database is touched.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from backend.config import get_settings

NIGHTLY = "nightly-scoped-test-token-0123456789"
MASTER = "compass-test-auth-token"


async def _drain():
    """Wait for the background consolidation task started by the endpoint."""
    from backend.jobs import nightly

    if nightly._task is not None:
        await asyncio.wait_for(nightly._task, timeout=5)


@pytest.fixture
def mock_consolidation(monkeypatch):
    """Mock run_consolidation and get_pool so the trigger endpoint never touches a DB."""
    fake = AsyncMock(return_value={"status": "completed"})
    monkeypatch.setattr("backend.jobs.consolidate.run_consolidation", fake)
    monkeypatch.setattr("backend.routers.agent.get_pool", AsyncMock(return_value=MagicMock()))
    monkeypatch.setattr("backend.routers.admin.get_pool", AsyncMock(return_value=MagicMock()))
    from backend.jobs import nightly

    monkeypatch.setattr(nightly, "_task", None)
    monkeypatch.setitem(nightly._state, "status", "idle")
    return fake


@pytest.mark.asyncio
async def test_trigger_nightly_admin_auth(client: AsyncClient, monkeypatch, mock_consolidation):
    """Scoped nightly token or master token is accepted; everything else is 401 and fails closed."""
    settings = get_settings()
    monkeypatch.setattr(settings, "AUTH_TOKEN", MASTER)
    monkeypatch.setattr(settings, "NIGHTLY_JOB_TOKEN", NIGHTLY)
    url = "/api/agent/trigger-nightly"

    # Scoped nightly token -> accepted
    resp = await client.post(url, headers={"Authorization": f"Bearer {NIGHTLY}"})
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "accepted"
    await _drain()
    assert mock_consolidation.await_count == 1

    # Master AUTH_TOKEN -> accepted
    resp = await client.post(url, headers={"Authorization": f"Bearer {MASTER}"})
    assert resp.status_code == 202, resp.text
    await _drain()
    assert mock_consolidation.await_count == 2

    # Empty bearer, no header, wrong token -> 401, job never runs
    for headers in ({"Authorization": "Bearer "}, {}, {"Authorization": "Bearer wrong-token"}):
        resp = await client.post(url, headers=headers)
        assert resp.status_code == 401, headers
        assert resp.json() == {"detail": "Unauthorized"}
    assert mock_consolidation.await_count == 2

    # Nightly token is NOT accepted on other admin routes (they still use verify_token)
    nightly_headers = {"Authorization": f"Bearer {NIGHTLY}"}
    resp = await client.get("/admin/usage", headers=nightly_headers)
    assert resp.status_code == 401
    resp = await client.post("/admin/consolidate", headers=nightly_headers)
    assert resp.status_code == 401
    assert mock_consolidation.await_count == 2


@pytest.mark.asyncio
async def test_trigger_nightly_unset_token_fails_closed(
    client: AsyncClient, monkeypatch, mock_consolidation
):
    """With NIGHTLY_JOB_TOKEN unset, a random bearer (or empty one) must not authenticate."""
    settings = get_settings()
    monkeypatch.setattr(settings, "AUTH_TOKEN", MASTER)
    monkeypatch.setattr(settings, "NIGHTLY_JOB_TOKEN", "")
    url = "/api/agent/trigger-nightly"

    for bearer in ("random-bearer-value", ""):
        resp = await client.post(url, headers={"Authorization": f"Bearer {bearer}"})
        assert resp.status_code == 401
        assert resp.json() == {"detail": "Unauthorized"}
    mock_consolidation.assert_not_awaited()

    # Master token still works
    resp = await client.post(url, headers={"Authorization": f"Bearer {MASTER}"})
    assert resp.status_code == 202
    await _drain()


@pytest.mark.asyncio
@pytest.mark.route("GET /api/agent/trigger-nightly/status")
async def test_nightly_status_and_background_start(client: AsyncClient, monkeypatch, mock_consolidation):
    """Trigger returns 202 before the job finishes; status needs auth and reports progress."""
    from backend.jobs import nightly

    settings = get_settings()
    monkeypatch.setattr(settings, "AUTH_TOKEN", MASTER)
    monkeypatch.setattr(settings, "NIGHTLY_JOB_TOKEN", NIGHTLY)
    headers = {"Authorization": f"Bearer {NIGHTLY}"}

    release = asyncio.Event()

    async def slow(**_kw):
        await release.wait()
        return {"status": "completed", "overdue_tasks_flagged": 2}

    mock_consolidation.side_effect = slow

    # No / wrong token -> 401 on the status route too
    assert (await client.get("/api/agent/trigger-nightly/status")).status_code == 401
    wrong = await client.get("/api/agent/trigger-nightly/status", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401

    first = await client.post("/api/agent/trigger-nightly", headers=headers)
    assert first.status_code == 202
    assert first.json()["consolidation"]["status"] == "running"  # returned while the job is still blocked

    # A second trigger while running does not start another run
    second = await client.post("/api/agent/trigger-nightly", headers=headers)
    assert second.status_code == 202
    assert second.json()["status"] == "already_running"
    assert mock_consolidation.await_count <= 1

    running = await client.get("/api/agent/trigger-nightly/status", headers=headers)
    assert running.json()["consolidation"]["status"] == "running"

    release.set()
    await _drain()
    done = await client.get("/api/agent/trigger-nightly/status", headers=headers)
    body = done.json()["consolidation"]
    assert body["status"] == "completed"
    assert body["result"]["overdue_tasks_flagged"] == 2
    assert mock_consolidation.await_count == 1
    assert not nightly.is_running()


@pytest.mark.asyncio
async def test_nightly_background_records_failure(monkeypatch):
    """An exception in the job is captured as status=failed without leaking its message."""
    from backend.jobs import nightly

    monkeypatch.setattr(nightly, "_task", None)
    monkeypatch.setattr(
        "backend.jobs.consolidate.run_consolidation", AsyncMock(side_effect=RuntimeError("secret detail"))
    )
    assert nightly.start_background(MagicMock()) is True
    await asyncio.wait_for(nightly._task, timeout=5)
    state = nightly.get_status()
    assert state["status"] == "failed"
    assert state["error"] == "RuntimeError"
    assert "secret" not in str(state)


@pytest.mark.asyncio
async def test_consolidation_yields_to_event_loop(monkeypatch):
    """While the job runs, other coroutines keep getting scheduled (heartbeat is not starved)."""
    from backend.jobs import nightly

    monkeypatch.setattr(nightly, "_task", None)
    ticks = 0

    async def job(**_kw):
        for _ in range(50):
            await asyncio.sleep(0)
        return {"status": "completed"}

    monkeypatch.setattr("backend.jobs.consolidate.run_consolidation", job)

    async def heartbeat():
        nonlocal ticks
        while True:
            ticks += 1
            await asyncio.sleep(0)

    hb = asyncio.create_task(heartbeat())
    nightly.start_background(MagicMock())
    await asyncio.wait_for(nightly._task, timeout=5)
    hb.cancel()
    assert ticks >= 10
