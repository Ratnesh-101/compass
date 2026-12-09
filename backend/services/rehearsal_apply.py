"""
Compass — Transactional Apply & Undo for Week Rehearsal Fix Options.

Re-validates every client-submitted edit against active constraints and caller ownership
inside a single database transaction, records full before/after snapshots in
``agent_audit_log`` via ``agent_persistence.record_audit_log``, and reverts only for
the same owner when affected rows have not changed since apply.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, time, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence

from fastapi import HTTPException

from backend.agent_persistence import record_audit_log
from backend.dependencies import Identity
from backend.services.cognitive_conflicts import _ensure_utc
from backend.services.ownership import owns_task
from backend.services.rehearsal_search import (
    MAX_EVENING_END_TIME,
    RehearsalConstraints,
    normalize_constraints,
    parse_hhmm,
)
from backend.services.scheduler import _parse_time_str
from backend.services.user_timezone import resolve_zone

REHEARSAL_APPLY_TOOL = "rehearsal_apply"
_ACTIVE_TASK_STATUSES = frozenset({"open", "in_progress"})


def _iso_utc(val: Any) -> Optional[str]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return _ensure_utc(val).isoformat()
    if isinstance(val, str):
        return _ensure_utc(val).isoformat()
    return str(val)


def _iso_date(val: Any) -> Optional[str]:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.date().isoformat()
    if isinstance(val, date):
        return val.isoformat()
    return str(val)[:10]


def _parse_iso_date(val: Any, field_name: str = "date") -> date:
    if not isinstance(val, str) or not val.strip():
        raise HTTPException(status_code=422, detail=f"Invalid {field_name}: expected YYYY-MM-DD")
    clean = val.strip()
    if len(clean) != 10:
        raise HTTPException(status_code=422, detail=f"Invalid {field_name}: expected YYYY-MM-DD")
    try:
        return date.fromisoformat(clean)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Invalid {field_name}: {clean}") from exc


def _time_hms(val: Any) -> str:
    if isinstance(val, time):
        return val.strftime("%H:%M:%S")
    t = _parse_time_str(str(val))
    return t.strftime("%H:%M:%S")


def _parse_json_obj(raw: Any) -> Dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return dict(raw) if isinstance(raw, Mapping) else {}


def _snapshot_prefs(row: Optional[Mapping[str, Any]], user_id: str) -> Dict[str, Any]:
    if row is None:
        return {
            "existed": False,
            "user_id": user_id,
            "work_start_time": "09:00:00",
            "work_end_time": "18:00:00",
            "work_days": [1, 2, 3, 4, 5],
            "buffer_minutes": 15,
            "preferred_focus": "morning",
        }
    return {
        "existed": True,
        "user_id": str(row["user_id"]),
        "work_start_time": _time_hms(row["work_start_time"]),
        "work_end_time": _time_hms(row["work_end_time"]),
        "work_days": [int(d) for d in (row["work_days"] or [])],
        "buffer_minutes": int(row["buffer_minutes"]),
        "preferred_focus": str(row["preferred_focus"] or "morning"),
    }


def _prefs_equal(current_row: Optional[Mapping[str, Any]], expected: Mapping[str, Any], user_id: str) -> bool:
    if current_row is None:
        return False
    cur = _snapshot_prefs(current_row, user_id)
    return (
        cur["work_start_time"] == expected.get("work_start_time")
        and cur["work_end_time"] == expected.get("work_end_time")
        and cur["work_days"] == [int(d) for d in (expected.get("work_days") or [])]
        and cur["buffer_minutes"] == int(expected.get("buffer_minutes", 15))
        and cur["preferred_focus"] == str(expected.get("preferred_focus") or "morning")
    )


async def apply_rehearsal_edits(
    pool: Any,
    ident: Identity,
    edits: Sequence[Mapping[str, Any]],
    constraints: RehearsalConstraints,
    *,
    tz_name: str = "UTC",
    option_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Re-validate edits against constraints and ownership, apply in one transaction, and audit-log."""
    if not edits:
        raise HTTPException(status_code=422, detail="At least one edit is required.")

    norm_c = normalize_constraints(constraints)
    latest_t = parse_hhmm(norm_c.latest_end_time)
    protected_set = set(norm_c.protected_task_ids)
    zone = resolve_zone(tz_name)
    run_id = f"rehearsal_{uuid.uuid4().hex[:12]}"

    seen_postpone_ids: set[int] = set()
    postpone_edits: List[Dict[str, Any]] = []
    added_weekend_days: List[int] = []
    max_evening_end: Optional[time] = None

    for raw_edit in edits:
        etype = raw_edit.get("type")
        if etype == "postpone_task":
            if not norm_c.allow_postpone:
                raise HTTPException(status_code=422, detail="Postponing tasks is disallowed by your rules.")
            raw_tid = raw_edit.get("task_id")
            if isinstance(raw_tid, bool) or not isinstance(raw_tid, int):
                raise HTTPException(status_code=422, detail="postpone_task requires an integer task_id.")
            if raw_tid in protected_set:
                raise HTTPException(status_code=422, detail=f"Task #{raw_tid} is protected by your rules.")
            if raw_tid in seen_postpone_ids:
                raise HTTPException(status_code=422, detail=f"Duplicate postpone_task edit for task #{raw_tid}.")
            seen_postpone_ids.add(raw_tid)
            new_due = _parse_iso_date(raw_edit.get("new_due_date"), "new_due_date")
            postpone_edits.append({"task_id": raw_tid, "new_due": new_due, "raw": dict(raw_edit)})
        elif etype == "add_evening_block":
            _parse_iso_date(raw_edit.get("date"), "date")
            try:
                st = parse_hhmm(str(raw_edit.get("start_time") or ""))
                en = parse_hhmm(str(raw_edit.get("end_time") or ""))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if en <= st:
                raise HTTPException(status_code=422, detail="Evening block end_time must be after start_time.")
            if en > latest_t or en > MAX_EVENING_END_TIME:
                raise HTTPException(status_code=422, detail="Evening block exceeds allowed latest_end_time.")
            max_evening_end = en if max_evening_end is None else max(max_evening_end, en)
        elif etype == "add_weekend_day":
            if not norm_c.allow_weekends:
                raise HTTPException(status_code=422, detail="Weekend work days are disallowed by your rules.")
            d = _parse_iso_date(raw_edit.get("date"), "date")
            iso_wd = d.isoweekday()
            if iso_wd not in (6, 7):
                raise HTTPException(status_code=422, detail="Weekend edit date must fall on Saturday or Sunday.")
            if raw_edit.get("end_time"):
                try:
                    en = parse_hhmm(str(raw_edit["end_time"]))
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                if en > latest_t:
                    raise HTTPException(status_code=422, detail="Weekend work window exceeds latest_end_time.")
            if iso_wd not in added_weekend_days:
                added_weekend_days.append(iso_wd)
        else:
            raise HTTPException(status_code=422, detail=f"Unsupported rehearsal edit type: {etype!r}")

    prev_tasks: List[Dict[str, Any]] = []
    new_tasks: List[Dict[str, Any]] = []
    changes: List[Dict[str, Any]] = []
    prev_prefs: Optional[Dict[str, Any]] = None
    new_prefs: Optional[Dict[str, Any]] = None

    async with pool.acquire() as conn:
        async with conn.transaction():
            for pe in postpone_edits:
                tid = pe["task_id"]
                new_due = pe["new_due"]
                row = await conn.fetchrow(
                    """
                    SELECT id, user_id, title, due_date, due_at, status, priority, updated_at, deleted_at
                    FROM tasks
                    WHERE id = $1
                    FOR UPDATE
                    """,
                    tid,
                )
                if not row or row["deleted_at"] is not None or not owns_task(row["user_id"], ident):
                    raise HTTPException(status_code=404, detail="Task not found")
                if str(row["status"] or "open").lower().strip() not in _ACTIVE_TASK_STATUSES:
                    raise HTTPException(status_code=422, detail="Only open or in-progress tasks can be postponed.")
                if str(row["priority"] or "medium").lower().strip() == "urgent":
                    raise HTTPException(status_code=422, detail="Urgent tasks cannot be postponed.")
                current_due = row["due_date"]
                if current_due is None and row["due_at"] is not None:
                    current_due = _ensure_utc(row["due_at"]).astimezone(zone).date()
                if current_due is not None and new_due <= current_due:
                    raise HTTPException(status_code=422, detail="New due date must be later than current due date.")

                old_due_at = row["due_at"]
                if old_due_at is not None:
                    old_local = _ensure_utc(old_due_at).astimezone(zone)
                    new_due_at = datetime.combine(new_due, old_local.time(), tzinfo=zone).astimezone(timezone.utc)
                else:
                    new_due_at = None

                prev_tasks.append({
                    "task_id": tid,
                    "title": str(row["title"] or ""),
                    "due_date": _iso_date(row["due_date"]),
                    "due_at": _iso_utc(row["due_at"]),
                    "updated_at": _iso_utc(row["updated_at"]),
                })

                updated_row = await conn.fetchrow(
                    """
                    UPDATE tasks
                    SET due_date = $2, due_at = $3, updated_at = now()
                    WHERE id = $1 AND deleted_at IS NULL
                    RETURNING due_date, due_at, updated_at
                    """,
                    tid,
                    new_due,
                    new_due_at,
                )
                new_tasks.append({
                    "task_id": tid,
                    "title": str(row["title"] or ""),
                    "due_date": _iso_date(updated_row["due_date"]),
                    "due_at": _iso_utc(updated_row["due_at"]),
                    "updated_at": _iso_utc(updated_row["updated_at"]),
                })
                changes.append({
                    "type": "postpone_task",
                    "task_id": tid,
                    "title": str(row["title"] or ""),
                    "old_due_date": _iso_date(row["due_date"]),
                    "new_due_date": new_due.isoformat(),
                })

            if max_evening_end is not None or added_weekend_days:
                pref_row = await conn.fetchrow(
                    """
                    SELECT user_id, work_start_time, work_end_time, work_days, buffer_minutes, preferred_focus
                    FROM scheduling_preferences
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    ident.id,
                )
                prev_prefs = _snapshot_prefs(pref_row, ident.id)
                cur_start = _parse_time_str(prev_prefs["work_start_time"])
                cur_end = _parse_time_str(prev_prefs["work_end_time"])
                target_end = max(cur_end, max_evening_end) if max_evening_end is not None else cur_end
                if target_end <= cur_start:
                    raise HTTPException(status_code=422, detail="Work end time must be after work start time.")

                target_days = sorted({int(d) for d in prev_prefs["work_days"]} | set(added_weekend_days))

                await conn.execute(
                    """
                    INSERT INTO scheduling_preferences (user_id, work_start_time, work_end_time, work_days, buffer_minutes, preferred_focus)
                    VALUES ($1, '09:00:00', '18:00:00', '{1,2,3,4,5}', 15, 'morning')
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    ident.id,
                )
                saved_pref = await conn.fetchrow(
                    """
                    UPDATE scheduling_preferences
                    SET work_end_time = $2::time, work_days = $3::integer[]
                    WHERE user_id = $1
                    RETURNING user_id, work_start_time, work_end_time, work_days, buffer_minutes, preferred_focus
                    """,
                    ident.id,
                    target_end,
                    target_days,
                )
                new_prefs = _snapshot_prefs(saved_pref, ident.id)
                if max_evening_end is not None:
                    changes.append({
                        "type": "update_work_end_time",
                        "old_work_end_time": prev_prefs["work_end_time"][:5],
                        "new_work_end_time": new_prefs["work_end_time"][:5],
                    })
                if added_weekend_days:
                    changes.append({
                        "type": "update_work_days",
                        "old_work_days": prev_prefs["work_days"],
                        "new_work_days": new_prefs["work_days"],
                    })

            previous_state = {"tasks": prev_tasks, "scheduling_preferences": prev_prefs}
            new_state = {"tasks": new_tasks, "scheduling_preferences": new_prefs}
            affected_table = "tasks" if prev_tasks else "scheduling_preferences"
            affected_id = prev_tasks[0]["task_id"] if prev_tasks else None

            audit_log_id = await record_audit_log(
                pool=pool,
                tool=REHEARSAL_APPLY_TOOL,
                args={
                    "user_id": ident.id,
                    "option_id": option_id,
                    "edits": [dict(e) for e in edits],
                    "constraints": norm_c.to_dict(),
                },
                run_id=run_id,
                affected_table=affected_table,
                affected_id=affected_id,
                previous_state=previous_state,
                new_state=new_state,
                approved_by="user",
                conn=conn,
            )

    return {
        "status": "ok",
        "audit_log_id": audit_log_id,
        "run_id": run_id,
        "applied_count": len(edits),
        "updated_tasks": new_tasks,
        "preferences_updated": new_prefs is not None,
        "updated_preferences": new_prefs,
        "changes": changes,
        "summary": f"Applied {len(edits)} schedule {'change' if len(edits) == 1 else 'changes'}.",
    }


async def undo_rehearsal_apply(
    pool: Any,
    ident: Identity,
    *,
    audit_log_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Undo a rehearsal_apply audit entry only for the same owner and only if rows are unchanged since apply."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            if audit_log_id is not None:
                row = await conn.fetchrow(
                    "SELECT * FROM agent_audit_log WHERE id = $1 AND tool = $2 FOR UPDATE",
                    audit_log_id,
                    REHEARSAL_APPLY_TOOL,
                )
                if not row:
                    raise HTTPException(status_code=404, detail="Rehearsal apply record not found.")
                args_obj = _parse_json_obj(row["args"])
                owner = str(args_obj.get("user_id") or "")
                if not ident.is_admin and owner.lower() != ident.id.lower():
                    raise HTTPException(status_code=403, detail="Forbidden: You do not own this rehearsal change.")
                if row["is_reverted"]:
                    raise HTTPException(status_code=409, detail="This rehearsal change has already been undone.")
            else:
                row = await conn.fetchrow(
                    """
                    SELECT * FROM agent_audit_log
                    WHERE tool = $1
                      AND is_reverted = FALSE
                      AND lower(COALESCE(args->>'user_id', '')) = lower($2)
                    ORDER BY id DESC
                    LIMIT 1
                    FOR UPDATE
                    """,
                    REHEARSAL_APPLY_TOOL,
                    ident.id,
                )
                if not row:
                    raise HTTPException(status_code=404, detail="No rehearsal changes found to undo.")
                args_obj = _parse_json_obj(row["args"])
                owner = str(args_obj.get("user_id") or ident.id)

            prev_state = _parse_json_obj(row["previous_state"])
            new_state = _parse_json_obj(row["new_state"])
            prev_tasks = prev_state.get("tasks") or []
            expected_tasks = new_state.get("tasks") or []
            prev_prefs = prev_state.get("scheduling_preferences")
            expected_prefs = new_state.get("scheduling_preferences")

            for exp_t in expected_tasks:
                tid = exp_t["task_id"]
                cur_t = await conn.fetchrow(
                    "SELECT id, user_id, due_date, due_at, deleted_at, updated_at FROM tasks WHERE id = $1 FOR UPDATE",
                    tid,
                )
                if not cur_t or cur_t["deleted_at"] is not None:
                    raise HTTPException(status_code=409, detail="Cannot undo: a modified task was deleted.")
                if not owns_task(cur_t["user_id"], ident):
                    raise HTTPException(status_code=403, detail="Forbidden: You do not own this task.")
                if (
                    _iso_date(cur_t["due_date"]) != exp_t.get("due_date")
                    or _iso_utc(cur_t["due_at"]) != _iso_utc(exp_t.get("due_at"))
                    or _iso_utc(cur_t["updated_at"]) != _iso_utc(exp_t.get("updated_at"))
                ):
                    raise HTTPException(status_code=409, detail="Cannot undo: one or more tasks were modified after applying.")

            pref_owner = owner or ident.id
            if expected_prefs is not None:
                cur_pref = await conn.fetchrow(
                    """
                    SELECT user_id, work_start_time, work_end_time, work_days, buffer_minutes, preferred_focus
                    FROM scheduling_preferences
                    WHERE user_id = $1
                    FOR UPDATE
                    """,
                    pref_owner,
                )
                if not _prefs_equal(cur_pref, expected_prefs, pref_owner):
                    raise HTTPException(
                        status_code=409,
                        detail="Cannot undo: scheduling preferences were modified after applying.",
                    )

            restored_task_ids: List[int] = []
            for prev_t in prev_tasks:
                tid = prev_t["task_id"]
                old_due = date.fromisoformat(prev_t["due_date"]) if prev_t.get("due_date") else None
                old_due_at = _ensure_utc(prev_t["due_at"]) if prev_t.get("due_at") else None
                await conn.execute(
                    """
                    UPDATE tasks
                    SET due_date = $2, due_at = $3, updated_at = now()
                    WHERE id = $1 AND deleted_at IS NULL
                    """,
                    tid,
                    old_due,
                    old_due_at,
                )
                restored_task_ids.append(tid)

            restored_preferences = False
            if prev_prefs is not None:
                if prev_prefs.get("existed"):
                    await conn.execute(
                        """
                        UPDATE scheduling_preferences
                        SET work_start_time = $2::time,
                            work_end_time = $3::time,
                            work_days = $4::integer[],
                            buffer_minutes = $5::integer,
                            preferred_focus = $6::text
                        WHERE user_id = $1
                        """,
                        pref_owner,
                        _parse_time_str(prev_prefs["work_start_time"]),
                        _parse_time_str(prev_prefs["work_end_time"]),
                        [int(d) for d in (prev_prefs.get("work_days") or [1, 2, 3, 4, 5])],
                        int(prev_prefs.get("buffer_minutes", 15)),
                        str(prev_prefs.get("preferred_focus") or "morning"),
                    )
                else:
                    await conn.execute("DELETE FROM scheduling_preferences WHERE user_id = $1", pref_owner)
                restored_preferences = True

            await conn.execute(
                "UPDATE agent_audit_log SET is_reverted = TRUE, status = 'reverted' WHERE id = $1",
                row["id"],
            )

    return {
        "status": "ok",
        "audit_log_id": row["id"],
        "restored_task_ids": restored_task_ids,
        "restored_preferences": restored_preferences,
        "message": "Rehearsal changes undone and previous values restored.",
    }


__all__ = [
    "REHEARSAL_APPLY_TOOL",
    "apply_rehearsal_edits",
    "undo_rehearsal_apply",
]
