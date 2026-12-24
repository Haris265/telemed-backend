"""Firebase Cloud Messaging push (best-effort; never raises to callers)."""

from __future__ import annotations

import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)

_INVALID_TOKEN_MARKERS = (
    "registration-token-not-registered",
    "invalid-registration-token",
    "invalid-argument",
    "unregistered",
)


def _get_messaging():
    """Lazily import firebase-admin and initialise the default app once."""
    try:
        import firebase_admin
        from firebase_admin import credentials, messaging
    except Exception:
        logger.warning("firebase-admin is not installed; FCM push disabled.")
        return None

    if firebase_admin._apps:
        return messaging

    path = (getattr(settings, "FIREBASE_CREDENTIALS_FILE", "") or "").strip()
    if not path or not os.path.exists(path):
        logger.warning(
            "FIREBASE_CREDENTIALS_FILE not found (%s); FCM push disabled.", path
        )
        return None
    try:
        firebase_admin.initialize_app(credentials.Certificate(path))
    except Exception:
        logger.exception("Firebase initialisation failed")
        return None
    return messaging


def _is_invalid_token_error(exc) -> bool:
    if exc is None:
        return False
    name = type(exc).__name__.lower()
    if "unregistered" in name or "invalid" in name or "notfound" in name:
        return True
    code = str(getattr(exc, "code", "") or "").lower()
    return any(marker in code for marker in _INVALID_TOKEN_MARKERS)


def send_push(tokens, title: str, body: str, data: dict | None = None) -> None:
    tokens = [token for token in (tokens or []) if token]
    if not tokens:
        return
    messaging = _get_messaging()
    if messaging is None:
        return

    payload_data = {
        str(key): str(value)
        for key, value in (data or {}).items()
        if value is not None
    }
    messages = [
        messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data=payload_data,
            token=token,
        )
        for token in tokens
    ]
    try:
        response = messaging.send_each(messages)
    except Exception:
        logger.exception("FCM send_each failed")
        return

    invalid_tokens: list[str] = []
    for token, result in zip(tokens, getattr(response, "responses", []) or []):
        if getattr(result, "success", False):
            continue
        exc = getattr(result, "exception", None)
        if _is_invalid_token_error(exc):
            invalid_tokens.append(token)
        else:
            logger.warning(
                "FCM send failed for token=...%s: %s", token[-8:], exc
            )
    if invalid_tokens:
        from .models import DeviceToken

        DeviceToken.objects.filter(token__in=invalid_tokens).update(is_active=False)


def push_to_user(user, title: str, body: str, data: dict | None = None) -> None:
    if user is None:
        return
    from .models import DeviceToken

    tokens = list(
        DeviceToken.objects.filter(user=user, is_active=True).values_list(
            "token", flat=True
        )
    )
    send_push(tokens, title, body, data=data)
