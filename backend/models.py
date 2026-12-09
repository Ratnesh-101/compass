"""
Compass — Pydantic API Models.

Shared request and response schemas matching docs/api_contract.md.
"""

import re
from datetime import date
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None
    tone: Optional[str] = None
    include_demo: bool = False
    mode: Optional[str] = None
    tz: Optional[str] = None  # browser IANA timezone; validated server-side, falls back to profile then UTC
    request_id: Optional[str] = None  # client-generated id; a retry with the same id repeats no change
    specialist_id: Optional[str] = None
    specialistId: Optional[str] = None
    target_message_id: Optional[str] = None
    target_message_content: Optional[str] = None

    def get_specialist_id(self) -> Optional[str]:
        return self.specialist_id or self.specialistId


class PublicChatRequest(BaseModel):
    message: str
    domain: Optional[str] = None
    project: Optional[str] = None
    conversation_id: Optional[str] = None
    tone: Optional[str] = None
    mode: Optional[str] = None
    tz: Optional[str] = None
    request_id: Optional[str] = None
    specialist_id: Optional[str] = None
    specialistId: Optional[str] = None
    target_message_id: Optional[str] = None
    target_message_content: Optional[str] = None

    def get_specialist_id(self) -> Optional[str]:
        return self.specialist_id or self.specialistId


class PublicChatResponse(BaseModel):
    response: str
    skill_used: Optional[str] = None
    agent_reasoning: Optional[str] = None
    data: Optional[Any] = None
    conversation_id: Optional[str] = None
    routing_latency_ms: Optional[int] = None
    message: Optional[str] = None
    verifiable: Optional[bool] = None


class LogMemoryRequest(BaseModel):
    content: str
    domain: Optional[str] = "general"
    project: Optional[str] = None
    tags: Optional[List[str]] = Field(default_factory=list)



class ChatResponse(BaseModel):
    conversation_id: str
    response: str
    skill_used: Optional[str] = None
    data: Optional[Any] = None
    verifiable: Optional[bool] = None


class ChatRecapRequest(BaseModel):
    conversation_id: Optional[str] = None


class ChatRecapResponse(BaseModel):
    conversation_id: Optional[str] = None
    recap: str


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    skill_called: Optional[str] = None
    created_at: str
    evidence: Optional[Dict[str, Any]] = None
    verifiable: Optional[bool] = None


class MessagesResponse(BaseModel):
    conversation_id: str
    messages: List[MessageOut]


class ProjectOut(BaseModel):
    id: int
    name: str
    domain: str
    description: Optional[str] = None
    created_at: str


class ProjectsResponse(BaseModel):
    projects: List[ProjectOut]


class TaskProjectRef(BaseModel):
    id: int
    name: str


class TaskOut(BaseModel):
    id: int
    domain: str
    project: Optional[TaskProjectRef] = None
    title: str
    due_date: Optional[str] = None
    due_at: Optional[str] = None
    status: str
    priority: str
    notes: Optional[str] = None
    created_at: str
    updated_at: str


class TasksResponse(BaseModel):
    tasks: List[TaskOut]


class NearestDeadline(BaseModel):
    task_id: int
    title: str
    due_date: str


class DomainStats(BaseModel):
    project_count: int
    open_task_count: int
    nearest_deadline: Optional[NearestDeadline] = None
    last_activity: Optional[str] = None


class DashboardResponse(BaseModel):
    domains: Dict[str, DomainStats]
    total_open_tasks: int
    total_projects: int


class TimelineEntry(BaseModel):
    type: str
    domain: str
    project: Optional[str] = None
    summary: str
    created_at: str


class TimelineResponse(BaseModel):
    entries: List[TimelineEntry]
    total: int
    has_more: bool


class ModelUsage(BaseModel):
    calls: int
    input_tokens: int
    output_tokens: int
    estimated_cost_usd: float


class UsageResponse(BaseModel):
    total_input_tokens: int
    total_output_tokens: int
    total_estimated_cost_usd: float
    by_model: Dict[str, ModelUsage]


class HealthResponse(BaseModel):
    status: str
    version: str = "0.1.0"
    database: str
    db_connected: bool = False
    commit: str = "unknown"
    config_ok: bool = True


class ConversationUpdate(BaseModel):
    title: Optional[str] = None
    is_pinned: Optional[bool] = None
    is_archived: Optional[bool] = None
    is_shared: Optional[bool] = None


class ConsolidateRequest(BaseModel):
    dry_run: bool = False
    similarity_threshold: float = 0.95
    stale_thread_days: int = 7


class ConsolidateResponse(BaseModel):
    status: str
    dry_run: bool
    overdue_tasks_flagged: int
    duplicate_chunks_merged: int
    stale_conversations_rolled_up: int


class FrontendTaskOut(BaseModel):
    id: str
    title: str
    domain: str
    project: str
    countdown: str
    tags: List[str] = []
    vector_dim: int = 768
    timestamp: str = "Recently"
    priority: str = "medium"
    status: str = "open"
    duration_minutes: int = 60
    scheduled_start: Optional[str] = None
    scheduled_end: Optional[str] = None
    is_fixed: bool = False
    description: Optional[str] = None
    due_date: Optional[str] = None
    due_at: Optional[str] = None
    cognitive_conflict: Optional[Dict[str, Any]] = None


# One week: no single task may claim more (bounds the scheduler and Week Rehearsal work per task).
MAX_TASK_DURATION_MINUTES = 10080


class CreateTaskRequest(BaseModel):
    title: str
    domain: Optional[str] = "general"
    project: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = "medium"
    status: Optional[str] = "open"
    description: Optional[str] = None
    notes: Optional[str] = None
    duration_minutes: Optional[int] = Field(default=60, le=MAX_TASK_DURATION_MINUTES)
    scheduled_start: Optional[str] = None
    scheduled_end: Optional[str] = None
    is_fixed: Optional[bool] = False
    shift_existing: Optional[bool] = False
    allow_different_thing: Optional[bool] = False
    allow_duplicate: Optional[bool] = False


class UpdateTaskRequest(BaseModel):
    title: Optional[str] = None
    domain: Optional[str] = None
    project: Optional[str] = None
    due_date: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None
    description: Optional[str] = None
    notes: Optional[str] = None
    duration_minutes: Optional[int] = Field(default=None, le=MAX_TASK_DURATION_MINUTES)
    scheduled_start: Optional[str] = None
    scheduled_end: Optional[str] = None
    is_fixed: Optional[bool] = None


class StreamChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None
    domain: Optional[str] = None
    tone: Optional[str] = None
    include_demo: bool = False
    mode: Optional[str] = None
    tz: Optional[str] = None
    request_id: Optional[str] = None
    specialist_id: Optional[str] = None
    specialistId: Optional[str] = None
    target_message_id: Optional[str] = None
    target_message_content: Optional[str] = None

    def get_specialist_id(self) -> Optional[str]:
        return self.specialist_id or self.specialistId


class AgentRequest(BaseModel):
    goal: str
    domain: Optional[str] = None
    max_steps: Optional[int] = 8
    enable_critic: Optional[bool] = True
    conversation_id: Optional[str] = None
    run_id: Optional[str] = None
    include_demo: bool = False
    action: Optional[str] = None
    feedback: Optional[str] = None


class AgentConfirmRequest(BaseModel):
    run_id: str
    confirmed: bool = True
    response_text: Optional[str] = None
    actions: Optional[List[Dict[str, Any]]] = None


class AgentUndoRequest(BaseModel):
    run_id: Optional[str] = None
    audit_log_id: Optional[int] = None


class FeasibilityRequest(BaseModel):
    days: Optional[int] = 5
    hours_per_day: Optional[float] = 4.0
    domain: Optional[str] = None
    include_demo: bool = False


class ProposeScheduleBody(BaseModel):
    target_date: Optional[str] = None
    domain: Optional[str] = None
    task_ids: Optional[List[int]] = None
    include_demo: bool = False


class CommitScheduleBody(BaseModel):
    assignments: List[Dict[str, Any]]
    rationale: Optional[str] = "Committed via Compass Schedule API"
    include_demo: bool = False


_PREF_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$")


class UpdatePreferencesBody(BaseModel):
    work_start_time: Optional[str] = None
    work_end_time: Optional[str] = None
    work_days: Optional[List[int]] = None
    buffer_minutes: Optional[int] = None

    # Decision: hours must be two digits ("09:00", not "9:00"), matching what
    # <input type="time"> emits. Values are normalised to "HH:MM:SS".

    @field_validator("work_start_time", "work_end_time", mode="before")
    @classmethod
    def _validate_time(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError("Time must be a string in HH:MM or HH:MM:SS format.")
        m = _PREF_TIME_RE.match(v.strip())
        if not m:
            raise ValueError("Time must be in 24-hour HH:MM or HH:MM:SS format.")
        return f"{m.group(1)}:{m.group(2)}:{m.group(3) or '00'}"

    @field_validator("work_days", mode="before")
    @classmethod
    def _validate_work_days(cls, v: Any) -> Optional[List[int]]:
        if v is None:
            return None
        if not isinstance(v, (list, tuple)) or not v:
            raise ValueError("work_days must be a non-empty list of weekday numbers.")
        if any(isinstance(d, bool) or not isinstance(d, int) for d in v):
            raise ValueError("work_days must contain only integers.")
        if any(d < 1 or d > 7 for d in v):
            raise ValueError("work_days values must be between 1 (Mon) and 7 (Sun).")
        if len(set(v)) != len(v):
            raise ValueError("work_days must not contain duplicates.")
        return sorted(v)

    @field_validator("buffer_minutes", mode="before")
    @classmethod
    def _validate_buffer(cls, v: Any) -> Optional[int]:
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("buffer_minutes must be an integer.")
        if v < 0 or v > 120:
            raise ValueError("buffer_minutes must be between 0 and 120.")
        return v


class SelectAccountBody(BaseModel):
    email: Optional[str] = None
    user_id: Optional[str] = None
    display_name: Optional[str] = None


class QuickConnectBody(BaseModel):
    email: Optional[str] = None
    auth_code: Optional[str] = None


class AddDependencyBody(BaseModel):
    depends_on_task_id: Optional[int] = None
    prerequisite_task_id: Optional[int] = None

    def get_prerequisite_id(self) -> int:
        val = self.depends_on_task_id if self.depends_on_task_id is not None else self.prerequisite_task_id
        if val is None:
            raise ValueError("Field depends_on_task_id or prerequisite_task_id is required")
        return val


class ReactiveCheckBody(BaseModel):
    event_type: str = "task_rescheduled"
    task_id: Optional[int] = None
    current_time: Optional[str] = None
    include_demo: bool = False

