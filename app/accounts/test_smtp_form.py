import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import SmtpConfig
from .smtp_crypto import decrypt_password

TOKEN = "unit-test-token-not-a-secret"
PLAINTEXT = "unit-test-password"


class SmtpFormTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {
                "SMTP_CONFIG_WEBHOOK_TOKEN": TOKEN,
                "SMTP_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode(),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.url = reverse("smtp_config_form")
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="admin", email="admin@example.test", password="admin-pass"
        )
        self.admin_password = "admin-pass"
        self.client.force_login(self.admin)

    def data(self, **extra):
        data = {
            "host": "smtp.example.test",
            "port": "465",
            "username": "user@example.test",
            "password": PLAINTEXT,
            "use_ssl": "on",
            "from_email": "Torque Digital <user@example.test>",
            "notify_email": "notify@example.test",
            "timeout": "10",
        }
        data.update(extra)
        return {k: v for k, v in data.items() if v is not None}

    def assert_no_secrets(self, response):
        body = response.content.decode()
        self.assertNotIn(PLAINTEXT, body)
        self.assertNotIn(TOKEN, body)

    # page / access
    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_non_admin_gets_403(self):
        User = get_user_model()
        client_user = User.objects.create_user(username="client", password="client-pass")
        self.client.force_login(client_user)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_admin_get_has_no_admin_credential_fields(self):
        self.client.force_login(self.admin)
        SmtpConfig(host="saved.example.test", username="saved@example.test", port=465).save()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertNotIn("webhook_token", body)
        self.assertNotIn('id="id_admin_username"', body)
        self.assertNotIn('id="id_admin_password"', body)
        self.assertNotIn("Admin username", body)
        self.assertNotIn("Admin password", body)
        self.assertIn('type="password" id="id_password"', body)
        self.assertNotIn("saved.example.test", body)
        self.assertIn("smtp.torquedigital.co.za", body)
        self.assertIn("noindex", response["X-Robots-Tag"])
        self.assertIn("no-store", response["Cache-Control"])

    def test_defaults_prefilled_for_ssl_465(self):
        self.client.force_login(self.admin)
        body = self.client.get(self.url).content.decode()
        self.assertIn('name="use_ssl" checked', body)
        self.assertNotIn('name="use_tls" checked', body)
        self.assertIn('value="465"', body)
        self.assertIn("Torque Digital &lt;enquiries@torquedigital.co.za&gt;", body)

    def test_not_in_public_nav(self):
        self.assertNotIn("/config/smtp/", self.client.get("/").content.decode())

    def test_form_works_when_webhook_token_env_unset(self):
        self.client.force_login(self.admin)
        with patch.dict(os.environ, {"SMTP_CONFIG_WEBHOOK_TOKEN": ""}):
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<form")

    # access on save
    def test_anonymous_post_is_sent_to_login_and_nothing_saved(self):
        self.client.logout()
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
        self.assertEqual(SmtpConfig.objects.count(), 0)

    def test_non_admin_post_is_403_and_nothing_saved(self):
        User = get_user_model()
        client_user = User.objects.create_user(username="client", password="client-pass")
        self.client.force_login(client_user)
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    def test_signed_in_admin_saves(self):
        self.client.force_login(self.admin)
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Saved.")
        self.assertEqual(SmtpConfig.load().host, "smtp.example.test")

    def test_csrf_still_enforced(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        response = client.post(self.url, self.data())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    # saving
    def test_admin_saves_encrypted_and_not_echoed(self):
        response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Saved.")
        self.assert_no_secrets(response)
        config = SmtpConfig.load()
        self.assertEqual(config.host, "smtp.example.test")
        self.assertEqual(config.port, 465)
        self.assertTrue(config.use_ssl)
        self.assertFalse(config.use_tls)
        self.assertEqual(config.from_email, "Torque Digital <user@example.test>")
        self.assertEqual(config.updated_by_source, "web form")
        self.assertNotIn(PLAINTEXT, config.password_encrypted)
        self.assertEqual(decrypt_password(config.password_encrypted), PLAINTEXT)
        self.assertTrue(config.password_set)

    def test_blank_password_keeps_saved_password(self):
        self.client.post(self.url, self.data())
        self.client.post(self.url, self.data(password="", host="smtp2.example.test"))
        config = SmtpConfig.load()
        self.assertEqual(config.host, "smtp2.example.test")
        self.assertEqual(decrypt_password(config.password_encrypted), PLAINTEXT)

    def test_validation_error_not_saved_and_no_secrets_echoed(self):
        response = self.client.post(self.url, self.data(port="99999"))
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "port:", status_code=400)
        self.assertEqual(SmtpConfig.objects.count(), 0)
        self.assert_no_secrets(response)

    def test_ssl_and_tls_together_rejected(self):
        response = self.client.post(self.url, self.data(use_tls="on"))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    def test_missing_encryption_key_is_503_and_nothing_saved(self):
        with patch.dict(os.environ, {"SMTP_CONFIG_ENCRYPTION_KEY": ""}):
            response = self.client.post(self.url, self.data())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(SmtpConfig.objects.count(), 0)
        self.assert_no_secrets(response)

    def test_password_not_logged(self):
        with self.assertLogs("accounts", level="INFO") as logs:
            self.client.post(self.url, self.data())
        joined = "\n".join(logs.output)
        self.assertNotIn(PLAINTEXT, joined)
        self.assertNotIn(TOKEN, joined)

    # test connection flag
    def test_test_checkbox_ok(self):
        with patch("accounts.smtp_webhook.DbSmtpEmailBackend.open", return_value=True):
            response = self.client.post(self.url, self.data(test="on"))
        self.assertContains(response, "Connection test:")
        self.assertContains(response, "OK")

    def test_test_checkbox_failure_hides_password(self):
        with patch("accounts.smtp_webhook.DbSmtpEmailBackend.open", side_effect=OSError(f"boom {PLAINTEXT}")):
            response = self.client.post(self.url, self.data(test="on"))
        self.assertContains(response, "failed: OSError")
        self.assert_no_secrets(response)

    def test_no_test_without_checkbox(self):
        with patch("accounts.smtp_webhook.DbSmtpEmailBackend.open") as opened:
            response = self.client.post(self.url, self.data())
        opened.assert_not_called()
        self.assertNotContains(response, "Connection test:")
