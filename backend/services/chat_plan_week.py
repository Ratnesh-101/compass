"""Deterministic "plan my week / plan my day / schedule my tasks" for the web-chat stream.

No model call is made. The reply text and the pending commit_schedule card are both built from the same
scheduler result, so the visible blocks and the commit payload are identical, and every open task appears
exactly once: as a block, or in the "Could not place" list with a reason.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.services.user_timezone import display_zone_name, resolve_timezone_name, resolve_zone

logger = logging.getLogger("compass.chat_plan_week")

PLAN_PHRASES: Tuple[Tuple[str, ...], ...] = tuple(tuple(p.split()) for p in (
    "plan my week", "plan this week", "plan the week", "plan my day", "plan my days", "plan today",
    "plan my tasks", "plan my schedule", "schedule my week", "schedule my day", "schedule my tasks",
    "schedule all my tasks", "schedule my open tasks", "plan my open tasks",
))
_QUESTION_WORDS = frozenset({"how", "what", "why", "when", "explain", "tell", "should", "does", "is"})
_MAX_WORDS = 14
CONFIRM_FOOTER = 'Press Confirm to add these blocks to your calendar, or reply "commit this plan".'
NO_TASKS_REPLY = "You have no open tasks to plan. Add a task and ask me again."


def is_plan_week_intent(message: str) -> bool:
    """True for a plain request to plan the week/day or schedule the user's tasks."""
    if not message:
        return False
    cleaned = "".join(c if (c.isalnum() or c == " ") else " " for c in message.lower())
    words = cleaned.split()
    if not words or len(words) > _MAX_WORDS or words[0] in _QUESTION_WORDS:
        return False
    return any(tuple(words[i:i + len(p)]) == p for p in PLAN_PHRASES for i in range(len(words) - len(p) + 1))


def _parse(value: Any) -> Optional[datetime]:
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _clock(dt: datetime) -> str:
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def _minutes(value: Any, default: str) -> int:
    h, m = (str(value or default).split(":") + ["0"])[:2]
    try:
        return int(h) * 60 + int(m)
    except ValueError:
        return 0


def _length(mins: int) -> str:
    if mins <= 0:
        return "no duration"
    return f"{mins // 60} h" if mins % 60 == 0 else f"{mins} min"


def _due_of(task: Dict[str, Any], zone: Any) -> Optional[datetime]:
    from backend.services.scheduler import normalize_task_deadline

    due = normalize_task_deadline(task.get("due_at") or task.get("due_date"), zone=zone)
    return due.astimezone(zone) if due else None


def unplaced_reason(task: Dict[str, Any], zone: Any, work_start_min: int, now: datetime) -> str:
    """Why the scheduler could not place this task."""
    due = _due_of(task, zone)
    mins = int(task.get("duration_minutes") or 0)
    if due and due.hour * 60 + due.minute <= work_start_min:
        return (f"before work hours: it is due at {_clock(due)}, before your work day starts at "
                f"{_clock(datetime(2000, 1, 1, work_start_min // 60, work_start_min % 60))}")
    if due and due <= now.astimezone(zone):
        return "after due time: its due time has already passed"
    if not mins:
        return "no duration: it has no saved length, so I could not size a block"
    if due:
        return f"no free time: no free {_length(mins)} slot fits before its due time"
    return f"no free time: no free {_length(mins)} slot fits in your work hours this week"


def _task_label(task: Dict[str, Any], zone: Any) -> str:
    mins = int(task.get("duration_minutes") or 0)
    due = _due_of(task, zone)
    due_txt = f", due {due.strftime('%a')} {_clock(due)}" if due else ""
    return f"{task.get('title')} ({_length(mins)}{due_txt})"


def _cell(text: Any) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def build_week_plan(
    scheduled: Sequence[Dict[str, Any]], unassigned: Sequence[Dict[str, Any]], open_tasks: Sequence[Dict[str, Any]],
    tz_name: Optional[str], prefs: Dict[str, Any], now: Optional[datetime] = None, heading: str = "next 7 days",
) -> Dict[str, Any]:
    """Reply text, commit blocks and unplaced list from one scheduler result."""
    name = resolve_timezone_name(tz_name)
    zone, now = resolve_zone(name), now or datetime.now(timezone.utc)
    work_start = _minutes(prefs.get("work_start_time"), "09:00")
    blocks = sorted((dict(b) for b in scheduled if _parse(b.get("scheduled_start")) and _parse(b.get("scheduled_end"))),
                    key=lambda b: _parse(b["scheduled_start"]))
    placed = {int(b["task_id"]) for b in blocks if b.get("task_id") is not None}
    by_id = {int(t["id"]): dict(t) for t in open_tasks if t.get("id") is not None}

    unplaced: List[Dict[str, Any]] = []
    seen = set(placed)

    def add_unplaced(tid: Any, fallback: Dict[str, Any]) -> None:
        key = int(tid) if tid is not None else fallback.get("title")
        if key in seen:
            return
        seen.add(key)
        task = by_id.get(key) or {"id": tid, "title": fallback.get("title"), "due_date": fallback.get("due_date"),
                                  "duration_minutes": fallback.get("duration_minutes")}
        unplaced.append({"task_id": tid, "title": task.get("title"), "duration_minutes": int(task.get("duration_minutes") or 0),
                         "due_date": task.get("due_at") or task.get("due_date"),
                         "reason": unplaced_reason(task, zone, work_start, now), "label": _task_label(task, zone)})

    for u in unassigned:
        add_unplaced(u.get("task_id"), u)
    for tid, t in by_id.items():  # open tasks the scheduler neither placed nor reported
        add_unplaced(tid, t)

    shown = display_zone_name(name)
    lines: List[str] = []
    if blocks:
        label = (_parse(blocks[0]["scheduled_start"]) or now).astimezone(zone).strftime("%Z") or shown
        lines += [f"### Schedule Plan ({heading}, {shown} {label})", "",
                  "| Task | Date | Time | Timezone |", "| :--- | :--- | :--- | :--- |"]
        for b in blocks:
            s, e = _parse(b["scheduled_start"]).astimezone(zone), _parse(b["scheduled_end"]).astimezone(zone)  # type: ignore[union-attr]
            lines.append(f"| {_cell(b.get('title'))} | {s.strftime('%a %b')} {s.day} | {_clock(s)} - {_clock(e)} | {shown} ({s.strftime('%Z') or label}) |")
    else:
        lines.append("I couldn't place any of your open tasks on your calendar.")
    if unplaced:
        lines += ["", "Could not place:"] + [f"- {u['label']}: {u['reason']}" for u in unplaced]
    if blocks:
        lines += ["", CONFIRM_FOOTER]
    return {"text": "\n".join(lines), "blocks": blocks, "unplaced": unplaced, "timezone": name}


async def _load_open_tasks(pool: Any, user_id: Optional[str], include_demo: bool) -> List[Dict[str, Any]]:
    from backend.memory.structured import list_tasks
    from backend.services.ownership import scope_owner
    from backend.services.scheduler import INACTIVE_TASK_STATUSES

    owner = scope_owner(user_id)
    async with pool.acquire() as conn:
        rows = await list_tasks(conn, status="open", user_id=owner, include_demo=include_demo, all_tenants=owner is None)
    return [dict(t) for t in rows if str(t.get("status") or "").lower() not in INACTIVE_TASK_STATUSES]


async def _register_commit_card(pool: Any, owner: str, conv_id: str, goal: str, blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Persist a paused agent run holding the commit_schedule action, exactly as the agent's confirm gate does."""
    from backend.agent import _build_agent_system_prompt
    from backend.agent_pending import register_pending_action
    from backend.agent_persistence import save_agent_run
    from backend.agent_types import AgentStep
    from backend.skills import get_tool_definitions

    run_id, tc_id = f"run_{uuid.uuid4().hex[:12]}", f"call_{uuid.uuid4().hex[:10]}"
    args = {"assignments": blocks, "rationale": "Schedule plan proposed by Compass."}
    action_id = await register_pending_action(pool, run_id, owner, "commit_schedule", args)
    step = AgentStep(type="confirm_request", content=CONFIRM_FOOTER, tool_name="commit_schedule", tool_args=args,
                     step_number=1, run_id=run_id, model_tier="Human Authorization Gate", metadata={"scheduled": blocks})
    names = [t["function"]["name"] for t in get_tool_definitions() if "function" in t]
    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": _build_agent_system_prompt(names)},
        {"role": "user", "content": goal},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": tc_id, "type": "function", "function": {"name": "commit_schedule", "arguments": "{}"}}]},
    ]
    await save_agent_run(pool, run_id, goal, "paused", [step], messages,
                         [{"action_id": action_id, "tool": "commit_schedule", "args": args}], conversation_id=conv_id, user_id=owner)
    return {"tool": "commit_schedule", "args": args, "content": CONFIRM_FOOTER, "run_id": run_id, "action_id": action_id}


async def handle_plan_week_stream(
    message: str, conv_id: str, user_id: Optional[str], guest_id: Optional[str], pool: Any,
    tz_name: Optional[str], include_demo: bool = False,
) -> Optional[Dict[str, Any]]:
    """Orchestrator-shaped result for a plan request, or None when the message is not one."""
    if not is_plan_week_intent(message) or pool is None:
        return None
    owner = user_id or guest_id
    if not owner:
        return None
    from backend.agents.schedule_deterministic import fetch_saved_preferences
    from backend.skills.handlers.calendar import handle_propose_schedule

    name = resolve_timezone_name(tz_name)
    base = {"conversation_id": conv_id, "skill_used": "agent", "success": True, "verifiable": False}
    open_tasks = await _load_open_tasks(pool, owner, include_demo)
    if not open_tasks:
        return {**base, "response": NO_TASKS_REPLY, "message": NO_TASKS_REPLY, "data": {"status": "no_tasks"}}
    res = await handle_propose_schedule({"user_id": owner, "timezone": name, "include_demo": include_demo}, pool)
    data = res.get("data") or {}
    prefs = await fetch_saved_preferences(pool, owner)
    plan = build_week_plan(data.get("scheduled") or [], data.get("unassigned") or [], open_tasks, name, prefs)
    out: Dict[str, Any] = {"status": "proposed" if plan["blocks"] else "nothing_placed", "scheduled": plan["blocks"],
                           "unplaced": plan["unplaced"], "timezone": plan["timezone"]}
    if plan["blocks"]:
        confirm = await _register_commit_card(pool, owner, conv_id, message, plan["blocks"])
        out["confirm_request"] = confirm
        out["pending_action"] = {"action": "commit_schedule", "count": len(plan["blocks"])}
    return {**base, "response": plan["text"], "message": plan["text"], "data": out}


async def plan_week_events(
    message: str, conv_id: str, user_id: Optional[str], guest_id: Optional[str], pool: Any,
    tz_name: Optional[str], include_demo: bool, persist: Any,
) -> Optional[List[str]]:
    """SSE events for a plan request (tokens, then done with the pending card), or None to use the normal path."""
    import json

    from backend.services.chat_stream import stream_chunks

    try:
        result = await handle_plan_week_stream(message, conv_id, user_id, guest_id, pool, tz_name, include_demo)
    except Exception as e:
        logger.warning("Deterministic plan failed, using the normal path: %s", e)
        return None
    if result is None:
        return None
    text, data = result["response"], result.get("data") or {}
    events = [f"data: {json.dumps({'type': 'token', 'value': c})}\n\n" async for c in stream_chunks(text)]
    done: Dict[str, Any] = {"type": "done", "conversation_id": conv_id, "skill_used": "agent", "verifiable": False, "data": data}
    if data.get("pending_action"):
        done["pending_action"] = data["pending_action"]
    events.append(f"data: {json.dumps(done, default=str)}\n\n")
    persist(conv_id, message, text, user_id, guest_id, "agent", verifiable=False)
    return events
