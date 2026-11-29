"""
Compass — LLM Router using Nemotron-3 Nano.

Dispatches user messages to skills via native OpenAI function calling.
Probed and verified on Nebius Token Factory with nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B.
"""

import asyncio
import json
import logging
import time
from datetime import date
from typing import Any, Optional, Tuple
from openai import AsyncOpenAI
from backend.config import get_settings
from backend.skills import TOOL_DEFINITIONS
from backend.router_helpers import (
    MONTH_MAP,
    MONTHS_MAP,
    DAYS_OF_WEEK,
    parse_natural_due_date,
    is_task_mutation_request,
    is_explicit_task_creation,
    is_undo_request,
    is_pending_action_confirm,
    is_pending_action_cancel,
    is_chat_delete_intent,
    _parse_time,
    _parse_natural_date,
    _extract_task_creation_args,
    message_needs_tools,
    is_greeting_intent,
    is_schedule_or_agent_intent,
    is_tavily_verification_intent,
    extract_verification_target,
    resolve_verification_claim_and_entity,
    _fallback_route,
    is_external_project_request,
    _current_today,
    unsupported_capability_reply,
    parse_feasibility_intent,
)
from backend.services.chat_preferences import parse_preferences_intent
from backend.services.task_intake_llm import extract_prose_tasks, llm_available, looks_like_prose_task_list
from backend.services.task_intake_parse import parse_task_list
from backend.services.add_task_phrase import as_english_add_task, starts_with_add_task
from backend.services.task_intent import CAPABILITY_REPLY, blocks_task_creation, is_capability_question

logger = logging.getLogger("compass.router")
settings = get_settings()

TOOLS = TOOL_DEFINITIONS

# Long planning answers need room: reasoning models can burn a small budget on hidden thinking.
DIRECT_ANSWER_MAX_TOKENS = 3000
DIRECT_ANSWER_TIMEOUT_S = 60.0
DIRECT_ANSWER_MIN_USEFUL_CHARS = 600
DIRECT_ANSWER_SYSTEM_PROMPT = (
    "You are Compass, an expert planning and engineering copilot for students, developers and hackathon teams. "
    "The user describes a project, event or technical question. Answer it directly and completely: put the "
    "concrete answer first, use headings and short lists, give specific times, steps and trade-offs where asked, "
    "name the main risks and what to cut when asked, and keep it to about 500 words. Use at most one table; keep "
    "every table row on one line and separate several items in a cell with <br>. Never stop mid-sentence or leave "
    "a list or table unfinished. Do not ask clarifying questions unless the request cannot be answered without one."
)
DIRECT_ANSWER_HISTORY_ITEMS = 4
DIRECT_ANSWER_HISTORY_CHARS = 1500
DIRECT_ANSWER_CUT_NOTE = "\n\n_(The answer was cut short — ask me to continue.)_"
RETRY_MAX_TOKENS_CAP = 4096


import openai

_cached_openai_client: Optional[AsyncOpenAI] = None


def get_openai_client() -> AsyncOpenAI:
    """Return configured AsyncOpenAI client for Nebius Token Factory with connection reuse."""
    global _cached_openai_client
    if not isinstance(openai.AsyncOpenAI, type) or hasattr(openai.AsyncOpenAI, "_mock_return_value"):
        return openai.AsyncOpenAI(
            api_key=settings.NEBIUS_API_KEY,
            base_url=settings.NEBIUS_BASE_URL,
            timeout=15.0,
        )
    client = _cached_openai_client
    if client is None:
        client = openai.AsyncOpenAI(
            api_key=settings.NEBIUS_API_KEY,
            base_url=settings.NEBIUS_BASE_URL,
            timeout=15.0,
        )
        _cached_openai_client = client
    return client


async def _answer_external_project_request(
    client: Any, message: str, history: Optional[list[dict[str, str]]]
) -> Optional[str]:
    """Answer a user-described project/planning request with a short, focused prompt.

    Deliberately avoids the router's tool-oriented system prompt and memory context.
    Returns None when every model fails or only produces a short truncated reply.
    """
    from backend.services.usage import record_usage

    recent = [
        {"role": h["role"], "content": h["content"][:DIRECT_ANSWER_HISTORY_CHARS]}
        for h in (history or [])
        if isinstance(h, dict) and h.get("role") in ("user", "assistant") and isinstance(h.get("content"), str)
    ][-DIRECT_ANSWER_HISTORY_ITEMS:]
    answer_messages: Any = [
        {"role": "system", "content": DIRECT_ANSWER_SYSTEM_PROMPT},
        *recent,
        {"role": "user", "content": message},
    ]
    try:
        answer_client = client.with_options(timeout=DIRECT_ANSWER_TIMEOUT_S, max_retries=0)
    except (AttributeError, TypeError):
        answer_client = client
    for answer_model in (settings.ROUTER_MODEL, settings.SKILL_MODEL):
        try:
            t0 = time.perf_counter()
            response: Any = await answer_client.chat.completions.create(
                model=answer_model,
                messages=answer_messages,
                max_tokens=DIRECT_ANSWER_MAX_TOKENS,
                temperature=0.5,
                stream=False,
            )
            dur_ms = int((time.perf_counter() - t0) * 1000)
        except Exception as err:
            logger.warning("Direct project answer failed on %s (%s)", answer_model, type(err).__name__)
            continue
        usage = getattr(response, "usage", None)
        record_usage(
            answer_model,
            usage.prompt_tokens if usage else max(len(message.split()) * 2, 64),
            usage.completion_tokens if usage else 50,
            duration_ms=dur_ms,
        )
        choices = getattr(response, "choices", None)
        msg = getattr(choices[0], "message", None) if choices else None
        reply = (getattr(msg, "content", "") or "").strip() if msg else ""
        was_cut = getattr(choices[0], "finish_reason", None) == "length" if choices else False
        if reply and was_cut:
            if len(reply) < DIRECT_ANSWER_MIN_USEFUL_CHARS:
                logger.warning(
                    "Direct project answer from %s was truncated (%d chars); trying next model",
                    answer_model,
                    len(reply),
                )
                continue
            return reply + DIRECT_ANSWER_CUT_NOTE
        if reply:
            return reply
        logger.warning("Direct project answer from %s was empty", answer_model)
    return None


async def _external_answer_or_none(
    client: Any, message: str, history: Optional[list[dict[str, str]]]
) -> Optional[str]:
    """Direct answer for external-project requests only; None for everything else."""
    if not is_external_project_request(message):
        return None
    return await _answer_external_project_request(client, message, history)


async def _prose_task_items(message: str) -> list[dict]:
    """Tasks extracted from a prose list by one validated model call; [] on any failure."""
    from dataclasses import asdict

    try:
        items = await extract_prose_tasks(get_openai_client(), settings.ROUTER_MODEL, message)
    except Exception as e:
        logger.warning("Prose task extraction failed (%s); falling back to normal routing", type(e).__name__)
        return []
    return [asdict(i) for i in items]


def _timeout_task_route(message: str) -> Optional[Tuple[str, dict[str, Any], str]]:
    """Deterministic add-task route for a short, non-question message that carries a date/time (used when the model times out)."""
    text = (message or "").strip()
    if not text or "?" in text or len(text.split()) > 14 or is_greeting_intent(text):
        return None
    args = _extract_task_creation_args(text)
    if not args.get("due_date"):
        return None
    args["title"] = args.get("title") or text
    return "add_task", args, ""

ROUTER_PREPASS_BUDGET_S = 15.0


async def route_message(
    message: str,
    history: Optional[list[dict[str, str]]] = None,
    memory_context: Optional[str] = None,
    target_message_id: Optional[str] = None,
    target_message_content: Optional[str] = None,
    pool: Optional[Any] = None,
    user_id: Optional[str] = None,
    tone: Optional[str] = None,
) -> Tuple[Optional[str], Optional[dict[str, Any]], str]:
    """Route with a hard time budget; on timeout use the deterministic route so add-task messages still get a card."""
    try:
        return await asyncio.wait_for(
            _route_message_inner(
                message, history, memory_context, target_message_id, target_message_content, pool, user_id, tone,
            ),
            ROUTER_PREPASS_BUDGET_S,
        )
    except asyncio.TimeoutError:
        logger.warning("router_prepass_timeout stage=route_message budget_s=%s; using deterministic route", ROUTER_PREPASS_BUDGET_S)
        if is_task_mutation_request(message) or is_explicit_task_creation(message):
            return "add_task", _extract_task_creation_args(message), ""
        return _timeout_task_route(message) or _fallback_route(message, history, tone=tone)


async def _route_message_inner(
    message: str,
    history: Optional[list[dict[str, str]]] = None,
    memory_context: Optional[str] = None,
    target_message_id: Optional[str] = None,
    target_message_content: Optional[str] = None,
    pool: Optional[Any] = None,
    user_id: Optional[str] = None,
    tone: Optional[str] = None,
) -> Tuple[Optional[str], Optional[dict[str, Any]], str]:
    """Route a message through Nemotron-3 Nano using native tool calling.

    Returns:
        (skill_name, tool_arguments, text_response)
    """
    if is_capability_question(message):
        return None, None, CAPABILITY_REPLY
    unsupported = unsupported_capability_reply(message)
    if unsupported:
        return None, None, unsupported
    from backend.services.chat_account_guard import is_account_deletion_request, wants_bulk_complete
    if is_account_deletion_request(message):
        return "account_guard", {"bulk_complete": wants_bulk_complete(message)}, ""
    if is_pending_action_confirm(message):
        return "pending_action_confirm", {"message": message}, ""
    if is_pending_action_cancel(message):
        return "pending_action_cancel", {"message": message}, ""
    feas_args = parse_feasibility_intent(message)
    if feas_args is not None:
        return "assess_feasibility", feas_args, ""
    pref_args = parse_preferences_intent(message)
    if pref_args is not None:
        return "update_preferences", pref_args, ""
    is_del, is_clear, del_target = is_chat_delete_intent(message)
    if is_del:
        return "chat_delete_task", {"query": del_target, "clear_all": is_clear}, ""
    if is_undo_request(message):
        return "undo", {"message": message}, ""
    if parse_task_list(message) is not None:
        return "add_tasks_preview", {"message": message}, ""
    if looks_like_prose_task_list(message) and llm_available(settings.NEBIUS_API_KEY):
        prose_items = await _prose_task_items(message)
        if prose_items:
            return "add_tasks_preview", {"message": message, "items": prose_items}, ""
    if is_explicit_task_creation(message) or (starts_with_add_task(message) and not blocks_task_creation(message)):
        extracted = _extract_task_creation_args(as_english_add_task(message))
        if not extracted.get("title"):
            return None, None, "What would you like to name this task? Please provide a title or description."
        if starts_with_add_task(message):
            return "add_task", extracted, ""  # the command wins over the model and the other routes
    if is_tavily_verification_intent(message):
        claim, entity = await resolve_verification_claim_and_entity(
            message=message,
            history=history,
            target_message_id=target_message_id,
            target_message_content=target_message_content,
            pool=pool,
            user_id=user_id,
        )
        if not claim:
            return None, None, "I couldn't find a specific claim or deadline to verify. Could you specify which statement or deadline you would like me to check?"
        return "verify_with_tavily", {"claim": claim, "target_entity": entity, "target_message_id": target_message_id}, ""
    if is_schedule_or_agent_intent(message):
        return "agent", {"goal": message}, ""

    from backend.router_helpers import PUBLIC_EVENT_INDICATORS, PERSONAL_SCOPE_TRIGGERS
    msg_l = message.lower()
    if any(ind in msg_l for ind in PUBLIC_EVENT_INDICATORS) and not any(p in msg_l for p in PERSONAL_SCOPE_TRIGGERS):
        return "search_web", {"query": message}, ""

    client = get_openai_client()
    import unittest.mock
    is_mocked = isinstance(client, (unittest.mock.Mock, unittest.mock.MagicMock)) or hasattr(client, "_mock_return_value")
    is_placeholder_key = (
        not settings.NEBIUS_API_KEY
        or settings.NEBIUS_API_KEY.startswith("your_nebius")
        or settings.NEBIUS_API_KEY.startswith("mock")
        or settings.NEBIUS_API_KEY in ("mock", "mock-key-not-used-in-tests")
    ) and not is_mocked
    if is_placeholder_key:
        return _fallback_route(message, history, tone=tone)
    today_iso = _current_today().isoformat()
    system_prompt = (
        f"You are Compass, an intelligent personal assistant with persistent memory across chat sessions. "
        f"Today's date is {today_iso}. When extracting dates without a specified year (e.g. '30th oct' or 'next week'), "
        f"always resolve them relative to today's date ({today_iso}) into the current or upcoming year ({today_iso[:4]}), NEVER a past year. "
        f"You maintain context across conversation history AND prior chats/plans. "
        f"When the user asks follow-up questions about a deadline or task explicitly stated in immediate conversation history (such as 'When is that demo video due again?'), "
        f"answer directly from the conversation history, confirming the deadline mentioned earlier. Do not query tasks unless the user asks to look up or verify recorded database entries. "
        f"When the user asks what they asked earlier, recalls past decisions, or asks to plan or schedule without clashing, "
        f"refer to the provided long-term workspace memory and active schedule. "
        f"CRITICAL: When the user requests adding, scheduling, or tracking a task, action item, or deadline, "
        f"you MUST call the add_task tool with properly extracted fields. "
        f"When the user asks what to work on first right now, asks what task to start with, asks for a daily roadmap, or asks to prioritize deadlines/tasks, "
        f"call the query_tasks tool with intent='roadmap' to identify and prioritize active deliverables. "
        f"Only call query_tasks for the user's OWN tracked tasks and deadlines. "
        f"When the user asks you to plan a project, event or build that they describe in the message (for example a hackathon plan), answer directly with a concrete, structured plan (headings, hour/phase breakdown, risks, what to cut) instead of calling a tool. "
        f"When the user asks whether their overall workload is achievable or feasible, whether they have enough hours/capacity, what to drop, or asks for a workload feasibility review, "
        f"call the assess_feasibility tool with extracted days and hours_per_day. "
        f"For direct factual questions and acronym queries, state the canonical full form clearly (e.g. for RISC, 'Reduced Instruction Set Computer') and keep definitions concise (under 80 words) without sprawling essays unless the user asks for a deep dive. "
        f"When the user makes an open-ended or vague request for help without specific details (e.g. 'Can you help me with my work?'), respond with a friendly, brief clarifying question (under 60 words) asking what specific domain or project they would like to focus on (such as coursework, hackathons, or tracking tasks). "
        f"For general inquiries or conversation, respond directly with helpful, concise text."
    )
    if memory_context:
        system_prompt += f"\n\n[WORKSPACE MEMORY & PAST SESSIONS - USE TO PREVENT SCHEDULE CLASHES & RECALL PAST CONTEXT]:\n{memory_context}"

    messages: Any = [
        {
            "role": "system",
            "content": system_prompt,
        }
    ]

    if history:
        messages.extend(history)

    messages.append({"role": "user", "content": message})
    needs_tools = message_needs_tools(message)
    tools: Any = TOOLS if needs_tools else None
    is_explicit_add_task = is_task_mutation_request(message) or is_explicit_task_creation(message)

    max_router_attempts = 2
    router_max_tokens = 1024
    for attempt in range(1, max_router_attempts + 1):
        try:
            call_kwargs: dict[str, Any] = {
                "model": settings.ROUTER_MODEL,
                "messages": messages,
                "max_tokens": router_max_tokens,
                "stream": False,
            }
            if tools:
                call_kwargs["tools"] = tools
                call_kwargs["tool_choice"] = "auto"

            t0 = time.perf_counter()
            response: Any = await client.chat.completions.create(**call_kwargs)
            dur_ms = int((time.perf_counter() - t0) * 1000)

            from backend.services.usage import record_usage
            usage = getattr(response, "usage", None)
            p_tok = usage.prompt_tokens if usage else max(len(message.split()) * 2, 64)
            c_tok = usage.completion_tokens if usage else 50
            record_usage(settings.ROUTER_MODEL, p_tok, c_tok, duration_ms=dur_ms)

            choices = getattr(response, "choices", None)
            if not choices:
                if attempt < max_router_attempts and not is_explicit_add_task:
                    logger.warning("Router received empty choices on attempt %d; retrying once", attempt)
                    continue
                direct = await _external_answer_or_none(client, message, history)
                if direct:
                    return None, None, direct
                return _fallback_route(message, history, tone=tone)

            choice = choices[0]
            choice_msg = getattr(choice, "message", None)
            tool_calls = getattr(choice_msg, "tool_calls", None) if choice_msg else None

            if tool_calls:
                tc: Any = tool_calls[0]
                func_name = getattr(getattr(tc, "function", None), "name", None) or getattr(tc, "name", "add_task")
                raw_args = getattr(getattr(tc, "function", None), "arguments", "{}") or "{}"

                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except Exception as e:
                    logger.warning(f"Failed to parse function arguments JSON ({e}): {raw_args}")
                    args = {"title": message}

                # Guard against model misrouting an explicit task creation command to query_tasks or another tool
                if is_explicit_add_task and func_name != "add_task":
                    fallback_args = _extract_task_creation_args(message)
                    if not fallback_args.get("title"):
                        return None, None, "What would you like to name this task? Please provide a title or description."
                    func_name = "add_task"
                    args = {**fallback_args, **{k: v for k, v in args.items() if k in ("domain", "due_date", "priority") and v}}

                if func_name == "add_task":
                    if blocks_task_creation(message):
                        reply = await _external_answer_or_none(client, message, history)
                        if reply:
                            return None, None, reply
                        return _fallback_route(message, history, tone=tone)
                    extracted = _extract_task_creation_args(message)
                    if not args.get("title") and extracted.get("title"):
                        args["title"] = extracted["title"]
                    if not args.get("due_date") and extracted.get("due_date"):
                        args["due_date"] = extracted["due_date"]
                    if extracted.get("time_str"):
                        args["time_str"] = extracted["time_str"]
                    if not args.get("title"):
                        return None, None, "What would you like to name this task? Please provide a title or description."

                if func_name == "query_tasks" and is_external_project_request(message):
                    # The model hijacked a general project-planning question; answer it directly.
                    reply = await _answer_external_project_request(client, message, history)
                    if reply:
                        return None, None, reply
                    return _fallback_route(message, history)

                logger.info(f"Router invoked tool: {func_name} with args: {args}")
                return func_name, args, ""
            else:
                # Fallback if model responded with conversational text to an explicit task creation command
                if is_explicit_add_task:
                    extracted = _extract_task_creation_args(message)
                    if not extracted.get("title"):
                        return None, None, "What would you like to name this task? Please provide a title or description."
                    return "add_task", extracted, ""

                reply = (getattr(choice_msg, "content", "") or "").strip() if choice_msg else ""
                if not reply:
                    if attempt < max_router_attempts and not is_greeting_intent(message) and not is_schedule_or_agent_intent(message):
                        logger.warning("Router received empty completion content on attempt %d; retrying once", attempt)
                        if getattr(choice, "finish_reason", None) == "length":
                            router_max_tokens = min(router_max_tokens * 3, RETRY_MAX_TOKENS_CAP)
                        continue
                    if is_greeting_intent(message):
                        return None, None, "How can I help you today? I'm here to help you manage tasks, coursework, and deadlines."
                    if is_schedule_or_agent_intent(message):
                        return "agent", {"goal": message}, ""
                    direct = await _external_answer_or_none(client, message, history)
                    if direct:
                        return None, None, direct
                    return _fallback_route(message, history, tone=tone)

                return None, None, reply

        except Exception as e:
            err_type = type(e).__name__
            if attempt < max_router_attempts and not is_explicit_add_task:
                logger.warning("Nebius router transient failure on attempt %d (%s); retrying once", attempt, err_type)
                continue
            logger.error("Nebius router invocation failed: %s", err_type)
            if is_task_mutation_request(message) or is_explicit_task_creation(message):
                return "add_task", _extract_task_creation_args(message), ""
            if is_schedule_or_agent_intent(message):
                return "agent", {"goal": message}, ""
            direct = await _external_answer_or_none(client, message, history)
            if direct:
                return None, None, direct
            return _fallback_route(message, history, tone=tone)

    return _fallback_route(message, history, tone=tone)
