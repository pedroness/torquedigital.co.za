import json
import os
from unittest.mock import patch
from urllib.error import URLError

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .agent_webhook import fire_agent_webhook
from .models import AgentWebhook, ProjectApplication
from .smtp_crypto import decrypt_password, encrypt_password
from .tests import post_with_captcha


class AgentWebhookAdminTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {"SMTP_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode()},
        )
        env.start()
        self.addCleanup(env.stop)
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="webhook-admin",
            email="webhook-admin@example.test",
            password="admin-pass",
        )
        self.client.force_login(self.admin)
        self.list_url = reverse("admin:accounts_agentwebhook_changelist")
        self.add_url = reverse("admin:accounts_agentwebhook_add")

    def test_admin_can_save_agent_webhook(self):
        response = self.client.post(
            self.add_url,
            {
                "url": "https://agent.example.test/hooks/enquiries",
                "secret": "agent-secret",
                "enabled": "on",
                "_save": "Save",
            },
        )
        self.assertEqual(response.status_code, 302)
        row = AgentWebhook.load()
        self.assertEqual(row.url, "https://agent.example.test/hooks/enquiries")
        self.assertTrue(row.enabled)
        self.assertEqual(decrypt_password(row.secret_encrypted), "agent-secret")

    def test_add_is_hidden_once_a_webhook_exists(self):
        AgentWebhook.objects.create(url="https://agent.example.test/hooks/enquiries")
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.add_url)


class AgentWebhookFireTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {"SMTP_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode()},
        )
        env.start()
        self.addCleanup(env.stop)
        self.application = ProjectApplication.objects.create(
            name="Alex Buyer",
            email="alex@example.com",
            company="Buyer Co",
            company_size="11-50",
            what_to_automate="Inbox triage",
            modules=[],
        )

    def _config(self, **kwargs):
        defaults = {
            "url": "https://agent.example.test/hooks/enquiries",
            "enabled": True,
            "secret_encrypted": encrypt_password("agent-secret"),
        }
        defaults.update(kwargs)
        return AgentWebhook.objects.create(**defaults)

    def test_application_submit_posts_to_agent_webhook(self):
        self._config()
        captured = {}

        class FakeResponse:
            status = 204

            def getcode(self):
                return 204

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def fake_urlopen(request, timeout=None):
            captured["url"] = request.full_url
            captured["method"] = request.get_method()
            captured["headers"] = {k.lower(): v for k, v in request.header_items()}
            captured["body"] = json.loads(request.data.decode())
            captured["timeout"] = timeout
            return FakeResponse()

        payload = {
            "name": "Alex Buyer",
            "email": "alex@example.com",
            "company": "Buyer Co",
            "company_link": "buyer.example.com",
            "company_size": "11-50",
            "number_of_employees": "24",
            "company_turnover": "R8 million",
            "modules": ["ai_team"],
            "type_of_work": "Professional services",
            "what_to_automate": "Inbox triage and invoicing",
        }
        with patch("accounts.agent_webhook.urlopen", side_effect=fake_urlopen):
            response = post_with_captcha(self.client, reverse("home"), payload)
            self.assertEqual(response.status_code, 302)
        row = AgentWebhook.load()
        self.assertEqual(row.last_result, "HTTP 204")
        self.assertEqual(captured["url"], "https://agent.example.test/hooks/enquiries")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["headers"]["authorization"], "Bearer agent-secret")
        self.assertEqual(captured["body"]["event"], "enquiries.check")
        self.assertIn("Check the enquiries email", captured["body"]["message"])
        self.assertEqual(captured["body"]["company"], "Buyer Co")
        self.assertFalse(captured["body"]["test"])

    def test_disabled_webhook_is_not_called(self):
        self._config(enabled=False)
        with patch("accounts.agent_webhook.urlopen") as opened:
            thread = fire_agent_webhook(self.application)
        self.assertIsNone(thread)
        opened.assert_not_called()

    def test_webhook_failure_does_not_block_application(self):
        self._config()
        payload = {
            "name": "Alex Buyer",
            "email": "second@example.com",
            "company": "Buyer Co",
            "company_link": "buyer.example.com",
            "company_size": "1-10",
            "number_of_employees": "3",
            "company_turnover": "R1 million",
            "modules": ["connectors"],
            "type_of_work": "Retail",
            "what_to_automate": "Follow-ups",
        }
        with patch(
            "accounts.agent_webhook.urlopen",
            side_effect=URLError("down"),
        ):
            response = post_with_captcha(self.client, reverse("home"), payload)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(ProjectApplication.objects.filter(email="second@example.com").exists())
