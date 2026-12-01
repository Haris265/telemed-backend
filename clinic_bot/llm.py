"""LangChain chat model factory for the clinic portal bot."""

from __future__ import annotations

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI


def _cfg(name: str, fallback_name: str, default: str = "") -> str:
    value = getattr(settings, name, None)
    if value is not None and str(value).strip():
        return str(value).strip()
    fb = getattr(settings, fallback_name, None)
    if fb is not None and str(fb).strip():
        return str(fb).strip()
    return default


def get_portal_chat_model() -> BaseChatModel:
    provider = (
        _cfg("CLINIC_PORTAL_BOT_LLM_PROVIDER", "CHATBOT_LLM_PROVIDER", "openrouter")
        or "openrouter"
    )
    if provider not in ("openrouter", "openai", "openai_compatible"):
        raise ImproperlyConfigured(
            f"Unsupported CLINIC_PORTAL_BOT_LLM_PROVIDER={provider!r}"
        )

    model = _cfg(
        "CLINIC_PORTAL_BOT_LLM_MODEL",
        "CHATBOT_LLM_MODEL",
        "deepseek/deepseek-v4.1-flash",
    )
    api_key = _cfg("CLINIC_PORTAL_BOT_LLM_API_KEY", "CHATBOT_LLM_API_KEY", "")
    base_url = _cfg(
        "CLINIC_PORTAL_BOT_LLM_BASE_URL",
        "CHATBOT_LLM_BASE_URL",
        "https://openrouter.ai/api/v1",
    )
    temperature = float(
        getattr(
            settings,
            "CLINIC_PORTAL_BOT_LLM_TEMPERATURE",
            getattr(settings, "CHATBOT_LLM_TEMPERATURE", 0.3),
        )
    )
    timeout = float(
        getattr(
            settings,
            "CLINIC_PORTAL_BOT_LLM_TIMEOUT_SECONDS",
            getattr(settings, "CHATBOT_LLM_TIMEOUT_SECONDS", 30),
        )
    )
    max_retries = int(
        getattr(
            settings,
            "CLINIC_PORTAL_BOT_LLM_MAX_RETRIES",
            getattr(settings, "CHATBOT_LLM_MAX_RETRIES", 2),
        )
    )

    kwargs: dict = {
        "model": model,
        "api_key": api_key or "missing-key",
        "base_url": base_url,
        "temperature": temperature,
        "timeout": timeout,
        "max_retries": max_retries,
    }
    if provider == "openrouter":
        kwargs["default_headers"] = {
            "HTTP-Referer": "https://telemed.local",
            "X-Title": "Telemed Clinic Portal Bot",
        }
    return ChatOpenAI(**kwargs)
