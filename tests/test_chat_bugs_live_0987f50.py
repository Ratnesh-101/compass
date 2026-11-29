"""Regressions for the chat bugs found in the live verification of commit 0987f50."""

import time
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.memory.chat_pending import EXPIRED_NOTICE, PENDING_TTL_MINUTES
from backend.memory.db import get_pool
from backend.services.task_intake import PREVIEW_EXPIRY_MINUTES, handle_intake_preview

MULTI = ("add tasks: yoga 45m due 7 AM tomorrow, Finish report 1h due tomorrow 5pm, "
         "lab report 2h due Wednesday 6pm")


async def _clean(pool, user):
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM chat_pending_actions WHERE owner_identity = $1", user)


async def _preview(user, conv, message, items=None):
    pool = await get_pool()
    return await handle_intake_preview(
        message=message, conv_id=conv, owner_identity=user, user_id=user, guest_id=None,
        persist=False, active_pool=pool, start_time=time.perf_counter(), items=items,
    )


# ---- 1. one TTL for every confirmation card ---------------------------------------------------

def test_expired_notice_states_the_real_ttl():
    assert PREVIEW_EXPIRY_MINUTES == PENDING_TTL_MINUTES == 30
    assert f"expired after {PENDING_TTL_MINUTES} minutes" in EXPIRED_NOTICE


@pytest.mark.asyncio
async def test_add_task_card_lives_as_long_as_delete_cards():
    user, conv = "test_user_q_ttl", "conv-q-ttl"
    pool = await get_pool()
    await _clean(pool, user)
    try:
        res = await _preview(user, conv, "add task submit DBMS assignment due friday 11pm")
        assert res["success"] is True
        async with pool.acquire() as conn:
            exp = await conn.fetchval(
                "SELECT expires_at FROM chat_pending_actions WHERE owner_identity = $1 AND status = 'pending'", user)
        life = exp - datetime.now(timezone.utc)
        assert timedelta(minutes=PENDING_TTL_MINUTES - 1) < life <= timedelta(minutes=PENDING_TTL_MINUTES + 1)
    finally:
        await _clean(pool, user)


# ---- 2. durations and per-item domain ---------------------------------------------------------

@pytest.mark.parametrize("raw,title,minutes", [
    ("yoga 45m", "yoga", 45), ("Finish report 1h", "Finish report", 60), ("lab report 2h", "lab report", 120),
    ("study 1.5h", "study", 90), ("gym for 90 min", "gym", 90), ("Room 101", "Room 101", None),
])
def test_split_duration(raw, title, minutes):
    from backend.services.task_duration import split_duration

    assert split_duration(raw) == (title, minutes)


def _by_title(res):
    return {i["title"]: i for i in res["data"]["pending_action"]["items"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("model_items", [
    None,  # deterministic parse only
    [  # the model kept the durations in the titles and guessed one domain for the whole batch
        {"title": "yoga 45m", "domain": "coursework", "priority": "medium", "duration_minutes": None, "due_text": "7 AM tomorrow"},
        {"title": "Finish report 1h", "domain": "coursework", "priority": "medium", "duration_minutes": None, "due_text": "tomorrow 5pm"},
        {"title": "lab report 2h", "domain": "coursework", "priority": "medium", "duration_minutes": None, "due_text": "Wednesday 6pm"},
    ],
])
async def test_durations_are_parsed_and_domains_are_per_item(model_items):
    user, conv = "test_user_q_dur", "conv-q-dur"
    pool = await get_pool()
    await _clean(pool, user)
    try:
        items = _by_title(await _preview(user, conv, MULTI, items=model_items))
        assert set(items) == {"yoga", "Finish report", "lab report"}
        assert [items[t]["duration_minutes"] for t in ("yoga", "Finish report", "lab report")] == [45, 60, 120]
        assert items["yoga"]["domain"] == "general"
        assert items["lab report"]["domain"] == "coursework"
    finally:
        await _clean(pool, user)


# ---- 3. daily web-search limit: only the unified message ---------------------------------------

def test_budget_offline_reply_is_only_the_limit_message():
    from backend.services.chat_offline_facts import offline_current_facts_text
    from backend.services.tavily_messages import TAVILY_LIMIT_MESSAGE

    out = offline_current_facts_text("The latest Python version is 3.13.1.", reason="budget")
    assert out == TAVILY_LIMIT_MESSAGE
    assert "can't confirm the current version" not in out and "release page" not in out


# ---- 4. feasibility arithmetic uses one capacity figure ---------------------------------------

def _plan(model_keep_all: bool):
    from backend.agents.feasibility import FeasibilityVerdict, TaskLoad, TriagePlan

    loads = [
        TaskLoad(task_id=1, title="DBMS assignment", priority="urgent", due_date="2026-12-04", estimated_hours=4),
        TaskLoad(task_id=2, title="Finish report", priority="medium", due_date="2026-12-01", estimated_hours=4),
        TaskLoad(task_id=3, title="Read novel", priority="low", due_date="2026-12-10", estimated_hours=2),
        TaskLoad(task_id=4, title="Clean desk", priority="low", estimated_hours=2),
    ]
    verdict = FeasibilityVerdict(verdict="INFEASIBLE", demand_hours=12, capacity_hours=10, utilisation_pct=150.0)
    keep = loads if model_keep_all else []
    return TriagePlan(keep=keep, defer=[], drop=[], verdict=verdict), loads


def test_feasibility_numbers_are_consistent_and_cuts_are_named():
    from backend.agents.feasibility_balance import normalize_plan
    from backend.agents.feasibility_format import format_feasibility_summary

    plan, _ = _plan(model_keep_all=True)
    normalize_plan(plan, 2.5 * 4)
    v = plan.verdict
    assert (v.demand_hours, v.capacity_hours, v.utilisation_pct, v.overcommit_hours) == (12, 10, 120.0, 2)
    assert [t.title for t in plan.keep] == ["DBMS assignment", "Finish report", "Read novel"]
    assert [t.title for t in plan.defer + plan.drop] == ["Clean desk"]
    text = format_feasibility_summary(plan, days=2.5, hours_per_day=4.0)
    assert "10h available" in text and "120.0% utilisation" in text and "2.0h over" in text
    assert "150" not in text and "usable focus" not in text and "8h" not in text
    assert "2.5 x 4h = 10h" in text
    assert '"Clean desk"' in text


def test_feasibility_buckets_never_empty_when_tasks_exist():
    from backend.agents.feasibility_balance import normalize_plan

    plan, loads = _plan(model_keep_all=False)  # the model returned empty lists
    normalize_plan(plan, 10.0, loads)
    assert plan.keep and (plan.defer or plan.drop)
    assert len(plan.keep) + len(plan.defer) + len(plan.drop) == 4


def test_arithmetic_verdict_has_no_hidden_discount():
    from backend.agents.feasibility import _arithmetic_verdict

    v = _arithmetic_verdict(12.0, 10.0)
    assert v.utilisation_pct == 120.0 and v.overcommit_hours == 2.0


# ---- 5. "add task ..." always routes to add_task ----------------------------------------------

def _tool_response(name, args):
    call = MagicMock()
    call.function.name = name
    call.function.arguments = args
    msg = MagicMock(tool_calls=[call], content="")
    return MagicMock(choices=[MagicMock(message=msg, finish_reason="tool_calls")], usage=None)


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "add task: urgent submit DBMS assignment due friday 11pm",
    "task add karo: DBMS assignment friday 11pm",
    "new task: submit DBMS assignment due friday 11pm",
])
async def test_add_task_prefix_beats_the_model(message):
    from backend.router import route_message

    client = MagicMock()
    client.chat.completions.create = AsyncMock(return_value=_tool_response("query_tasks", '{"domain": "coursework"}'))
    with patch("backend.router.get_openai_client", return_value=client):
        for _ in range(5):
            skill, args, _text = await route_message(message)
            assert skill == "add_task"
            assert "DBMS assignment" in args["title"]


def test_add_task_prefix_detection():
    from backend.services.add_task_phrase import starts_with_add_task

    assert starts_with_add_task("Add tasks - a, b")
    assert starts_with_add_task("create task x") and starts_with_add_task("task add karo x")
    assert not starts_with_add_task("what tasks do I have") and not starts_with_add_task("added task?")
