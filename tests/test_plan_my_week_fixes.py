"""Plan-my-week fixes: stored lengths win, unplaced tasks are named, week heading, confirm card, offline facts."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from backend.agent_types import AgentStep
from backend.agents.schedule_plan_fixes import (
    append_unplaced, describe_unplaced_line, enforce_stored_durations, retitle_week_plan,
)
from backend.dependencies import generate_guest_token
from backend.services.user_timezone import resolve_zone

KOLKATA = resolve_zone("Asia/Kolkata")
# Monday 2030-01-07: 09:00 IST = 03:30Z, due 5 PM IST = 11:30Z, yoga due 7 AM IST = 01:30Z.
LLM_BLOCK = {"task_id": 1, "title": "Finish report", "domain": "general", "priority": "high",
             "scheduled_start": "2030-01-07T03:30:00+00:00", "scheduled_end": "2030-01-07T07:30:00+00:00"}
REAL = {
    1: {"id": 1, "title": "Finish report", "domain": "general", "priority": "high", "duration_minutes": 60,
        "due_date": "2030-01-07", "due_at": "2030-01-07T11:30:00+00:00"},
    2: {"id": 2, "title": "yoga", "domain": "general", "priority": "medium", "duration_minutes": 45,
        "due_date": "2030-01-07", "due_at": "2030-01-07T01:30:00+00:00"},
}
YOGA_UNPLACED = {"task_id": 2, "title": "yoga", "priority": "medium", "duration_minutes": 45,
                 "due_date": "2030-01-07 01:30:00+00:00", "reason": "Cannot be scheduled before deadline with current calendar load."}


@pytest.fixture(autouse=True)
def _agent_path_only(monkeypatch):
    """These tests cover the agent path; the deterministic plan route has its own tests."""
    monkeypatch.setattr("backend.services.chat_plan_week.is_plan_week_intent", lambda _m: False)


def test_enforce_stored_durations_uses_stored_length_and_keeps_start():
    out = enforce_stored_durations([LLM_BLOCK], REAL)
    assert out[0]["scheduled_start"] == LLM_BLOCK["scheduled_start"]
    assert out[0]["scheduled_end"].startswith("2030-01-07T04:30:00")
    assert LLM_BLOCK["scheduled_end"].startswith("2030-01-07T07:30")  # input not mutated


def test_enforce_stored_durations_leaves_unknown_tasks_alone():
    block = {**LLM_BLOCK, "task_id": 99}
    assert enforce_stored_durations([block], REAL)[0]["scheduled_end"] == LLM_BLOCK["scheduled_end"]
    no_dur = {1: {**REAL[1], "duration_minutes": None}}
    assert enforce_stored_durations([LLM_BLOCK], no_dur)[0]["scheduled_end"] == LLM_BLOCK["scheduled_end"]


def test_enforce_handles_start_end_keys():
    out = enforce_stored_durations([{"task_id": 1, "start": "2030-01-07T03:30:00+00:00", "end": "2030-01-07T07:30:00+00:00"}], REAL)
    assert out[0]["end"].startswith("2030-01-07T04:30:00")


def test_unplaced_line_names_task_and_reason():
    line = describe_unplaced_line(YOGA_UNPLACED, KOLKATA, "09:00")
    assert line == (
        "Could not place: yoga (45 min, due Mon 7:00 AM) - due before your working hours start at 9:00 AM. "
        "Move its due time or tell me to allow early hours."
    )


def test_unplaced_line_for_a_task_that_just_does_not_fit():
    u = {"task_id": 3, "title": "Essay", "duration_minutes": 120, "due_date": "2030-01-07 11:30:00+00:00"}
    line = describe_unplaced_line(u, KOLKATA, "09:00")
    assert line.startswith("Could not place: Essay (2 h, due Mon 5:00 PM) - no free 2 h slot")


def test_append_unplaced_dedupes_and_is_noop_when_empty():
    out = append_unplaced("Plan.", [YOGA_UNPLACED, YOGA_UNPLACED], KOLKATA)
    assert out.count("Could not place: yoga") == 1
    assert append_unplaced("Plan.", [], KOLKATA) == "Plan."


def test_week_heading_says_next_7_days():
    text = "Intro\n\n### Schedule Plan (Mon Nov 30 - Tue Dec 1)\n| a |"
    assert "### Schedule Plan (next 7 days)" in retitle_week_plan(text, "plan my week")
    assert retitle_week_plan(text, "plan tomorrow") == text


def _fake_agent(monkeypatch, blocks, unplaced):
    """Agent that proposes `blocks` and runs the real synthesis + commit gate code."""
    from backend.agents import schedule_deterministic as sd

    async def fake_fetch(pool, user_id, task_ids=None, include_demo=False):
        return {k: dict(v) for k, v in REAL.items() if not task_ids or k in task_ids}

    async def fake_prefs(pool, user_id):
        return {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "buffer_minutes": 15}

    async def fake_run_agent(**kwargs):
        reply, bl, steps, _ = await sd.handle_agent_schedule_synthesis(
            "Here is your plan.", kwargs["goal"], blocks, MagicMock(), "alice@example.com", "run1", 1, unplaced,
        )
        for s in steps:
            yield s
        yield AgentStep(type="synthesize", content=reply, metadata={"scheduled": bl})
        yield AgentStep(type="done", content="")

    monkeypatch.setattr("backend.agent.run_agent", fake_run_agent)
    monkeypatch.setattr(sd, "fetch_real_tasks_for_schedule", fake_fetch)
    monkeypatch.setattr(sd, "fetch_saved_preferences", fake_prefs)
    monkeypatch.setattr("backend.agent_pending.register_pending_action", AsyncMock(return_value="act_1"))
    monkeypatch.setattr("backend.orchestrator.route_message", AsyncMock(return_value=("agent", {"goal": "plan my week"}, "")))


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
    done = [e for e in events if e.get("type") == "done"][-1]
    return text, done


@pytest.mark.asyncio
async def test_stream_plan_my_week_uses_stored_duration_names_unplaced_and_offers_confirm(client: AsyncClient, monkeypatch):
    _fake_agent(monkeypatch, [dict(LLM_BLOCK)], [YOGA_UNPLACED])
    text, done = await _stream(client, "plan my week")

    assert "9:00-10:00 AM" in text and "1:00 PM" not in text  # 60 min, not the 4 h block
    assert "next 7 days" in text
    assert "Could not place: yoga (45 min, due Mon 7:00 AM) - due before your working hours start at 9:00 AM." in text
    data = done["data"]
    assert done["pending_action"] == {"action": "commit_schedule", "count": 1}
    commit = data["confirm_request"]["args"]["assignments"]
    assert commit[0]["scheduled_end"].startswith("2030-01-07T04:30:00")


@pytest.mark.asyncio
async def test_stream_plan_with_only_unplaced_task_still_lists_it(client: AsyncClient, monkeypatch):
    _fake_agent(monkeypatch, [], [YOGA_UNPLACED])
    monkeypatch.setattr(
        "backend.skills.handlers.calendar.handle_propose_schedule",
        AsyncMock(return_value={"data": {"scheduled": [], "unassigned": [YOGA_UNPLACED]}}),
    )
    text, _ = await _stream(client, "plan my week")
    assert "Could not place: yoga" in text


@pytest.mark.asyncio
async def test_model_commit_schedule_call_gets_stored_duration(monkeypatch):
    from backend.agents import schedule_deterministic as sd
    from backend.agents.schedule_plan_fixes import normalize_commit_args

    async def fake_fetch(pool, user_id, task_ids=None, include_demo=False):
        return {k: dict(v) for k, v in REAL.items()}

    monkeypatch.setattr(sd, "fetch_real_tasks_for_schedule", fake_fetch)
    args = await normalize_commit_args(MagicMock(), "alice@example.com", {"assignments": [dict(LLM_BLOCK)], "rationale": "x"})
    assert args["assignments"][0]["scheduled_end"].startswith("2030-01-07T04:30:00")
    assert args["rationale"] == "x"


def test_commit_phrases_route_to_agent():
    from backend.router_helpers import is_schedule_or_agent_intent

    for phrase in ("commit this plan", "Commit this plan.", "commit plan"):
        assert is_schedule_or_agent_intent(phrase)


def test_chat_list_renders_commit_schedule_confirm_button():
    src = (Path(__file__).resolve().parents[1] / "frontend/src/components/chat/ChatMessageList.jsx").read_text(encoding="utf-8")
    assert "pendingKind === 'commit_schedule'" in src
    assert '"commit this plan"' in src


# ---------------------------------------------------------------- 4. offline current facts
def test_offline_facts_offers_no_actions():
    from backend.services.chat_offline_facts import offline_current_facts_text

    text = (
        "The latest version of Python is 3.13.1. I'll note it in your watchlist. "
        "I can schedule a check-in to look again later. Python is a language."
    )
    out = offline_current_facts_text(text)
    low = out.lower()
    assert out.startswith("I can't check online right now")
    assert "watchlist" not in low and "check-in" not in low and "3.13" not in out
    assert "official" in low


def test_offline_facts_daily_limit_uses_shared_message():
    from backend.services.chat_offline_facts import offline_current_facts_text
    from backend.services.tavily_messages import TAVILY_LIMIT_MESSAGE

    out = offline_current_facts_text("I'll remind you to check back tomorrow.", reason="budget")
    assert out == TAVILY_LIMIT_MESSAGE
    out2 = offline_current_facts_text("Python 3.13.1 is the latest.", reason="budget")
    assert out2 == TAVILY_LIMIT_MESSAGE


@pytest.mark.asyncio
async def test_web_fallback_records_daily_limit_reason(monkeypatch):
    from unittest.mock import patch

    from backend.services.chat_stream_extras import run_web_fallback
    from backend.services.tavily_messages import web_failure_reason

    async def limited(args, pool):
        return {"success": False, "data": {"reason": "budget"}, "response": "limit"}

    monkeypatch.setattr("backend.skills.handlers.web.handle_search_web", limited)
    with patch("backend.services.tavily.tavily_available", return_value=True):
        assert await run_web_fallback("latest version of Python", None) is None
    assert web_failure_reason.get() == "budget"
