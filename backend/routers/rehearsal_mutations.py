"""
Compass — Week Rehearsal Apply & Undo Endpoints.

Split from ``backend/routers/rehearsal.py`` to keep every module compact and under 500 lines.
"""

from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from backend.dependencies import Identity, rate_limit, require_identity
from backend.memory.db import get_pool
from backend.services.rehearsal_apply import apply_rehearsal_edits, undo_rehearsal_apply
from backend.services.rehearsal_sample import load_rehearsal_sample_week
from backend.services.rehearsal_search import (
    DEFAULT_LATEST_END_TIME,
    RehearsalConstraints,
    parse_hhmm,
)
from backend.services.user_timezone import resolve_timezone_name

router = APIRouter(tags=["rehearsal"])


class RehearsalConstraintsBody(BaseModel):
    """Validated search constraints. Unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")

    latest_end_time: str = Field(default=DEFAULT_LATEST_END_TIME, max_length=5)
    protected_task_ids: List[StrictInt] = Field(default_factory=list, max_length=200)
    allow_weekends: bool = True
    allow_postpone: bool = True

    @field_validator("latest_end_time")
    @classmethod
    def _validate_latest_end_time(cls, value: str) -> str:
        parsed = parse_hhmm(value)
        return f"{parsed.hour:02d}:{parsed.minute:02d}"


class PostponeTaskEditBody(BaseModel):
    """Validated postpone_task edit payload."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["postpone_task"]
    task_id: StrictInt
    new_due_date: str = Field(min_length=10, max_length=10)
    task_key: Optional[Union[int, str]] = None
    title: Optional[str] = Field(default=None, max_length=300)
    old_due: Optional[str] = Field(default=None, max_length=64)
    description: Optional[str] = Field(default=None, max_length=400)


class EveningBlockEditBody(BaseModel):
    """Validated add_evening_block edit payload."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["add_evening_block"]
    date: str = Field(min_length=10, max_length=10)
    start_time: str = Field(min_length=5, max_length=5)
    end_time: str = Field(min_length=5, max_length=5)
    weekday: Optional[str] = Field(default=None, max_length=32)
    description: Optional[str] = Field(default=None, max_length=400)


class WeekendDayEditBody(BaseModel):
    """Validated add_weekend_day edit payload."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["add_weekend_day"]
    date: str = Field(min_length=10, max_length=10)
    weekday: Optional[str] = Field(default=None, max_length=32)
    iso_weekday: Optional[StrictInt] = None
    start_time: Optional[str] = Field(default=None, min_length=5, max_length=5)
    end_time: Optional[str] = Field(default=None, min_length=5, max_length=5)
    description: Optional[str] = Field(default=None, max_length=400)


RehearsalEditBody = Annotated[
    Union[PostponeTaskEditBody, EveningBlockEditBody, WeekendDayEditBody],
    Field(discriminator="type"),
]


class RehearsalApplyBody(BaseModel):
    """Validated apply payload. Caller identity always comes from auth/guest credentials."""

    model_config = ConfigDict(extra="forbid")

    edits: List[RehearsalEditBody] = Field(min_length=1, max_length=10)
    constraints: RehearsalConstraintsBody = Field(default_factory=RehearsalConstraintsBody)
    tz: Optional[str] = Field(default=None, max_length=64)
    option_id: Optional[str] = Field(default=None, max_length=64)


class RehearsalUndoBody(BaseModel):
    """Validated undo payload. Caller identity always comes from auth/guest credentials."""

    model_config = ConfigDict(extra="forbid")

    audit_log_id: Optional[StrictInt] = Field(default=None, ge=1)


class RehearsalSampleBody(BaseModel):
    """Validated sample-week request. Caller identity always comes from auth/guest credentials."""

    model_config = ConfigDict(extra="forbid")

    tz: Optional[str] = Field(default=None, max_length=64)


@router.post("/apply", dependencies=[Depends(rate_limit)])
async def apply_rehearsal_option_endpoint(
    body: RehearsalApplyBody,
    tz: Optional[str] = Query(None, max_length=64, description="IANA timezone; unknown values fall back to UTC"),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Re-validate chosen rehearsal edits against constraints and ownership, then apply atomically."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    constraints = RehearsalConstraints(
        latest_end_time=body.constraints.latest_end_time,
        protected_task_ids=tuple(body.constraints.protected_task_ids),
        allow_weekends=body.constraints.allow_weekends,
        allow_postpone=body.constraints.allow_postpone,
    )
    tz_name = resolve_timezone_name(body.tz or tz)
    edits_dicts = [e.model_dump() for e in body.edits]
    return await apply_rehearsal_edits(
        pool,
        ident,
        edits_dicts,
        constraints,
        tz_name=tz_name,
        option_id=body.option_id,
    )


@router.post("/undo", dependencies=[Depends(rate_limit)])
async def undo_rehearsal_apply_endpoint(
    body: Optional[RehearsalUndoBody] = None,
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Undo the caller's rehearsal apply entry if and only if affected rows were not changed since."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    req = body or RehearsalUndoBody()
    return await undo_rehearsal_apply(pool, ident, audit_log_id=req.audit_log_id)


@router.post("/sample", dependencies=[Depends(rate_limit)])
async def load_rehearsal_sample_endpoint(
    body: Optional[RehearsalSampleBody] = None,
    tz: Optional[str] = Query(None, max_length=64, description="IANA timezone; unknown values fall back to UTC"),
    ident: Identity = Depends(require_identity),
) -> Dict[str, Any]:
    """Add a 6-task demo week with dependencies for the caller when they have no open tasks."""
    pool = await get_pool()
    if not pool:
        raise HTTPException(status_code=503, detail="Database unavailable")

    req = body or RehearsalSampleBody()
    tz_name = resolve_timezone_name(req.tz or tz)
    return await load_rehearsal_sample_week(pool, ident, tz_name=tz_name)
