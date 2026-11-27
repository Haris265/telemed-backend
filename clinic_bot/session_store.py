"""Chat sessions for clinic portal bot (Redis with in-memory fallback)."""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

from django.conf import settings

from .redis_client import ClinicBotRedisUnavailable, require_redis

logger = logging.getLogger(__name__)

KEY_PREFIX = "cpbot:"

# Process-local fallback when Redis is unavailable (local USE_REDIS=0, etc.)
_MEMORY: dict[str, str] = {}
_logged_memory_fallback = False


def session_ttl_seconds() -> int:
    return int(getattr(settings, "CLINIC_PORTAL_BOT_SESSION_TTL_SECONDS", 604800))


def max_session_messages() -> int:
    return int(getattr(settings, "CLINIC_PORTAL_BOT_MAX_SESSION_MESSAGES", 20))


def session_key(clinic_id: int, user_id: int, session_id: str) -> str:
    return f"{KEY_PREFIX}sess:{clinic_id}:{user_id}:{session_id}"


def _now_ts() -> int:
    return int(time.time())


def _use_redis_disabled() -> bool:
    flag = str(getattr(settings, "USE_REDIS", "auto") or "auto").lower()
    return flag in ("0", "false", "no", "off")


def _prefer_memory() -> bool:
    return _use_redis_disabled()


def _log_memory_fallback_once(reason: str) -> None:
    global _logged_memory_fallback
    if _logged_memory_fallback:
        return
    _logged_memory_fallback = True
    logger.warning(
        "Clinic portal bot using in-memory sessions (%s). "
        "Not shared across workers; start Redis for production.",
        reason,
    )


def _get_redis_or_none():
    if _prefer_memory():
        _log_memory_fallback_once("USE_REDIS disabled")
        return None
    try:
        return require_redis()
    except ClinicBotRedisUnavailable as exc:
        _log_memory_fallback_once(f"redis unavailable: {exc}")
        return None


def new_session(clinic_id: int, user_id: int, session_id: str | None = None) -> dict:
    return {
        "v": 1,
        "session_id": session_id or str(uuid.uuid4()),
        "clinic_id": clinic_id,
        "user_id": user_id,
        "messages": [],
        "updated_at": _now_ts(),
    }


def _parse_session(raw: str | None, clinic_id: int, user_id: int, sid: str) -> dict:
    if not raw:
        return new_session(clinic_id, user_id, sid)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(
            "Corrupt clinic bot session clinic=%s user=%s; resetting",
            clinic_id,
            user_id,
        )
        return new_session(clinic_id, user_id, sid)
    if data.get("v") != 1:
        return new_session(clinic_id, user_id, sid)
    data["session_id"] = sid
    data["clinic_id"] = clinic_id
    data["user_id"] = user_id
    return data


def load_session(clinic_id: int, user_id: int, session_id: str | None) -> dict:
    sid = (session_id or "").strip() or str(uuid.uuid4())
    key = session_key(clinic_id, user_id, sid)
    client = _get_redis_or_none()
    if client is None:
        return _parse_session(_MEMORY.get(key), clinic_id, user_id, sid)
    raw = client.get(key)
    return _parse_session(raw, clinic_id, user_id, sid)


def save_session(session: dict) -> None:
    session["updated_at"] = _now_ts()
    key = session_key(
        int(session["clinic_id"]),
        int(session["user_id"]),
        str(session["session_id"]),
    )
    payload = json.dumps(session, ensure_ascii=False)
    client = _get_redis_or_none()
    if client is None:
        _MEMORY[key] = payload
        return
    client.set(key, payload, ex=session_ttl_seconds())


def delete_session(clinic_id: int, user_id: int, session_id: str) -> None:
    key = session_key(clinic_id, user_id, session_id)
    client = _get_redis_or_none()
    if client is None:
        _MEMORY.pop(key, None)
        return
    client.delete(key)


def clear_memory_sessions() -> None:
    """Test helper: wipe in-memory sessions."""
    _MEMORY.clear()


def append_message(session: dict, role: str, content: str) -> None:
    text = (content or "")[:4000]
    messages = session.setdefault("messages", [])
    messages.append({"r": role, "c": text, "t": _now_ts()})
    max_msgs = max_session_messages()
    if len(messages) > max_msgs:
        session["messages"] = messages[-max_msgs:]


def session_messages_as_lc(session: dict) -> list[dict[str, Any]]:
    """Return role/content pairs for building LangChain messages."""
    out: list[dict[str, Any]] = []
    for msg in session.get("messages") or []:
        role = msg.get("r")
        if role in ("user", "assistant"):
            out.append({"role": role, "content": msg.get("c") or ""})
    return out
