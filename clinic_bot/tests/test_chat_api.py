"""Clinic portal bot chat API auth + mocked LLM path."""

from __future__ import annotations

from dataclasses import dataclass
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APIClient, APITestCase

from accounts.models import ClinicAdminProfile
from assistant.tests.factories import make_clinic, make_doctor
from billing.tests import unlock_clinic
from clinic_bot.engine import TurnResult
from clinic_bot.tests.helpers import fake_clinic_bot_redis

User = get_user_model()


def _make_clinic_admin(username: str, clinic) -> User:
    user = User.objects.create_user(
        username=username,
        email=f"{username}@example.com",
        password="pass12345",
        role=User.Role.CLINIC_ADMIN,
    )
    ClinicAdminProfile.objects.create(user=user, clinic=clinic)
    return user


class ClinicBotChatApiTests(APITestCase):
    def setUp(self):
        self.client = APIClient()
        self.clinic = make_clinic(name="Bot Clinic")
        unlock_clinic(self.clinic)
        self.admin = _make_clinic_admin("bot_admin", self.clinic)
        self.platform_admin = User.objects.create_user(
            username="platform_admin_bot",
            email="platform_bot@example.com",
            password="pass12345",
            role=User.Role.ADMIN,
        )
        make_doctor(
            username="doc_bot",
            first_name="Doc",
            last_name="Bot",
            clinic=self.clinic,
        )

    def test_unauthenticated_returns_401(self):
        res = self.client.post(
            "/api/clinic-bot/chat/", {"message": "hello"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_non_clinic_admin_returns_403(self):
        self.client.force_authenticate(user=self.platform_admin)
        res = self.client.post(
            "/api/clinic-bot/chat/", {"message": "hello"}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_empty_message_returns_400(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.post(
            "/api/clinic-bot/chat/", {"message": "  "}, format="json"
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("clinic_bot.views.run_clinic_admin_turn")
    def test_chat_happy_path(self, mock_turn):
        mock_turn.return_value = TurnResult(
            reply="Aapke clinic mein 1 doctor hai.",
            session_id="sess-1",
            outcome="ok",
            status=200,
            tool_calls_made=0,
        )
        self.client.force_authenticate(user=self.admin)
        res = self.client.post(
            "/api/clinic-bot/chat/",
            {"message": "doctors kitne hain?"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["reply"], "Aapke clinic mein 1 doctor hai.")
        self.assertEqual(res.data["session_id"], "sess-1")
        self.assertEqual(res.data["outcome"], "ok")
        mock_turn.assert_called_once()

    def test_reset_requires_session_id(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.post("/api/clinic-bot/reset/", {}, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reset_ok(self):
        self.client.force_authenticate(user=self.admin)
        with fake_clinic_bot_redis():
            res = self.client.post(
                "/api/clinic-bot/reset/",
                {"session_id": "abc-123"},
                format="json",
            )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["ok"])

    def test_reset_ok_without_redis(self):
        """Reset uses in-memory store when Redis is down."""
        from clinic_bot.redis_client import ClinicBotRedisUnavailable
        from clinic_bot.session_store import clear_memory_sessions

        clear_memory_sessions()
        self.client.force_authenticate(user=self.admin)
        with patch(
            "clinic_bot.session_store.require_redis",
            side_effect=ClinicBotRedisUnavailable("down"),
        ):
            with patch("clinic_bot.session_store._prefer_memory", return_value=False):
                res = self.client.post(
                    "/api/clinic-bot/reset/",
                    {"session_id": "mem-reset-1"},
                    format="json",
                )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["ok"])


class ClinicBotEngineToolLoopTests(APITestCase):
    def setUp(self):
        self.clinic = make_clinic(name="Engine Clinic")
        unlock_clinic(self.clinic)
        self.admin = _make_clinic_admin("engine_admin", self.clinic)
        make_doctor(
            username="engine_doc",
            first_name="Eng",
            last_name="Doc",
            clinic=self.clinic,
        )

    @patch("clinic_bot.engine.get_portal_chat_model")
    def test_engine_invokes_list_doctors_tool(self, mock_get_model):
        from clinic_bot.context import build_context
        from clinic_bot.engine import run_clinic_admin_turn

        @dataclass
        class FakeAI:
            content: str
            tool_calls: list

        tool_call_ai = FakeAI(
            content="",
            tool_calls=[
                {"name": "list_doctors", "args": {"limit": 10}, "id": "call_1"}
            ],
        )
        final_ai = FakeAI(content="Doctor: Eng Doc", tool_calls=[])

        bound = MagicMock()
        bound.invoke.side_effect = [tool_call_ai, final_ai]
        model = MagicMock()
        model.bind_tools.return_value = bound
        mock_get_model.return_value = model

        ctx = build_context(clinic=self.clinic, user=self.admin)
        with fake_clinic_bot_redis():
            result = run_clinic_admin_turn(
                ctx=ctx,
                message="list doctors",
                session_id="engine-sess",
            )
        self.assertEqual(result.status, 200)
        self.assertIn("Eng Doc", result.reply)
        self.assertGreaterEqual(result.tool_calls_made, 1)

    @patch("clinic_bot.engine.get_portal_chat_model")
    def test_engine_works_when_redis_unavailable(self, mock_get_model):
        """In-memory session fallback — no redis_down."""
        from clinic_bot.context import build_context
        from clinic_bot.engine import run_clinic_admin_turn
        from clinic_bot.redis_client import ClinicBotRedisUnavailable
        from clinic_bot.session_store import clear_memory_sessions

        clear_memory_sessions()

        @dataclass
        class FakeAI:
            content: str
            tool_calls: list

        ai = FakeAI(content="Sessions work without Redis.", tool_calls=[])
        bound = MagicMock()
        bound.invoke.return_value = ai
        model = MagicMock()
        model.bind_tools.return_value = bound
        mock_get_model.return_value = model

        ctx = build_context(clinic=self.clinic, user=self.admin)
        with patch(
            "clinic_bot.session_store.require_redis",
            side_effect=ClinicBotRedisUnavailable("connection refused"),
        ):
            with patch("clinic_bot.session_store._prefer_memory", return_value=False):
                result = run_clinic_admin_turn(
                    ctx=ctx,
                    message="hello",
                    session_id="mem-sess-1",
                )
        self.assertEqual(result.status, 200)
        self.assertEqual(result.outcome, "ok")
        self.assertNotEqual(result.outcome, "redis_down")
        self.assertIn("without Redis", result.reply)
        self.assertEqual(result.session_id, "mem-sess-1")
