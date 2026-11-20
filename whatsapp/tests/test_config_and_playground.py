"""Production config checks + playground gate smoke tests."""

from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from config.checks import check_production_secrets


class ProductionSecretChecksTests(SimpleTestCase):
    @override_settings(DEBUG=False, SECRET_KEY="unsafe-dev-secret", META_TOKEN_FERNET_KEY="")
    def test_errors_when_debug_false_and_secrets_weak(self):
        errors = check_production_secrets(None)
        ids = {e.id for e in errors}
        self.assertIn("config.E001", ids)
        self.assertIn("config.E002", ids)

    @override_settings(
        DEBUG=False,
        SECRET_KEY="a-strong-enough-secret-for-tests-012345",
        META_TOKEN_FERNET_KEY="x" * 44,
    )
    def test_no_config_errors_when_secrets_set(self):
        errors = check_production_secrets(None)
        self.assertEqual(errors, [])


class PlaygroundGateTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    @override_settings(DEBUG=False, ASSISTANT_PLAYGROUND_ENABLED=True)
    def test_playground_disabled_when_not_debug(self):
        res = self.client.get("/api/assistant/chat/")
        # Gate returns 404 JsonResponse before method routing; chat is POST-only
        # so GET may be 405 if gate passed — assert gate blocks with 404.
        res = self.client.post(
            "/api/assistant/chat/",
            {"clinic_id": 1, "phone": "03001234567", "message": "hi"},
            format="json",
        )
        self.assertEqual(res.status_code, 404)
