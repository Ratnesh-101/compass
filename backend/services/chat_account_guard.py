"""
Compass - Account-deletion guard for chat.

Account deletion is never done through chat; the user does it in Settings. A message such as
"mark all my tasks done and delete my account" must not fall through to a task list or a task
delete. This module detects it, explains where deletion happens, and offers the safe part
(mark every open task done) behind a Confirm/Cancel card.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, Optional, Tuple

from backend.memory import conversations, structured
from backend.memory.chat_pending import create_chat_pending_action, resolve_chat_pending_action
from backend.memory.db import get_pool
from backend.router_helpers import ORDINAL_REPLIES
from backend.services.instruction_scope import instruction_only

_ACCOUNT_WORDS = frozenset({"account", "accounts", "acct", "profile", "khata"})
_DELETE_WORDS = frozenset({
    "delete", "deleting", "remove", "erase", "deactivate", "close", "wipe", "terminate", "cancel",
    "hata", "hatao", "hatado", "mita", "mitao", "mitado", "delet", "del",
})
_DONE_WORDS = frozenset({"done", "complete", "completed", "finish", "finished", "khatam", "poora", "pura", "ho"})
_ALL_WORDS = frozenset({"all", "every", "everything", "saare", "sare", "saari", "sabhi", "sab", "poore"})
_TASK_WORDS = frozenset({"task", "tasks", "todo", "todos", "kaam"})
_WORD_RE = re.compile(r"[a-z]+")

SETTINGS_REPLY = (
    "I can't delete your account from chat. Account deletion is something you do yourself in "
    "Settings, so it can't be triggered by a message here."
)


def _words(message: str) -> list[str]:
    return _WORD_RE.findall(instruction_only(message).lower())


def is_account_deletion_request(message: str) -> bool:
    """True when the message asks to delete/close the user's account (English or Hinglish)."""
    words = _words(message)
    if not words:
        return False
    word_set = set(words)
    return bool(word_set & _ACCOUNT_WORDS and word_set & _DELETE_WORDS)


def task_instruction_text(message: str) -> str:
    """The user's own instruction for task-action parsing; empty for an account-deletion request."""
    return "" if is_account_deletion_request(message) else instruction_only(message)


def wants_bulk_complete(message: str) -> bool:
    """True when the message also asks to mark all tasks done."""
    word_set = set(_words(message))
    return bool(word_set & _DONE_WORDS and word_set & _ALL_WORDS and word_set & _TASK_WORDS)


def _result(conv_id: str, text: str, data: Optional[dict], start: float, success: bool = True) -> Dict[str, Any]:
    return {
        "conversation_id": conv_id, "response": text, "message": text, "skill_used": "account_guard",
        "success": success, "data": data, "verifiable": False,
        "routing_latency_ms": int((time.perf_counter() - start) * 1000),
    }


async def handle_account_guard(
    args: Dict[str, Any], message: str, conv_id: str, owner_identity: str, pool: Any = None,
    persist: bool = True, start_time: Optional[float] = None, user_id: Optional[str] = None,
    guest_id: Optional[str] = None, include_demo: bool = False,
) -> Dict[str, Any]:
    """Explain that account deletion happens in Settings; offer the confirmable bulk-complete."""
    start = start_time or time.perf_counter()
    active_pool = pool or await get_pool()
    text = SETTINGS_REPLY
    data: Optional[dict] = {"account_deletion": "settings_only"}
    if wants_bulk_complete(message) and active_pool:
        from backend.memory.chat_pending import get_all_active_tasks_for_user
        async with active_pool.acquire() as conn:
            tasks = await get_all_active_tasks_for_user(conn, owner_identity, include_demo=include_demo)
            open_tasks = [t for t in tasks if t.get("status") not in ("done", "completed", "cancelled")]
            if open_tasks:
                pending = await create_chat_pending_action(
                    conn, action="complete_all_tasks", task_ids=[t["id"] for t in open_tasks],
                    task_titles=[{"id": t["id"], "title": t["title"]} for t in open_tasks],
                    count=len(open_tasks), owner_identity=owner_identity, conversation_id=conv_id,
                )
                card = f"Mark all {len(open_tasks)} open tasks as done?"
                pending["card_text"] = card
                text = f"{SETTINGS_REPLY} I can do the other part: {card} Reply 'Confirm' or click Cancel."
                data = {"account_deletion": "settings_only", "pending_action": pending}
            else:
                text = f"{SETTINGS_REPLY} You have no open tasks to mark as done."
    if persist and active_pool:
        try:
            async with active_pool.acquire() as conn:
                real_cid = await conversations.get_or_create_conversation(conn, conv_id, user_id=user_id, guest_id=guest_id)
                await conversations.add_message(conn, real_cid, role="user", content=message)
                await conversations.add_message(conn, real_cid, role="assistant", content=text, skill_called="account_guard", verifiable=False)
                conv_id = real_cid
        except Exception:
            pass
    return _result(conv_id, text, data, start)


async def execute_complete_all(
    conn: Any, active_action: Dict[str, Any], owner_identity: str, message: str,
) -> Tuple[str, Optional[Dict[str, Any]], bool]:
    """Confirmed: mark every task on the card done (owner-scoped, single use)."""
    if (message or "").lower().strip().rstrip(".!?") in ORDINAL_REPLIES:
        return ("That isn't a confirmation. Reply 'Confirm' to proceed or 'Cancel'.", None, False)
    task_ids = active_action.get("task_ids") or []
    if not task_ids:
        return ("No tasks were modified.", None, False)
    if not await resolve_chat_pending_action(conn, active_action["id"], "executed"):
        return ("There are no pending actions to confirm. What would you like me to help you with?", None, False)
    done = 0
    for tid in task_ids:
        if await structured.update_task(conn, tid, owner_id=owner_identity, status="done"):
            done += 1
    return (
        f"Done: marked {done} task{'s' if done != 1 else ''} as done. Your account was not changed.",
        {"completed_count": done, "success": True}, done > 0,
    )
