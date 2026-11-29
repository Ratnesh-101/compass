"""Chat quality batch B: streaming internship scoring, plan-my-week, messy intake, watchlist
disambiguation, Hinglish times, no invented context, offline version scrub, feasibility wording.
No database: everything is patched or pure."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.models_radar import OpportunityOut, OpportunityStatus
from backend.routers import radar as radar_router
from backend.skills.handlers import radar as radar_handler
from backend.skills.handlers.radar import handle_query_internship_radar

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 1. streaming internship search
def _opp(idx, company, role, category=None):
    return OpportunityOut(
        id=idx, company_name=company, normalized_company=company.lower(), role_title=role, category=category,
        location="Bengaluru", official_application_url=f"https://example.com/apply/{idx}",
        canonical_url=f"https://example.com/{idx}", current_status=OpportunityStatus.OPEN_CONFIRMED,
        last_verified_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def install(monkeypatch):
    def _install(items):
        async def fake_profile(*_a, **_k):
            return None

        async def fake_recommended(*_a, **_k):
            return list(items)

        monkeypatch.setattr(radar_handler, "get_user_opportunity_profile", fake_profile)
        monkeypatch.setattr(radar_router, "recommended_for_user", fake_recommended)

    return _install


@pytest.mark.asyncio
async def test_streaming_short_tool_query_still_scored_from_user_message(install):
    """The model's tool call carries only 'internships'; the student's full message arrives as user_message."""
    items = [_opp(i, f"Co{i}", f"ML Engineer Intern {i}", "ai_ml") for i in range(1, 5)]
    items += [_opp(90, "Rubrik", "Payroll Industrial Trainee"), _opp(91, "Acme", "HR Talent Acquisition Intern")]
    install(items)
    res = await handle_query_internship_radar({
        "query": "internships", "user_message": "Find internships for a 3rd-year CSE student interested in ML",
    })
    assert "Rubrik" not in res["summary"] and "Talent Acquisition" not in res["summary"]
    assert res["data"]["count"] == 4


@pytest.mark.asyncio
async def test_streaming_category_alone_triggers_scoring_and_honest_few(install):
    install([_opp(1, "Acme", "ML Intern", "ai_ml"), _opp(2, "Rubrik", "Payroll Industrial Trainee")])
    res = await handle_query_internship_radar({"query": "internships", "category": "ai_ml"})
    assert "I found only 1 listing that matches" in res["summary"]
    assert "Rubrik" not in res["summary"]


@pytest.mark.asyncio
async def test_generic_query_for_cse_student_drops_hr_roles(install):
    install([_opp(1, "Acme", "Software Engineer Intern", "swe"), _opp(2, "Rubrik", "Payroll Industrial Trainee")])
    res = await handle_query_internship_radar({"query": "internships", "user_message": "any internships for a CSE student?"})
    assert "Rubrik" not in res["summary"] and "Acme" in res["summary"]


# ---------------------------------------------------------------- 2. plan my week
def _window(day_offset, start_h=9, end_h=18):
    from backend.services.scheduler import TimeWindow

    base = datetime(2030, 1, 7, tzinfo=timezone.utc) + timedelta(days=day_offset)  # a Monday
    return TimeWindow(base.replace(hour=start_h), base.replace(hour=end_h))


NOW = datetime(2030, 1, 7, 0, 0, tzinfo=timezone.utc)


def test_block_never_placed_after_due_time():
    from backend.services.scheduler import allocate_task_slots

    due = datetime(2030, 1, 8, 10, 0, tzinfo=timezone.utc)
    task = {"id": 1, "title": "Quiz prep", "duration_minutes": 60, "due_at": due, "due_date": due.date()}
    res = allocate_task_slots([task], [_window(i) for i in range(5)], buffer_minutes=0, now=NOW, tz_name="UTC",
                              spread_days=True)
    assert res["scheduled"]
    for s in res["scheduled"]:
        assert datetime.fromisoformat(s["scheduled_end"]) <= due


def test_due_time_earlier_than_any_window_is_reported_not_placed():
    from backend.services.scheduler import allocate_task_slots

    due = datetime(2030, 1, 7, 8, 0, tzinfo=timezone.utc)  # before the 09:00 window opens
    task = {"id": 7, "title": "Early report", "duration_minutes": 120, "due_at": due, "due_date": due.date()}
    res = allocate_task_slots([task], [_window(i) for i in range(3)], buffer_minutes=0, now=NOW, tz_name="UTC")
    assert res["scheduled"] == []
    assert [u["task_id"] for u in res["unassigned"]] == [7]


def test_blocks_spread_across_days_and_use_real_durations():
    from backend.services.scheduler import allocate_task_slots

    tasks = [
        {"id": 1, "title": "A", "duration_minutes": 90},
        {"id": 2, "title": "B", "duration_minutes": 150},
        {"id": 3, "title": "C", "duration_minutes": 45},
    ]
    res = allocate_task_slots(tasks, [_window(i) for i in range(5)], buffer_minutes=0, now=NOW, tz_name="UTC",
                              spread_days=True)
    days = {datetime.fromisoformat(s["scheduled_start"]).date() for s in res["scheduled"]}
    assert len(days) == 3
    lengths = {s["title"]: (datetime.fromisoformat(s["scheduled_end"]) - datetime.fromisoformat(s["scheduled_start"]))
               for s in res["scheduled"]}
    assert lengths == {"A": timedelta(minutes=90), "B": timedelta(minutes=150), "C": timedelta(minutes=45)}


def test_default_allocation_still_packs_earliest():
    from backend.services.scheduler import allocate_task_slots

    tasks = [{"id": i, "title": f"T{i}", "duration_minutes": 60} for i in (1, 2, 3)]
    res = allocate_task_slots(tasks, [_window(i) for i in range(3)], buffer_minutes=0, now=NOW, tz_name="UTC")
    assert len({datetime.fromisoformat(s["scheduled_start"]).date() for s in res["scheduled"]}) == 1


def test_unplaced_line_names_task_and_reason():
    from zoneinfo import ZoneInfo

    from backend.skills.handlers.calendar import describe_unplaced

    line = describe_unplaced({
        "task_id": 7, "title": "Early report", "duration_minutes": 120, "due_date": "2030-01-07T08:00:00+00:00",
        "reason": "Cannot be scheduled before deadline with current calendar load.",
    }, ZoneInfo("UTC"))
    assert "'Early report'" in line and "2h" in line and "could not be placed" in line and "due" in line.lower()


@pytest.mark.asyncio
async def test_propose_schedule_reports_unplaced_and_estimates_missing_durations(monkeypatch):
    from unittest.mock import AsyncMock

    from backend.skills.handlers.calendar import handle_propose_schedule

    class _Acq:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return None

    class _Pool:
        def acquire(self):
            return _Acq()

    past_due = datetime.now(timezone.utc) + timedelta(minutes=5)
    tasks = [
        {"id": 1, "title": "Soon thing", "priority": "high", "domain": "coursework", "status": "open",
         "due_date": past_due.date(), "due_at": past_due, "duration_minutes": 180},
        {"id": 2, "title": "Write the 3 hour report", "priority": "medium", "domain": "coursework",
         "status": "open", "due_date": None, "due_at": None, "duration_minutes": None},
    ]
    monkeypatch.setattr("backend.memory.structured.list_tasks", AsyncMock(return_value=tasks))
    monkeypatch.setattr("backend.memory.structured.get_scheduling_preferences", AsyncMock(return_value={
        "work_start_time": "00:00:00", "work_end_time": "23:59:00", "work_days": [1, 2, 3, 4, 5, 6, 7],
        "buffer_minutes": 0}))
    monkeypatch.setattr("backend.memory.structured.get_all_dependencies_map", AsyncMock(return_value={}))
    monkeypatch.setattr("backend.services.calendar.get_calendar_freebusy", AsyncMock(return_value=[]))
    res = await handle_propose_schedule({"user_id": "u1", "timezone": "UTC"}, _Pool())
    assert [u["title"] for u in res["data"]["unassigned"]] == ["Soon thing"]
    assert "'Soon thing'" in res["response"] and "could not be placed" in res["response"]
    sched = {s["title"]: s for s in res["data"]["scheduled"]}
    block = sched["Write the 3 hour report"]
    assert datetime.fromisoformat(block["scheduled_end"]) - datetime.fromisoformat(block["scheduled_start"]) == timedelta(hours=3)


# ---------------------------------------------------------------- 3. messy intake
def test_unparsable_fragment_is_reported_not_merged():
    from backend.services.task_intake_parse import parse_clauses

    items, unparsed = parse_clauses("dbms assignment friday 5pm, and then that thing, buy milk tomorrow")
    assert [i.title for i in items] == ["dbms assignment", "buy milk"]
    assert unparsed == ["then that thing"]
    assert all("thing" not in i.title for i in items)


def test_intake_invents_no_times_and_preview_says_could_not_parse():
    from backend.services.task_intake import _preview_items, _preview_text
    from backend.services.task_intake_parse import ParsedIntake, parse_clauses

    items, unparsed = parse_clauses("finish report tomorrow, call mom, then that thing, buy milk")
    assert all(i.due_time is None and not i.notes for i in items)
    parsed = ParsedIntake(tuple(items), len(items), (), tuple(unparsed))
    rows = _preview_items(parsed, "Asia/Kolkata")
    text = _preview_text(rows, parsed, "Asia/Kolkata")
    assert 'Could not parse: "then that thing"' in text
    assert "PM" not in text and "AM" not in text


def test_dangling_double_and_removed_from_title():
    from backend.services.task_intake_parse import parse_clauses

    items, _ = parse_clauses("add: dbms lab record friday, gym, 5 pm, laundry")
    assert all(" and and " not in i.title for i in items)


# ---------------------------------------------------------------- 4. watchlist disambiguation
def test_named_listing_is_first_among_many_ties():
    from backend.services.chat_extra_actions import match_opportunities

    items = [{"id": i, "company_name": "Paytm", "role_title": f"Role {i} Intern"} for i in range(1, 7)]
    items.append({"id": 99, "company_name": "Paytm", "role_title": "Payments Intern"})
    got = match_opportunities("Paytm Payments Intern", items)
    assert got and got[0]["id"] == 99


@pytest.mark.asyncio
async def test_disambiguation_text_has_no_confirm_and_lists_named_listing(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from backend.services import chat_extra_actions as cea

    items = [{"id": i, "company_name": "Paytm", "role_title": f"Role {i} Intern"} for i in range(1, 7)]
    items.append({"id": 99, "company_name": "Paytm", "role_title": "Payments Intern"})
    created = AsyncMock(side_effect=lambda *a, **kw: {"id": 5, "action": kw.get("action")})
    monkeypatch.setattr(cea, "get_active_chat_pending_action", AsyncMock(return_value=None))
    monkeypatch.setattr(cea, "get_all_opportunities", AsyncMock(return_value=(items, len(items))))
    monkeypatch.setattr(cea, "create_chat_pending_action", created)
    monkeypatch.setattr(cea.conversations, "get_or_create_conversation", AsyncMock(return_value="c1"))
    monkeypatch.setattr(cea.conversations, "add_message", AsyncMock())

    class _Acq:
        async def __aenter__(self):
            return MagicMock()

        async def __aexit__(self, *exc):
            return False

    pool = MagicMock()
    pool.acquire = lambda: _Acq()
    res = await cea.handle_chat_extra_actions_stream("Add Paytm intern to my watchlist", "c1", "o1", None, pool)
    assert res is not None
    text = res["response"]
    assert created.await_args.kwargs["action"] == "add_to_watchlist_disambiguation"
    assert text.startswith("Which one?")
    assert "1) " in text and "Paytm" in text
    assert "confirm" not in text.lower()


def test_frontend_hides_confirm_for_watchlist_disambiguation():
    src = (ROOT / "frontend/src/components/chat/ChatMessageList.jsx").read_text(encoding="utf-8")
    assert "pendingKind !== 'add_to_watchlist_disambiguation' && (" in src
    assert "pendingKind === 'add_to_watchlist' || pendingKind === 'add_to_watchlist_disambiguation'" not in src


# ---------------------------------------------------------------- 5. Hinglish, invented context, offline versions
@pytest.mark.parametrize("text,expected", [
    ("subah 8 baje", "08:00"), ("shaam 6 baje", "18:00"), ("raat 9 baje", "21:00"),
    ("8 baje subah", "08:00"), ("raat 12 baje", "00:00"), ("dopahar 2 baje", "14:00"),
])
def test_hinglish_times(text, expected):
    from backend.router_helpers import _parse_time

    assert _parse_time(text)[0] == expected


def test_bare_baje_is_not_guessed():
    from backend.router_helpers import _parse_time

    assert _parse_time("6 baje") == (None, None)


def test_hinglish_clause_keeps_time_out_of_title_and_resolves_tomorrow():
    from backend.services.task_intake_parse import parse_clauses
    from backend.services.task_time import resolve_due

    items, un = parse_clauses("gym kal subah 8 baje aur dbms assignment parso shaam 6 baje")
    assert not un
    assert [(i.title, i.due_time) for i in items] == [("gym", "08:00"), ("dbms assignment", "18:00")]
    due = resolve_due(items[0].due_text, "Asia/Kolkata")
    assert due.due_at is not None and due.due_at.hour == 2 and due.due_at.minute == 30  # 08:00 IST in UTC


def test_persona_does_not_invent_hackathons():
    from backend.persona import PERSONA_CORE_INSTRUCTIONS

    assert "juggling hackathons" not in PERSONA_CORE_INSTRUCTIONS
    assert "unless it appears in the user's saved data" in PERSONA_CORE_INSTRUCTIONS


def test_plan_footer_does_not_offer_unowned_hackathon_domain():
    src = (ROOT / "backend/skills/handlers/tasks.py").read_text(encoding="utf-8")
    assert "or **Hackathon**?" not in src


def test_offline_latest_version_has_no_stale_version_numbers():
    from backend.services.chat_offline_facts import offline_current_facts_text
    from backend.services.chat_stream_extras import CURRENT_FACTS_OFFLINE_PREFIX

    out = offline_current_facts_text("The latest version of Python is 3.12.1, released in December. It is widely used.")
    assert out.startswith(CURRENT_FACTS_OFFLINE_PREFIX)
    assert "3.12" not in out
    assert "can't confirm the current version" in out
    assert "widely used" in out


def test_offline_text_without_versions_just_gets_prefix():
    from backend.services.chat_offline_facts import offline_current_facts_text
    from backend.services.chat_stream_extras import CURRENT_FACTS_OFFLINE_PREFIX

    assert offline_current_facts_text("It is popular.") == f"{CURRENT_FACTS_OFFLINE_PREFIX} It is popular."


# ---------------------------------------------------------------- 6. feasibility wording
def _plan(defer=(), drop=(), demand=12.0):
    return SimpleNamespace(
        verdict=SimpleNamespace(demand_hours=demand), keep=[{"title": "Keep me", "estimated_hours": 2.0}],
        defer=[{"title": t, "estimated_hours": 2.0} for t in defer],
        drop=[{"title": t, "estimated_hours": 2.0} for t in drop], default_duration_titles=[],
    )


def test_feasibility_explains_hours_per_day_and_suggests_cuts():
    from backend.agents.feasibility_format import format_feasibility_summary

    text = format_feasibility_summary(_plan(defer=["Side project"], drop=["Reorganise notes"]), days=2.5,
                                      hours_per_day=4.0)
    assert "4h a day is your daily focus capacity" in text
    assert "working hours" in text
    assert "2.5 days give 10h" in text
    assert 'cut or postpone the lowest-priority work first: "Reorganise notes", "Side project"' in text


def test_feasibility_when_it_fits_has_explainer_but_no_cut_advice():
    from backend.agents.feasibility_format import format_feasibility_summary

    text = format_feasibility_summary(_plan(demand=3.0), days=2.5, hours_per_day=4.0)
    assert text.startswith("Yes, it fits")
    assert "daily focus capacity" in text and "To make it fit" not in text


def test_feasibility_workload_only_suggests_how_much_to_cut():
    from backend.agents.feasibility_format import format_feasibility_summary

    empty = SimpleNamespace(verdict=SimpleNamespace(demand_hours=20.0), keep=[], defer=[], drop=[],
                            default_duration_titles=[])
    text = format_feasibility_summary(empty, days=2.5, hours_per_day=4.0, workload_hours=20.0)
    assert "daily focus capacity" in text and "cut about 12h" in text
