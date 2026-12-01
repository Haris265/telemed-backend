"""Clinic-admin LangChain tools bound to ClinicAdminContext."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from django.conf import settings
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ValidationError

from clinic_bot.context import ClinicAdminContext

from .appointments import build_appointment_tools
from .billing import build_billing_tools
from .dashboard import build_dashboard_tools
from .doctors import build_doctor_tools

logger = logging.getLogger(__name__)


def ok(data: Any) -> str:
    return json.dumps({"ok": True, "data": data}, ensure_ascii=False, default=str)


def err(code: str, message: str, hint: str = "") -> str:
    payload: dict[str, Any] = {"ok": False, "error": {"code": code, "message": message}}
    if hint:
        payload["error"]["hint"] = hint
    return json.dumps(payload, ensure_ascii=False)


def truncate_tool_result(text: str) -> str:
    max_chars = int(getattr(settings, "CLINIC_PORTAL_BOT_TOOL_RESULT_MAX_CHARS", 4000))
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…"


def wrap_tool(
    name: str,
    description: str,
    args_schema: type[BaseModel],
    fn: Callable[..., str],
) -> StructuredTool:
    def _run(**kwargs) -> str:
        try:
            validated = args_schema(**kwargs)
        except ValidationError as exc:
            return err(
                "invalid_argument",
                "Invalid tool arguments.",
                hint=str(exc.errors()[:3]),
            )
        try:
            result = fn(**validated.model_dump())
        except Exception:
            logger.exception("Tool %s failed", name)
            return err("internal_error", "Something went wrong. Please try again.")
        return truncate_tool_result(result)

    return StructuredTool.from_function(
        func=_run,
        name=name,
        description=description,
        args_schema=args_schema,
    )


def require_unlocked(ctx: ClinicAdminContext) -> str | None:
    if ctx.access_locked:
        return err(
            "package_locked",
            "Clinic package is inactive or unpaid. Accept offer and pay invoice to unlock.",
            hint=ctx.lock_reason or "",
        )
    return None


def serializer_errors(serializer) -> str:
    return err(
        "validation_error",
        "Invalid input.",
        hint=json.dumps(serializer.errors, ensure_ascii=False, default=str),
    )


def build_admin_tools(
    ctx: ClinicAdminContext, session: dict | None = None
) -> list[StructuredTool]:
    tools: list[StructuredTool] = []
    tools.extend(build_dashboard_tools(ctx))
    tools.extend(build_doctor_tools(ctx))
    tools.extend(build_appointment_tools(ctx, session))
    tools.extend(build_billing_tools(ctx))
    return tools
