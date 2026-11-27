"""In-memory session store when Redis is unavailable."""

from __future__ import annotations

from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from clinic_bot.redis_client import ClinicBotRedisUnavailable
from clinic_bot.session_store import (
    clear_memory_sessions,
    delete_session,
    load_session,
    save_session,
)


class MemorySessionFallbackTests(SimpleTestCase):
    def setUp(self):
        clear_memory_sessions()

    @override_settings(USE_REDIS="0")
    def test_use_redis_disabled_uses_memory(self):
        session = load_session(1, 2, "abc")
        session["messages"] = [{"r": "user", "c": "hi", "t": 1}]
        save_session(session)
        loaded = load_session(1, 2, "abc")
        self.assertEqual(len(loaded["messages"]), 1)
        self.assertEqual(loaded["messages"][0]["c"], "hi")
        delete_session(1, 2, "abc")
        again = load_session(1, 2, "abc")
        self.assertEqual(again["messages"], [])

    def test_redis_unavailable_falls_back_to_memory(self):
        with patch(
            "clinic_bot.session_store.require_redis",
            side_effect=ClinicBotRedisUnavailable("down"),
        ):
            with patch("clinic_bot.session_store._prefer_memory", return_value=False):
                session = load_session(9, 8, "sid-x")
                session["messages"] = [{"r": "assistant", "c": "ok", "t": 1}]
                save_session(session)
                loaded = load_session(9, 8, "sid-x")
        self.assertEqual(loaded["messages"][0]["c"], "ok")
