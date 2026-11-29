"""Plan follow-ups: commit payload equals the visible plan, unplaced tasks named, offline facts honest, IST label."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient

from backend.agent_types import AgentStep
from backend.agents.schedule_plan_fixes import filter_commit_blocks, reconcile_commit
from backend.dependencies import generate_guest_token

PREFS = {"work_start_time": "09:00:00", "work_end_time": "18:00:00", "work_days": [1, 2, 3, 4, 5], "buffer_minutes": 15}
# Monday 2030-01-07 (IST = UTC+5:30).
REPORT = {"task_id": 1, "title": "Finish report", "scheduled_start": "2030-01-07T03:30:00+00:00",
          "scheduled_end": "2030-01-07T04:30:00+00:00"}
YOGA_BLOCK = {"task_id": 2, "title": "yoga", "scheduled_start": "2030-01-06T23:30:00+00:00",
              "scheduled_end": "2030-01-07T00:15:00+00:00", "rationale": "Scheduled yoga early morning"}  # 5:00-5:45 IST
YOGA_EARLY = {**YOGA_BLOCK, "scheduled_start": "2030-01-07T01:30:00+00:00", "scheduled_end": "2030-01-07T02:15:00+00:00"}  # 7:00-7:45 IST
LAB_LATE = {"task_id": 3, "title": "write lab report", "scheduled_start": "2030-01-09T14:00:00+00:00",
            "scheduled_end": "2030-01-09T16:00:00+00:00"}  # Wed 19:30-21:30 IST, after 6 PM due
REAL = {
    1: {"id": 1, "title": "Finish report", "domain": "general", "priority": "high", "duration_minutes": 60,
        "due_date": "2030-01-07", "due_at": "2030-01-07T11:30:00+00:00"},
    2: {"id": 2, "title": "yoga", "domain": "general", "priority": "medium", "duration_minutes": 45,
        "due_date": "2030-01-07", "due_at": "2030-01-07T01:30:00+00:00"},
    3: {"id": 3, "title": "write lab report", "domain": "general", "priority": "medium", "duration_minutes": 120,
        "due_date": "2030-01-09", "due_at": "2030-01-09T12:30:00+00:00"},
}
YOGA_UNPLACED = {"task_id": 2, "title": "yoga", "priority": "medium", "duration_minutes": 45,
                 "due_date": "2030-01-07 01:30:00+00:00", "reason": "Cannot be scheduled before deadline."}
INVENTED = "Yoga fits nicely at dawn and this plan is perfect. Enjoy!"


@pytest.fixture(autouse=True)
def _agent_path_only(monkeypatch):
    """These tests cover the agent path; the deterministic plan route has its own tests."""
    monkeypatch.setattr("backend.services.chat_plan_week.is_plan_week_intent", lambda _m: False)


def test_filter_drops_outside_hours_after_due_and_unscheduled_tasks():
    kept, dropped = filter_commit_blocks([REPORT, YOGA_EARLY, LAB_LATE], REAL, PREFS, "Asia/Kolkata", [REPORT], [YOGA_UNPLACED])
    assert [b["task_id"] for b in kept] == [1]
    assert {b["task_id"] for b in dropped} == {2, 3}


def test_filter_without_scheduler_output_still_checks_hours_and_due_times():
    kept, dropped = filter_commit_blocks([REPORT, YOGA_EARLY], REAL, PREFS, "Asia/Kolkata")
    assert [b["task_id"] for b in kept] == [1] and [b["task_id"] for b in dropped] == [2]


def test_filter_drops_block_for_task_the_scheduler_did_not_place_even_if_valid():
    valid_lab = {**LAB_LATE, "scheduled_start": "2030-01-09T05:30:00+00:00", "scheduled_end": "2030-01-09T07:30:00+00:00"}
    assert filter_commit_blocks([valid_lab], REAL, PREFS, "Asia/Kolkata")[1] == []
    kept, dropped = filter_commit_blocks([valid_lab], REAL, PREFS, "Asia/Kolkata", [REPORT], [])
    assert kept == [] and dropped == [valid_lab]


@pytest.mark.asyncio
async def test_reconcile_commit_removes_invented_block_and_names_it_unplaced(monkeypatch):
    from backend.agents import schedule_deterministic as sd

    monkeypatch.setattr(sd, "fetch_real_tasks_for_schedule", AsyncMock(return_value={k: dict(v) for k, v in REAL.items()}))
    monkeypatch.setattr(sd, "fetch_saved_preferences", AsyncMock(return_value=PREFS))
    args, unplaced = await reconcile_commit(
        MagicMock(), "alice@example.com", {"assignments": [dict(REPORT), dict(YOGA_EARLY)], "rationale": "x"}, [REPORT], [],
    )
    assert [a["task_id"] for a in args["assignments"]] == [1] and args["rationale"] == "x"
    assert [u["title"] for u in unplaced] == ["yoga"] and unplaced[0]["duration_minutes"] == 45


def _fake_model_commit(monkeypatch, model_blocks, scheduled, unassigned, model_text=INVENTED):
    """Real run_agent confirm-gate path: the model proposes `model_blocks`; scheduler result is `scheduled`/`unassigned`."""
    from backend.agents import schedule_deterministic as sd
    from backend.agents import schedule_plan_fixes as pf

    async def fake_fetch(pool, user_id, task_ids=None, include_demo=False):
        return {k: dict(v) for k, v in REAL.items() if not task_ids or k in task_ids}

    async def fake_run_agent(**kwargs):
        args, unplaced = await pf.reconcile_commit(
            MagicMock(), kwargs["user_id"], {"assignments": [dict(b) for b in model_blocks]}, scheduled, unassigned,
        )
        yield AgentStep(type="confirm_request", content=model_text, tool_name="commit_schedule", tool_args=args,
                        metadata=pf.confirm_metadata(None, "commit_schedule", unplaced))
        yield AgentStep(type="done", content="")

    monkeypatch.setattr("backend.agent.run_agent", fake_run_agent)
    monkeypatch.setattr(sd, "fetch_real_tasks_for_schedule", fake_fetch)
    monkeypatch.setattr(sd, "fetch_saved_preferences", AsyncMock(return_value=PREFS))
    monkeypatch.setattr("backend.orchestrator.route_message", AsyncMock(return_value=("agent", {"goal": "plan my week"}, "")))


async def _stream(client, message, tz="Asia/Calcutta"):
    _, token = generate_guest_token()
    events = []
    async with client.stream("POST", "/api/chat/stream", json={"message": message, "tz": tz},
                             headers={"x-guest-token": token}, timeout=30.0) as resp:
        assert resp.status_code == 200
        async for line in resp.aiter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    text = "".join(e.get("value", "") for e in events if e.get("type") == "token")
    return text, [e for e in events if e.get("type") == "done"][-1]


@pytest.mark.asyncio
async def test_stream_commit_payload_equals_visible_blocks_and_yoga_is_named(client: AsyncClient, monkeypatch):
    _fake_model_commit(monkeypatch, [REPORT, YOGA_EARLY, LAB_LATE], [REPORT], [YOGA_UNPLACED])
    text, done = await _stream(client, "plan my week")

    commit = done["data"]["confirm_request"]["args"]["assignments"]
    assert [a["task_id"] for a in commit] == [1]
    assert "Finish report" in text and "9:00-10:00 AM" in text
    assert "Could not place: yoga (45 min, due Mon 7:00 AM) - due before your working hours start at 9:00 AM." in text
    assert "Could not place: write lab report" in text  # model block after its due time was dropped, task still named
    assert "7:00" not in text.replace("due Mon 7:00 AM", "")  # no yoga slot shown
    assert "Enjoy" not in text and "perfect" not in text  # model prose is not shown
    assert done["pending_action"] == {"action": "commit_schedule", "count": 1}


@pytest.mark.asyncio
async def test_stream_when_every_block_is_invalid_there_is_nothing_to_confirm(client: AsyncClient, monkeypatch):
    _fake_model_commit(monkeypatch, [YOGA_EARLY], [], [YOGA_UNPLACED])
    text, done = await _stream(client, "plan my week")
    assert "Could not place: yoga" in text
    assert "confirm_request" not in done["data"] and "pending_action" not in done


@pytest.mark.asyncio
async def test_synthesis_path_discards_model_prose_for_plan_answers(monkeypatch):
    from backend.agents import schedule_deterministic as sd

    monkeypatch.setattr(sd, "fetch_real_tasks_for_schedule", AsyncMock(return_value={1: dict(REAL[1]), 2: dict(REAL[2])}))
    monkeypatch.setattr(sd, "fetch_saved_preferences", AsyncMock(return_value=PREFS))
    monkeypatch.setattr("backend.agent_pending.register_pending_action", AsyncMock(return_value="a1"))
    reply, blocks, steps, _ = await sd.handle_agent_schedule_synthesis(
        "You have 3 blocks including yoga at 6 AM. Great job!", "plan my week", [dict(REPORT)], MagicMock(),
        "alice@example.com", "run1", 1, [YOGA_UNPLACED],
    )
    assert "Great job" not in reply and "6 AM" not in reply
    assert "Finish report" in reply and "Could not place: yoga" in reply
    assert steps[0].tool_args["assignments"] == blocks


# ---------------------------------------------------------------- 3. current facts fallback
def test_offline_fallback_is_only_the_honest_message_for_budget_limit():
    from backend.services.chat_offline_facts import offline_current_facts_text
    from backend.services.tavily_messages import TAVILY_LIMIT_MESSAGE

    text = TAVILY_LIMIT_MESSAGE + " This update includes faster startup times, pattern-matching enhancements and a new JIT."
    out = offline_current_facts_text(text, reason="budget")
    assert out.startswith(TAVILY_LIMIT_MESSAGE)
    assert "startup" not in out and "pattern" not in out and "JIT" not in out
    assert "official" in out.lower()


def test_offline_fallback_without_budget_reason_is_also_only_the_fallback():
    from backend.services.chat_offline_facts import OFFLINE_HEAD, offline_current_facts_text

    out = offline_current_facts_text("Python 3.14 is out. This update includes faster startup times.")
    assert out.startswith(OFFLINE_HEAD) and "startup" not in out and "3.14" not in out


# ---------------------------------------------------------------- 4. display zone
def test_display_zone_name_maps_legacy_alias_only():
    from backend.services.user_timezone import display_zone_name

    assert display_zone_name("Asia/Calcutta") == "Asia/Kolkata"
    assert display_zone_name("Asia/Kolkata") == "Asia/Kolkata"
    assert display_zone_name("America/New_York") == "America/New_York"
    assert display_zone_name(None) is None


def test_due_label_and_tool_reply_show_canonical_zone():
    from datetime import date, datetime, timezone

    from backend.persona import format_tool_response
    from backend.services.task_time import format_due_label

    label = format_due_label(date(2030, 1, 7), datetime(2030, 1, 7, 11, 30, tzinfo=timezone.utc), "Asia/Calcutta")
    assert label == "Mon Jan 7, 5:00 PM (Asia/Kolkata)"
    reply = format_tool_response("add_task", {"title": "x", "due_date": "2030-01-07", "timezone": "Asia/Calcutta"})
    assert "Asia/Kolkata" in reply and "Calcutta" not in reply
