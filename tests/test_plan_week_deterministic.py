"""Deterministic plan-my-week through the web-chat stream: no model call, table + Could not place + commit card."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from backend.dependencies import generate_guest_token
from backend.services import chat_plan_week as cpw

PREFS = {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "work_days": [1, 2, 3, 4, 5], "buffer_minutes": 15}
# Monday 2030-01-07, IST = UTC+5:30. Finish report 09:00-10:00, lab report 10:15-12:15.
OPEN_TASKS = [
    {"id": 1, "title": "Finish report", "status": "open", "duration_minutes": 60, "due_at": "2030-01-07T11:30:00+00:00"},
    {"id": 2, "title": "lab report", "status": "open", "duration_minutes": 120, "due_at": "2030-01-09T12:30:00+00:00"},
    {"id": 3, "title": "yoga", "status": "open", "duration_minutes": 45, "due_at": "2030-01-07T01:30:00+00:00"},
]
SCHEDULED = [
    {"task_id": 1, "title": "Finish report", "domain": "general", "priority": "high", "duration_minutes": 60,
     "scheduled_start": "2030-01-07T03:30:00+00:00", "scheduled_end": "2030-01-07T04:30:00+00:00"},
    {"task_id": 2, "title": "lab report", "domain": "general", "priority": "medium", "duration_minutes": 120,
     "scheduled_start": "2030-01-07T04:45:00+00:00", "scheduled_end": "2030-01-07T06:45:00+00:00"},
]
UNASSIGNED = [{"task_id": 3, "title": "yoga", "duration_minutes": 45, "due_date": "2030-01-07 01:30:00+00:00",
               "reason": "Cannot be scheduled before deadline with current calendar load."}]
NOW = datetime(2030, 1, 6, 12, 0, tzinfo=timezone.utc)


def test_intent_detection():
    for ok in ("plan my week", "Plan my week please", "plan this week.", "can you plan my day", "schedule my tasks", "plan today"):
        assert cpw.is_plan_week_intent(ok), ok
    for no in ("plan my weekend", "how do I plan my week", "what is a plan", "commit this plan", "hello", "", "plan a trip to goa"):
        assert not cpw.is_plan_week_intent(no), no


def test_build_plan_table_unplaced_and_footer():
    plan = cpw.build_week_plan(SCHEDULED, UNASSIGNED, OPEN_TASKS, "Asia/Kolkata", PREFS, now=NOW)
    text = plan["text"]
    assert "| Finish report | Mon Jan 7 | 9:00 AM - 10:00 AM | Asia/Kolkata (IST) |" in text
    assert "| lab report | Mon Jan 7 | 10:15 AM - 12:15 PM | Asia/Kolkata (IST) |" in text
    assert "Could not place:" in text
    assert "- yoga (45 min, due Mon 7:00 AM): before work hours" in text
    assert text.rstrip().endswith('Press Confirm to add these blocks to your calendar, or reply "commit this plan".')
    assert "Say 'commit this plan'" not in text
    assert [b["task_id"] for b in plan["blocks"]] == [1, 2]
    assert [u["task_id"] for u in plan["unplaced"]] == [3]


def test_every_open_task_appears_exactly_once():
    # The scheduler reports nothing about task 3; it must still be named. Task 1 is both placed and reported unplaced.
    dup = [{"task_id": 1, "title": "Finish report", "duration_minutes": 60}]
    plan = cpw.build_week_plan(SCHEDULED, dup, OPEN_TASKS, "Asia/Kolkata", PREFS, now=NOW)
    assert [u["task_id"] for u in plan["unplaced"]] == [3]
    assert plan["text"].count("yoga") == 1 and plan["text"].count("Finish report") == 1


@pytest.mark.parametrize("task,expected", [
    ({"id": 9, "title": "a", "duration_minutes": 60, "due_at": "2030-01-07T01:30:00+00:00"}, "before work hours"),
    ({"id": 9, "title": "a", "duration_minutes": 60, "due_at": "2030-01-05T11:30:00+00:00"}, "after due time"),
    ({"id": 9, "title": "a", "duration_minutes": 0, "due_at": "2030-01-09T11:30:00+00:00"}, "no duration"),
    ({"id": 9, "title": "a", "duration_minutes": 60, "due_at": "2030-01-09T11:30:00+00:00"}, "no free time"),
    ({"id": 9, "title": "a", "duration_minutes": 60}, "no free time"),
])
def test_unplaced_reasons(task, expected):
    plan = cpw.build_week_plan([], [], [task], "Asia/Kolkata", PREFS, now=NOW)
    assert expected in plan["unplaced"][0]["reason"]
    assert plan["blocks"] == [] and "Press Confirm" not in plan["text"]


def _patch_stream(monkeypatch, tasks=OPEN_TASKS, scheduled=SCHEDULED, unassigned=UNASSIGNED):
    """Patch DB-facing parts only; the model client and the orchestrator must never be called."""
    from backend.dependencies import rate_limit
    from backend.main import app

    monkeypatch.setitem(app.dependency_overrides, rate_limit, lambda: None)  # no DB needed for the limiter
    pool = MagicMock()
    monkeypatch.setattr("backend.services.chat_stream._resolve_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr(cpw, "_load_open_tasks", AsyncMock(return_value=[dict(t) for t in tasks]))
    monkeypatch.setattr("backend.skills.handlers.calendar.handle_propose_schedule",
                        AsyncMock(return_value={"data": {"scheduled": [dict(s) for s in scheduled], "unassigned": list(unassigned)}}))
    monkeypatch.setattr("backend.agents.schedule_deterministic.fetch_saved_preferences", AsyncMock(return_value=PREFS))
    for name in ("handle_chat_preferences_stream", "handle_chat_extra_actions_stream", "load_candidate_profile_context"):
        monkeypatch.setattr(f"backend.services.chat_stream.{name}", AsyncMock(return_value=None))
    monkeypatch.setattr("backend.services.chat_followup_edit.handle_chat_followup_edit_stream", AsyncMock(return_value=None))
    persisted = MagicMock()
    monkeypatch.setattr("backend.services.chat_stream._schedule_stream_persistence", persisted)
    model = MagicMock()
    model.chat.completions.create = AsyncMock(side_effect=AssertionError("model called"))
    monkeypatch.setattr("backend.services.chat_stream._get_stream_client", lambda _s: model)
    orch = AsyncMock(side_effect=AssertionError("orchestrator called"))
    monkeypatch.setattr("backend.orchestrator.handle_message", orch)
    return model, orch, persisted


async def _stream(client, message):
    _, token = generate_guest_token()
    events = []
    async with client.stream("POST", "/api/chat/stream", json={"message": message, "tz": "Asia/Kolkata"},
                             headers={"x-guest-token": token}, timeout=30.0) as resp:
        assert resp.status_code == 200
        async for line in resp.aiter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    text = "".join(e.get("value", "") for e in events if e.get("type") == "token")
    return text, [e for e in events if e.get("type") == "done"][-1]


@pytest.mark.asyncio
async def test_stream_plan_my_week_three_tasks_and_no_model_call(client: AsyncClient, monkeypatch):
    model, orch, persisted = _patch_stream(monkeypatch)
    register = AsyncMock(side_effect=lambda pool, owner, conv, goal, blocks: {"tool": "commit_schedule", "args": {"assignments": blocks}})
    monkeypatch.setattr(cpw, "_register_commit_card", register)
    text, done = await _stream(client, "plan my week")

    model.chat.completions.create.assert_not_called()
    orch.assert_not_called()
    assert done["skill_used"] == "agent"
    assert "| Finish report | Mon Jan 7 | 9:00 AM - 10:00 AM | Asia/Kolkata (IST) |" in text
    assert "| lab report | Mon Jan 7 | 10:15 AM - 12:15 PM | Asia/Kolkata (IST) |" in text
    assert "Could not place:" in text and "- yoga (45 min, due Mon 7:00 AM): before work hours" in text
    assert "| yoga" not in text and "Say 'commit this plan'" not in text
    assert 'reply "commit this plan"' in text
    assert done["pending_action"] == {"action": "commit_schedule", "count": 2}
    commit = done["data"]["confirm_request"]["args"]["assignments"]
    assert [(b["title"], b["scheduled_start"], b["scheduled_end"]) for b in commit] == [
        ("Finish report", SCHEDULED[0]["scheduled_start"], SCHEDULED[0]["scheduled_end"]),
        ("lab report", SCHEDULED[1]["scheduled_start"], SCHEDULED[1]["scheduled_end"]),
    ]
    assert [u["title"] for u in done["data"]["unplaced"]] == ["yoga"]
    persisted.assert_called_once()


@pytest.mark.asyncio
async def test_stream_plan_is_identical_on_repeat(client: AsyncClient, monkeypatch):
    _patch_stream(monkeypatch)
    monkeypatch.setattr(cpw, "_register_commit_card", AsyncMock(return_value={"tool": "commit_schedule", "args": {}}))
    first, _ = await _stream(client, "plan my week")
    second, _ = await _stream(client, "plan my week")
    assert first == second


@pytest.mark.asyncio
async def test_stream_no_open_tasks(client: AsyncClient, monkeypatch):
    _patch_stream(monkeypatch, tasks=[], scheduled=[], unassigned=[])
    text, done = await _stream(client, "plan my week")
    assert text == cpw.NO_TASKS_REPLY
    assert "pending_action" not in done


@pytest.mark.asyncio
async def test_stream_nothing_placed_has_no_confirm_card(client: AsyncClient, monkeypatch):
    _patch_stream(monkeypatch, tasks=OPEN_TASKS[2:], scheduled=[], unassigned=UNASSIGNED)
    register = AsyncMock()
    monkeypatch.setattr(cpw, "_register_commit_card", register)
    text, done = await _stream(client, "plan my week")
    assert "Could not place:" in text and "yoga" in text and "Press Confirm" not in text
    assert "pending_action" not in done
    register.assert_not_called()


@pytest.mark.asyncio
async def test_commit_card_payload_equals_visible_blocks(monkeypatch):
    saved = {}
    monkeypatch.setattr("backend.agent_pending.register_pending_action", AsyncMock(return_value="act_1"))
    monkeypatch.setattr("backend.agent_persistence.save_agent_run",
                        AsyncMock(side_effect=lambda *a, **k: saved.update(args=a, kwargs=k)))
    plan = cpw.build_week_plan(SCHEDULED, UNASSIGNED, OPEN_TASKS, "Asia/Kolkata", PREFS, now=NOW)
    card = await cpw._register_commit_card(MagicMock(), "guest-1", "conv-1", "plan my week", plan["blocks"])
    assert card["args"]["assignments"] == plan["blocks"]
    pending = saved["args"][6]
    assert pending == [{"action_id": "act_1", "tool": "commit_schedule", "args": card["args"]}]
    assert saved["args"][3] == "paused" and saved["kwargs"]["conversation_id"] == "conv-1"
    from backend.router_helpers import is_schedule_or_agent_intent
    assert is_schedule_or_agent_intent("commit this plan")  # confirm path still goes to the agent
