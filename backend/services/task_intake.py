"""Preview-then-confirm creation of several tasks pasted in one chat message.

Nothing is written on the first message. The parsed items are stored on a single-use, owner-scoped,
expiring chat_pending_actions row ("add_tasks") and shown as a preview. Confirming creates every
item in one transaction; if any item fails, none are created.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from backend.memory import conversations, structured
from backend.memory.chat_pending import PENDING_TTL_MINUTES, resolve_chat_pending_action
from backend.services.user_timezone import display_zone_name
from backend.services.task_labels import domain_from_text, relabel_single
from backend.services.task_duration import split_duration
from backend.services.task_intake_parse import (
    MAX_ITEMS,
    IntakeItem,
    ParsedIntake,
    extract_item_due_time,
    merge_missing,
    parse_clauses,
    parse_task_list,
)
from backend.services.task_time import (
    clock_from_24h,
    combine_local,
    is_valid_timezone,
    local_today,
    request_timezone,
    resolve_due,
)

logger = logging.getLogger("compass.services.task_intake")

ACTION = "add_tasks"
PREVIEW_EXPIRY_MINUTES = PENDING_TTL_MINUTES  # same TTL as every other chat confirmation card
NOT_A_LIST_REPLY = "I couldn't find a list of tasks in that message. Paste one task per line and I'll show you a preview."


def _duration_label(minutes: Optional[int]) -> str:
    if not minutes:
        return ""
    return f"{minutes / 60:g}h" if minutes % 30 == 0 else f"{minutes}m"


_TODAY_WORD = re.compile(r"\b(?:today|tonight)\b", re.IGNORECASE)


def _same_weekday_hint(due_text: Optional[str], tz_name: str, now_utc: Optional[datetime] = None) -> str:
    """Suffix for a bare weekday word that equals today's weekday (it resolves to the NEXT one)."""
    from backend.services.task_dates import _WEEKDAY_RX, WEEKDAY_INDEX

    text = due_text or ""
    if _TODAY_WORD.search(text):
        return ""
    m = _WEEKDAY_RX.search(text)
    if not m or m.group(1):
        return ""
    today = local_today(tz_name, now_utc)
    if WEEKDAY_INDEX[m.group(2).lower()] != today.weekday():
        return ""
    return f' (next {today.strftime("%A")}: say "today" for today)'


def _preview_items(parsed: ParsedIntake, tz_name: str, now_utc: Optional[datetime] = None) -> list[dict]:
    """Resolve every item's due text in the user's zone; unparsed text is reported, never guessed."""
    out = []
    for item in parsed.items:
        title, found_minutes = split_duration(item.title)
        if not title:
            title, found_minutes = item.title, None
        duration = found_minutes or item.duration_minutes
        domain = item.domain
        if domain in (None, "", "general"):  # per item: only this item's own words decide its domain
            domain = domain_from_text(title) or "general"
        due = resolve_due(item.due_text, tz_name, now_utc)
        hint = _same_weekday_hint(item.due_text, tz_name, now_utc) if due.due_date else ""
        out.append({
            "due_hint": hint,
            "title": title,
            "domain": domain,
            "priority": item.priority,
            "duration_minutes": duration,
            "due_date": due.due_date.isoformat() if due.due_date else None,
            "due_at": due.due_at.isoformat() if due.due_at else None,
            "due_label": due.label,
            "due_unparsed": due.unparsed_text,
            "project": item.project,
            "notes": item.notes,
            "due_time": getattr(item, "due_time", None),
        })
    return out


def _line(index: int, it: dict) -> str:
    due = it["due_label"]
    if it.get("due_unparsed"):
        due = f'no due date (could not read "{it["due_unparsed"]}")'
    elif it.get("due_hint"):
        due = due + it["due_hint"]
    parts = [it["domain"], it["priority"], _duration_label(it.get("duration_minutes")), due]
    return f"{index}. {it['title']} — " + " · ".join(p for p in parts if p)


def _preview_text(items: list[dict], parsed: ParsedIntake, tz_name: str) -> str:
    n = len(items)
    noun = "task" if n == 1 else "tasks"
    lines = [f"I found {n} {noun}. Nothing has been added yet:", ""]
    lines += [_line(i, it) for i, it in enumerate(items, 1)]
    notes = []
    if parsed.truncated:
        notes.append(
            f"You pasted {parsed.total_found} items; I can add at most {MAX_ITEMS} at once, "
            f"so the rest are not included. Send them in a second message."
        )
    if parsed.skipped:
        notes.append("Skipped (no usable task name): " + "; ".join(f'"{s}"' for s in parsed.skipped))
    notes.extend(f'Could not parse: "{u}" (not added, and I did not guess a task or a time for it)' for u in parsed.unparsed)
    confirm_hint = 'Reply "Confirm" to add it' if n == 1 else f'Reply "Confirm" to add all {n}'
    notes.append(f'Times are in {display_zone_name(tz_name)}. {confirm_hint}, or "Cancel".')
    return "\n".join(lines + [""] + notes)


async def _store_pending(conn: Any, items: list[dict], owner: str, conv_id: str) -> Dict[str, Any]:
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=PREVIEW_EXPIRY_MINUTES)
    await conn.execute(
        "UPDATE chat_pending_actions SET status = 'cancelled' "
        "WHERE owner_identity = $1 AND conversation_id = $2 AND status = 'pending'",
        owner, conv_id,
    )
    row = await conn.fetchrow(
        """
        INSERT INTO chat_pending_actions (action, task_ids, task_titles, count, owner_identity,
                                          conversation_id, status, created_at, expires_at)
        VALUES ($1, '{}'::integer[], $2::jsonb, $3, $4, $5, 'pending', now(), $6)
        RETURNING id, action, count, status, expires_at
        """,
        ACTION, json.dumps(items), len(items), owner, conv_id, expires_at,
    )
    return dict(row)


async def _persist(persist: bool, pool: Any, conv_id: str, user_id: Optional[str], guest_id: Optional[str],
                   message: str, reply: str, skill: str) -> str:
    if not (persist and pool):
        return conv_id
    try:
        async with pool.acquire() as conn:
            real_cid = await conversations.get_or_create_conversation(conn, conv_id, user_id=user_id, guest_id=guest_id)
            await conversations.add_message(conn, real_cid, role="user", content=message)
            await conversations.add_message(conn, real_cid, role="assistant", content=reply, skill_called=skill, verifiable=False)
            return real_cid
    except Exception as e:
        logger.debug("Could not persist intake message history: %s", e)
        return conv_id


async def handle_intake_preview(*, message: str, conv_id: str, owner_identity: str, user_id: Optional[str],
                                guest_id: Optional[str], persist: bool, active_pool: Any, start_time: float,
                                items: Optional[list] = None) -> Dict[str, Any]:
    """Orchestrator entry: parse the pasted list and store a pending preview (no task is written)."""
    from backend.memory.db import get_pool

    tz_name = request_timezone.get() or "UTC"
    det_items, unparsed = parse_clauses(message)
    table = None if items else parse_task_list(message)
    batch = bool(items) and (len(items) > 1 or len(det_items) > 1)  # several tasks: label each from its own words
    parsed = ParsedIntake(tuple(IntakeItem(**relabel_single(d, message, batch=batch)) for d in items), len(items), ()) if items else table
    if parsed is None and not items and not (len(det_items) >= 2 and not unparsed):
        from backend.services import task_intake_llm

        extracted = await task_intake_llm.extract_items_bounded(message)  # bounded; falls back to the deterministic parser
        if extracted:
            parsed = ParsedIntake(tuple(extracted[:MAX_ITEMS]), len(extracted), ())
    if det_items and table is None and (parsed is None or len(parsed.items) < len(det_items)):
        merged = merge_missing(list(parsed.items) if parsed else [], det_items)
        parsed = ParsedIntake(tuple(merged), len(merged), parsed.skipped if parsed else ())
    if parsed is not None and unparsed:
        parsed = ParsedIntake(parsed.items, parsed.total_found, parsed.skipped, tuple(unparsed))
    success, data, reply = False, None, NOT_A_LIST_REPLY
    pool = active_pool or await get_pool()
    if parsed and parsed.items and pool:
        items = _preview_items(parsed, tz_name)
        async with pool.acquire() as conn:
            pending = await _store_pending(conn, items, owner_identity, conv_id)
        reply = _preview_text(items, parsed, tz_name)
        pending.update({"items": items, "timezone": tz_name})
        success, data = True, {"pending_action": pending}
    elif parsed:
        reply = "I can't prepare the preview right now because the database is unavailable. Nothing was added."
    conv_id = await _persist(persist, pool, conv_id, user_id, guest_id, message, reply, "add_tasks_preview")
    return {
        "conversation_id": conv_id, "response": reply, "message": reply, "skill_used": "add_tasks_preview",
        "success": success, "data": data, "verifiable": False,
        "routing_latency_ms": int((time.perf_counter() - start_time) * 1000),
    }


def clarification_result(conv_id: str, start_time: float, message: str) -> Dict[str, Any]:
    """Reply for a task request that is a question or has no usable title: nothing is written."""
    from backend.services.task_intent import CAPABILITY_REPLY, TITLE_CLARIFICATION, is_capability_question

    reply = CAPABILITY_REPLY if is_capability_question(message) else TITLE_CLARIFICATION
    return {
        "conversation_id": conv_id, "response": reply, "message": reply, "skill_used": "add_task",
        "success": False, "data": {"error": "needs_task_details"}, "verifiable": False,
        "routing_latency_ms": int((time.perf_counter() - start_time) * 1000),
    }


def implicit_task_result(conv_id: str, start_time: float, title: str) -> Dict[str, Any]:
    """Reply when the model inferred a task from chatter: ask first, write nothing."""
    reply = (
        f"I haven't added anything. Do you want me to add \"{title}\" as a task? "
        f"If so, tell me when it's due, for example: \"add task {title} tomorrow 5pm\"."
    )
    return {
        "conversation_id": conv_id, "response": reply, "message": reply, "skill_used": "add_task",
        "success": False, "data": {"error": "needs_confirmation"}, "verifiable": False,
        "routing_latency_ms": int((time.perf_counter() - start_time) * 1000),
    }


def _stored_items(action: Dict[str, Any]) -> list[dict]:
    raw = action.get("task_titles")
    if isinstance(raw, str):
        raw = json.loads(raw)
    return raw if isinstance(raw, list) else []


async def _create_all(conn: Any, items: list[dict], owner: str, conv_id: str, tz_name: Optional[str] = None) -> list[dict]:
    created = []
    base_tz = tz_name or request_timezone.get() or "Asia/Kolkata"
    if not is_valid_timezone(base_tz):
        base_tz = "Asia/Kolkata"

    for it in items:
        item_tz = it.get("timezone") or base_tz
        notes_str = str(it.get("notes") or "")
        label_str = str(it.get("due_label") or "")
        tz_m = re.search(r"\(([A-Za-z_]+/[A-Za-z_]+)\)", f"{notes_str} {label_str}")
        if tz_m and is_valid_timezone(tz_m.group(1)):
            item_tz = tz_m.group(1).strip()
        elif not is_valid_timezone(item_tz):
            item_tz = base_tz

        due_date = None
        if it.get("due_date"):
            try:
                due_date = datetime.fromisoformat(str(it["due_date"])[:10]).date()
            except Exception:
                due_date = None

        clock = None
        time_24 = extract_item_due_time(it)
        if time_24:
            clock = clock_from_24h(time_24)

        if clock is not None and due_date is None:
            due_date = local_today(item_tz)

        due_at = None
        if clock is not None and due_date is not None:
            due_at = combine_local(due_date, clock, item_tz)
        elif it.get("due_at"):
            try:
                raw_at = it["due_at"]
                if isinstance(raw_at, datetime):
                    due_at = raw_at.astimezone(timezone.utc) if raw_at.tzinfo else raw_at.replace(tzinfo=timezone.utc)
                elif isinstance(raw_at, str):
                    parsed_at = datetime.fromisoformat(raw_at)
                    due_at = parsed_at.astimezone(timezone.utc) if parsed_at.tzinfo else parsed_at.replace(tzinfo=timezone.utc)
            except Exception:
                due_at = None

        project_id = None
        if it.get("project"):  # old pending rows have no project/notes keys
            proj = await structured.get_or_create_project(conn, name=it["project"], domain=it["domain"], owner_id=owner)
            project_id = proj.get("id")
        task = await structured.create_task(
            conn, domain=it.get("domain", "general"), title=it["title"], due_date=due_date, due_at=due_at,
            priority=it.get("priority", "medium"), duration_minutes=it.get("duration_minutes"), user_id=owner,
            project_id=project_id, notes=it.get("notes") or None,
        )
        await conn.execute(
            """
            INSERT INTO agent_audit_log (run_id, tool, args, affected_table, affected_id, new_state,
                                         approved_by, status, is_reverted)
            VALUES ($1, 'add_task', $2::jsonb, 'tasks', $3, $4::jsonb, $5, 'executed', FALSE)
            """,
            conv_id, json.dumps({"title": it["title"], "user_id": owner, "via": ACTION}),
            int(task["id"]), json.dumps(task, default=str), owner,
        )
        created.append({**task, "due_label": it.get("due_label", "no due date")})
    return created


async def confirm_add_tasks(conn: Any, action: Dict[str, Any], owner_identity: str, conv_id: str) -> tuple[str, Optional[dict], bool]:
    """Claim the pending action and create every item atomically. Returns (reply, data, success)."""
    items = _stored_items(action)
    action_tz = action.get("timezone") if isinstance(action, dict) else None
    try:
        async with conn.transaction():
            if not await resolve_chat_pending_action(conn, action["id"], "executed"):
                return "That action was already handled, so nothing new was added.", None, False
            created = await _create_all(conn, items, owner_identity, conv_id, tz_name=action_tz)
    except Exception as e:
        logger.error("add_tasks confirm failed; no tasks were created: %s", e, exc_info=True)
        return (
            f"No tasks were created: saving the list failed ({type(e).__name__}). "
            "Nothing was added, and you can send \"Confirm\" again to retry.",
            None, False,
        )
    lines = [f"Added {len(created)} {'task' if len(created) == 1 else 'tasks'}:", ""]
    lines += [f"{i}. {t['title']} — {t['due_label']}" for i, t in enumerate(created, 1)]
    reply = "\n".join(lines)
    data = {"created_tasks": created, "created_count": len(created)}
    # The transaction has committed: signal it now so the stream can send "committed" and start the
    # post-commit time bound before any later (reply/persist) step can stall.
    from backend.services.chat_idempotency import record_committed_outcome

    record_committed_outcome(
        task_ids=[t.get("id") for t in created if t.get("id") is not None],
        reply_text=reply, conv_id=conv_id, skill_used="pending_action_confirm", data=data,
    )
    return reply, data, True
