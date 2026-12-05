"""Server-side booking honesty: block fake confirms; backup confirm on clear yes."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from assistant.prompts import detect_reply_language

logger = logging.getLogger(__name__)

# Clear patient affirmations only (not bare slot numbers like "1" / "2").
_AFFIRM_EXACT = frozenset(
    {
        "yes",
        "y",
        "yep",
        "yeah",
        "yup",
        "sure",
        "confirm",
        "confirmed",
        "haan",
        "han",
        "ha",
        "ji",
        "jee",
        "bilkul",
        "sahi",
        "theek",
        "thik",
    }
)
_AFFIRM_PHRASES = (
    "haan confirm",
    "han confirm",
    "ji confirm",
    "yes confirm",
    "confirm karo",
    "confirm kardo",
    "confirm kar do",
    "book karo",
    "book kardo",
    "book kar do",
    "haan book",
    "han book",
    "yes book",
    "theek hai",
    "thik hai",
    "haan theek",
    "ok book",
    "okay book",
    "go ahead",
    "please confirm",
    "please book",
)

_SUCCESS_CLAIM = re.compile(
    r"("
    r"\bbook(?:ing|ed)?\s+(?:confirm|ho\s+gay|hogay|successful|done|complete)"
    r"|\bconfirm(?:ed|ation)?\s+(?:ho\s+gay|hogay|successful|done)"
    r"|\bappointment\s+(?:book|confirm|scheduled|done)"
    r"|\btoken\s*[:=#]?\s*[A-Z]{1,4}-?\d{2,}"
    r"|\b[A-Z]{2}-\d{3}\b"
    r"|\bbook\s+ho\s+gay"
    r"|\bbooking\s+confirm"
    r")",
    re.IGNORECASE,
)


def is_affirmative(text: str) -> bool:
    raw = (text or "").strip().lower()
    if not raw:
        return False
    compact = re.sub(r"[!.?]+$", "", raw).strip()
    if compact in _AFFIRM_EXACT:
        return True
    for phrase in _AFFIRM_PHRASES:
        if phrase in compact:
            return True
    # Single-token yes-like after stripping punctuation.
    tokens = re.findall(r"[a-zA-Z]+", compact)
    if len(tokens) == 1 and tokens[0] in _AFFIRM_EXACT:
        return True
    if len(tokens) <= 3 and tokens and tokens[0] in _AFFIRM_EXACT:
        # e.g. "haan ji", "yes please"
        return True
    return False


def claims_booking_success(reply: str) -> bool:
    return bool(_SUCCESS_CLAIM.search(reply or ""))


def _parse_tool_payload(content: str) -> dict[str, Any]:
    try:
        data = json.loads(content or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        return {"ok": False}
    return data if isinstance(data, dict) else {"ok": False}


def record_tool_result(tool_results: list[dict[str, Any]], name: str, content: str) -> None:
    payload = _parse_tool_payload(content)
    tool_results.append(
        {
            "name": name,
            "ok": bool(payload.get("ok")),
            "payload": payload,
        }
    )


def confirm_success_data(tool_results: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in reversed(tool_results):
        if row.get("name") != "confirm_booking":
            continue
        if not row.get("ok"):
            continue
        data = (row.get("payload") or {}).get("data")
        if isinstance(data, dict) and data:
            return data
    return None


def _format_confirmed(data: dict[str, Any], *, roman_urdu: bool) -> str:
    doctor = data.get("doctor") or "Doctor"
    clinic = data.get("clinic") or ""
    date_label = data.get("date_label") or ""
    time_label = data.get("time_label") or ""
    fee = data.get("fee") or ""
    token = data.get("token_code") or ""
    if roman_urdu:
        lines = [
            "Booking confirm ho gayi.",
            f"- Doctor: {doctor}",
        ]
        if clinic:
            lines.append(f"- Clinic: {clinic}")
        if date_label:
            lines.append(f"- Date: {date_label}")
        if time_label:
            lines.append(f"- Time: {time_label}")
        if fee != "":
            lines.append(f"- Fee: Rs. {fee} (cash at clinic)")
        if token:
            lines.append(f"- Token: {token}")
        return "\n".join(lines)
    lines = [
        "Your booking is confirmed.",
        f"- Doctor: {doctor}",
    ]
    if clinic:
        lines.append(f"- Clinic: {clinic}")
    if date_label:
        lines.append(f"- Date: {date_label}")
    if time_label:
        lines.append(f"- Time: {time_label}")
    if fee != "":
        lines.append(f"- Fee: Rs. {fee} (cash at clinic)")
    if token:
        lines.append(f"- Token: {token}")
    return "\n".join(lines)


def _honest_not_confirmed(*, roman_urdu: bool, has_pending: bool, error_code: str = "") -> str:
    if error_code == "needs_name":
        if roman_urdu:
            return "Booking se pehle apna poora naam bata dein, phir haan likhein."
        return "Please share your full name first, then reply yes to confirm."
    if error_code == "slot_taken":
        if roman_urdu:
            return (
                "Woh time ab available nahi. Doosra open time number se choose karein."
            )
        return "That time is no longer available. Please choose another open time."
    if error_code == "active_appointment_exists":
        if roman_urdu:
            return (
                "Aapke paas pehle se ek active appointment hai. "
                "Pehle usay cancel karein, phir nayi booking ho sakti hai."
            )
        return (
            "You already have an active appointment. "
            "Cancel it first if you want a new booking."
        )
    if has_pending:
        if roman_urdu:
            return (
                "Draft ready hai, lekin abhi booking confirm nahi hui. "
                "Confirm ke liye haan / yes likhein."
            )
        return (
            "Your draft is ready, but the booking is not confirmed yet. "
            "Reply yes to confirm."
        )
    if roman_urdu:
        return (
            "Abhi booking confirm nahi hui. Pehle date/time choose karein, "
            "phir haan se confirm karein."
        )
    return (
        "The booking is not confirmed yet. Choose a date/time first, "
        "then reply yes to confirm."
    )


def _prepare_ok_this_turn(tool_results: list[dict[str, Any]]) -> bool:
    return any(
        row.get("name") == "prepare_booking" and row.get("ok") for row in tool_results
    )


def _bare_choice_index(user_text: str) -> int | None:
    raw = (user_text or "").strip()
    if not re.fullmatch(r"\d{1,2}", raw):
        return None
    return int(raw)


def _format_prepared(summary: dict[str, Any], *, roman_urdu: bool) -> str:
    doctor = summary.get("doctor") or "Doctor"
    clinic = summary.get("clinic") or ""
    day = summary.get("date") or ""
    time_label = summary.get("time") or ""
    fee = summary.get("fee") or ""
    if roman_urdu:
        lines = [
            "Draft ready hai. Confirm se pehle check kar lein:",
            f"- Doctor: {doctor}",
        ]
        if clinic:
            lines.append(f"- Clinic: {clinic}")
        if day:
            lines.append(f"- Date: {day}")
        if time_label:
            lines.append(f"- Time: {time_label}")
        if fee != "":
            lines.append(f"- Fee: Rs. {fee} (cash at clinic)")
        lines.append("Confirm ke liye haan / yes likhein.")
        return "\n".join(lines)
    lines = [
        "Draft ready. Please review before confirming:",
        f"- Doctor: {doctor}",
    ]
    if clinic:
        lines.append(f"- Clinic: {clinic}")
    if day:
        lines.append(f"- Date: {day}")
    if time_label:
        lines.append(f"- Time: {time_label}")
    if fee != "":
        lines.append(f"- Fee: Rs. {fee} (cash at clinic)")
    lines.append("Reply yes to confirm.")
    return "\n".join(lines)


def looks_like_patient_name(text: str) -> bool:
    t = (text or "").strip()
    if not t or is_affirmative(t) or _bare_choice_index(t) is not None:
        return False
    if len(t) < 2 or len(t) > 80:
        return False
    if re.search(r"\d{3,}", t):
        return False
    letters = re.findall(r"[A-Za-z]", t)
    return len(letters) >= 2


def maybe_set_patient_name(
    *,
    user_text: str,
    session: dict,
    tools_by_name: dict[str, Any],
    tool_results: list[dict[str, Any]],
) -> bool:
    if (session.get("patient_name") or "").strip():
        return False
    pending = session.get("pending")
    if not (isinstance(pending, dict) and pending.get("type") == "booking"):
        return False
    if "set_patient_name" not in tools_by_name:
        return False
    if not looks_like_patient_name(user_text):
        return False
    try:
        content = tools_by_name["set_patient_name"].invoke(
            {"name": user_text.strip()}
        )
    except Exception:
        logger.exception("backup set_patient_name failed")
        return False
    record_tool_result(tool_results, "set_patient_name", str(content))
    payload = _parse_tool_payload(str(content))
    return bool(payload.get("ok"))


def maybe_fetch_times_from_date_number(
    *,
    user_text: str,
    session: dict,
    tools_by_name: dict[str, Any],
    tool_results: list[dict[str, Any]],
) -> str | None:
    """If last offer was dates and user sends 1..n, fetch that date's times."""
    if isinstance(session.get("last_offered_slots"), dict) and (
        session["last_offered_slots"].get("times")
    ):
        return None
    offered = session.get("last_offered_dates")
    if not isinstance(offered, dict):
        return None
    items = offered.get("items") or []
    doctor_id = offered.get("doctor_id")
    if not items or not doctor_id:
        return None
    if "get_doctor_availability" not in tools_by_name:
        return None
    idx = _bare_choice_index(user_text)
    if idx is None or idx < 1 or idx > len(items):
        return None
    day = items[idx - 1].get("date")
    if not day:
        return None
    try:
        content = tools_by_name["get_doctor_availability"].invoke(
            {"doctor_id": int(doctor_id), "date": str(day)}
        )
    except Exception:
        logger.exception("backup get_doctor_availability failed")
        return None
    record_tool_result(tool_results, "get_doctor_availability", str(content))
    payload = _parse_tool_payload(str(content))
    if not payload.get("ok"):
        return None
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    times = data.get("times") or []
    roman = detect_reply_language(user_text) == "roman_urdu"
    label = items[idx - 1].get("date_label") or day
    lines = []
    if roman:
        lines.append(f"{label} ke available times:")
    else:
        lines.append(f"Available times for {label}:")
    for row in times:
        n = row.get("n")
        lab = row.get("label") or row.get("time")
        lines.append(f"{n}. {lab}")
    if roman:
        lines.append("Number bata dein.")
    else:
        lines.append("Reply with a number.")
    return "\n".join(lines)


def maybe_prepare_from_slot_number(
    *,
    user_text: str,
    session: dict,
    tools_by_name: dict[str, Any],
    tool_results: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """
    If the last availability offer was exact times and the user sends only 1..n,
    ensure prepare_booking runs (LLM may have skipped the tool).
    """
    if _prepare_ok_this_turn(tool_results):
        return None
    if "prepare_booking" not in tools_by_name:
        return None
    offered = session.get("last_offered_slots")
    if not isinstance(offered, dict):
        return None
    times = offered.get("times") or []
    if not times:
        return None
    idx = _bare_choice_index(user_text)
    if idx is None or idx < 1 or idx > len(times):
        return None
    doctor_id = offered.get("doctor_id")
    day = offered.get("date")
    if not doctor_id or not day:
        return None
    args = {
        "doctor_id": int(doctor_id),
        "token_date": str(day),
        "slot_time": str(times[idx - 1]),
    }
    try:
        content = tools_by_name["prepare_booking"].invoke(args)
    except Exception:
        logger.exception("backup prepare_booking failed")
        return None
    record_tool_result(tool_results, "prepare_booking", str(content))
    payload = _parse_tool_payload(str(content))
    if payload.get("ok") and isinstance(payload.get("data"), dict):
        return payload["data"].get("confirm_summary")
    return None


def apply_booking_honesty(
    *,
    reply: str,
    user_text: str,
    session: dict,
    tools_by_name: dict[str, Any],
    tool_results: list[dict[str, Any]],
) -> str:
    """
    Keep LLM tool-calling primary. Safety net only:
    1) Bare 1..n after a times list → prepare_booking if LLM skipped it.
    2) Pending booking + clear yes → confirm_booking if LLM skipped it.
    3) Reply claims success without confirm ok → replace with honest message.
    """
    roman = detect_reply_language(user_text) == "roman_urdu"

    times_reply = maybe_fetch_times_from_date_number(
        user_text=user_text,
        session=session,
        tools_by_name=tools_by_name,
        tool_results=tool_results,
    )
    if times_reply:
        return times_reply

    prepared_summary = maybe_prepare_from_slot_number(
        user_text=user_text,
        session=session,
        tools_by_name=tools_by_name,
        tool_results=tool_results,
    )
    if prepared_summary and isinstance(prepared_summary, dict):
        # Number-choice turn should show draft, not jump to fake confirm.
        return _format_prepared(prepared_summary, roman_urdu=roman)

    if maybe_set_patient_name(
        user_text=user_text,
        session=session,
        tools_by_name=tools_by_name,
        tool_results=tool_results,
    ):
        if roman:
            return (
                f"Naam save ho gaya: {session.get('patient_name')}. "
                "Confirm ke liye haan / yes likhein."
            )
        return (
            f"Name saved: {session.get('patient_name')}. "
            "Reply yes to confirm."
        )

    pending = session.get("pending")
    has_pending_booking = isinstance(pending, dict) and pending.get("type") == "booking"
    confirmed = confirm_success_data(tool_results)

    if (
        confirmed is None
        and has_pending_booking
        and is_affirmative(user_text)
        and "confirm_booking" in tools_by_name
    ):
        tool = tools_by_name["confirm_booking"]
        try:
            content = tool.invoke({})
        except Exception:
            logger.exception("backup confirm_booking failed")
            content = json.dumps(
                {
                    "ok": False,
                    "error": {"code": "internal_error", "message": "Tool failed"},
                }
            )
        record_tool_result(tool_results, "confirm_booking", str(content))
        payload = _parse_tool_payload(str(content))
        if payload.get("ok") and isinstance(payload.get("data"), dict):
            confirmed = payload["data"]
            return _format_confirmed(confirmed, roman_urdu=roman)
        err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        code = str(err.get("code") or "")
        # Pending may have been cleared on some errors; re-read.
        has_pending_booking = (
            isinstance(session.get("pending"), dict)
            and session["pending"].get("type") == "booking"
        )
        return _honest_not_confirmed(
            roman_urdu=roman,
            has_pending=has_pending_booking,
            error_code=code,
        )

    confirmed = confirmed or confirm_success_data(tool_results)
    if confirmed:
        # Prefer tool-backed copy so hallucinated tokens never ship after a real confirm.
        return _format_confirmed(confirmed, roman_urdu=roman)
    if claims_booking_success(reply):
        logger.info("booking_honesty blocked unverified success claim")
        return _honest_not_confirmed(
            roman_urdu=roman,
            has_pending=has_pending_booking,
        )
    return reply
