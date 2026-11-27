"""Patch clinic_bot Redis with FakeRedis."""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

from assistant.tests.fake_redis import FakeRedis

from clinic_bot.redis_client import reset_redis_client


@contextmanager
def fake_clinic_bot_redis():
    client = FakeRedis()
    reset_redis_client()
    with patch("clinic_bot.redis_client.get_redis", return_value=client):
        with patch("clinic_bot.redis_client.require_redis", return_value=client):
            with patch("clinic_bot.session_store.require_redis", return_value=client):
                yield client
    reset_redis_client()
