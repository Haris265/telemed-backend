"""Clinic portal bot turn engine (tool-calling loop)."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from .context import ClinicAdminContext
from .llm import get_portal_chat_model
from .prompts import build_system_prompt
from .session_store import append_message, load_session, save_session
from .tools import build_admin_tools

logger = logging.getLogger(__name__)

FALLBACK_REPLY = (
    "Sorry, I could not complete that right now. Please try again in a moment."
)
LLM_AUTH_REPLY = (
    "Clinic portal bot is misconfigured (LLM API key). Contact platform support."
)


@dataclass
class TurnResult:
    reply: str
    session_id: str
    outcome: str = "ok"
    status: int = 200
    tool_calls_made: int = 0
    slot_buttons: list[dict[str, Any]] = field(default_factory=list)


def _max_tool_rounds() -> int:
    return int(getattr(settings, "CLINIC_PORTAL_BOT_MAX_TOOL_ROUNDS", 6))


def _turn_budget() -> float:
    return float(getattr(settings, "CLINIC_PORTAL_BOT_TURN_TIME_BUDGET_SECONDS", 45))


def _user_input_max() -> int:
    return int(getattr(settings, "CLINIC_PORTAL_BOT_USER_INPUT_MAX_CHARS", 2000))


def _reply_max() -> int:
    return int(getattr(settings, "CLINIC_PORTAL_BOT_REPLY_MAX_CHARS", 2500))


def _is_llm_auth_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(
        token in text
        for token in ("401", "unauthorized", "invalid api key", "authentication")
    )


def _tool_map(tools) -> dict[str, Any]:
    return {t.name: t for t in tools}


def _run_tool_loop(model, tools, messages: list, *, deadline: float) -> tuple[AIMessage, int]:
    bound = model.bind_tools(tools, parallel_tool_calls=False)
    tool_by_name = _tool_map(tools)
    last: AIMessage | None = None
    tool_calls_made = 0
    for _round in range(_max_tool_rounds()):
        if time.monotonic() > deadline:
            break
        response = bound.invoke(messages)
        last = response
        messages.append(response)
        tool_calls = getattr(response, "tool_calls", None) or []
        if not tool_calls:
            return response, tool_calls_made
        for call in tool_calls:
            name = call.get("name") if isinstance(call, dict) else getattr(call, "name", "")
            args = call.get("args") if isinstance(call, dict) else getattr(call, "args", {})
            call_id = (
                call.get("id") if isinstance(call, dict) else getattr(call, "id", "")
            ) or name
            tool = tool_by_name.get(name)
            tool_calls_made += 1
            if tool is None:
                content = (
                    '{"ok":false,"error":{"code":"invalid_argument","message":"Unknown tool"}}'
                )
            else:
                try:
                    content = tool.invoke(args or {})
                except Exception:
                    logger.exception("Clinic portal tool failed: %s", name)
                    content = (
                        '{"ok":false,"error":{"code":"internal_error",'
                        '"message":"Tool failed"}}'
                    )
            messages.append(
                ToolMessage(content=str(content), tool_call_id=call_id, name=name)
            )

    messages.append(
        HumanMessage(
            content=(
                "Please answer the clinic admin now using what you already have. "
                "If open slots were loaded, tell them to tap a slot button. "
                "Reply in their language (Roman Urdu or English). Do not call tools."
            )
        )
    )
    response = model.invoke(messages)
    return response, tool_calls_made


def run_clinic_admin_turn(
    *,
    ctx: ClinicAdminContext,
    message: str,
    session_id: str | None = None,
) -> TurnResult:
    started = time.monotonic()
    text = (message or "").strip()[: _user_input_max()]
    if not text:
        return TurnResult(
            reply="Please type a message.",
            session_id=session_id or "",
            outcome="empty",
            status=400,
        )

    session = load_session(ctx.clinic_id, ctx.user_id, session_id)
    # Fresh turn: clear previous buttons unless tools refresh them
    session["last_slot_buttons"] = []

    tools = build_admin_tools(ctx, session)
    system = build_system_prompt(ctx)
    messages: list = [SystemMessage(content=system)]
    for msg in session.get("messages") or []:
        if msg.get("r") == "user":
            messages.append(HumanMessage(content=msg.get("c") or ""))
        elif msg.get("r") == "assistant":
            messages.append(AIMessage(content=msg.get("c") or ""))
    messages.append(HumanMessage(content=text))

    deadline = started + _turn_budget()
    try:
        model = get_portal_chat_model()
        ai, tool_calls_made = _run_tool_loop(model, tools, messages, deadline=deadline)
        reply = (getattr(ai, "content", None) or FALLBACK_REPLY).strip()
        if isinstance(reply, list):
            parts = []
            for block in reply:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(block.get("text") or "")
                else:
                    parts.append(str(block))
            reply = "".join(parts).strip() or FALLBACK_REPLY
        if not reply:
            reply = FALLBACK_REPLY
        reply = reply[: _reply_max()]

        slot_buttons = list(session.get("last_slot_buttons") or [])
        append_message(session, "user", text)
        append_message(session, "assistant", reply)
        save_session(session)
        return TurnResult(
            reply=reply,
            session_id=str(session.get("session_id") or ""),
            outcome="ok",
            status=200,
            tool_calls_made=tool_calls_made,
            slot_buttons=slot_buttons,
        )
    except Exception as exc:
        logger.exception(
            "clinic_portal_bot_turn failed clinic_id=%s user_id=%s",
            ctx.clinic_id,
            ctx.user_id,
        )
        if _is_llm_auth_error(exc):
            return TurnResult(
                reply=LLM_AUTH_REPLY,
                session_id=str(session.get("session_id") or ""),
                outcome="llm_auth_error",
                status=503,
            )
        return TurnResult(
            reply=FALLBACK_REPLY,
            session_id=str(session.get("session_id") or ""),
            outcome="llm_error",
            status=503,
        )
