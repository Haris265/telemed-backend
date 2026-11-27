"""Dedicated Redis client for clinic portal bot sessions."""

from __future__ import annotations

import logging
from functools import lru_cache

import redis
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)


class ClinicBotRedisUnavailable(Exception):
    """Raised when clinic portal bot Redis cannot be reached."""


@lru_cache(maxsize=1)
def get_redis() -> redis.Redis:
    url = getattr(settings, "CLINIC_PORTAL_BOT_REDIS_URL", "") or ""
    if not url:
        raise ImproperlyConfigured("CLINIC_PORTAL_BOT_REDIS_URL is not configured")
    return redis.Redis.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=2.0,
        socket_timeout=2.0,
        health_check_interval=30,
    )


def reset_redis_client() -> None:
    get_redis.cache_clear()


def require_redis() -> redis.Redis:
    try:
        client = get_redis()
        if not client.ping():
            raise ClinicBotRedisUnavailable("Redis ping returned false")
        return client
    except ClinicBotRedisUnavailable:
        raise
    except Exception as exc:
        raise ClinicBotRedisUnavailable(str(exc)) from exc
