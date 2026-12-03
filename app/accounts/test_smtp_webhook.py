import json
import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from .mail_backend import DbSmtpEmailBackend
from .models import ProjectApplication, SmtpConfig
from .smtp_crypto import decrypt_password

TOKEN = "unit-test-token-not-a-secret"
PLAINTEXT = "unit-test-password"


class SmtpWebhookTests(TestCase):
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
        self.url = reverse("smtp_config_webhook")

    def post(self, data, token=TOKEN, raw=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token is not None else {}
        body = raw if raw is not None else json.dumps(data)
        return self.client.post(self.url, body, content_type="application/json", **headers)

    def valid(self, **extra):
        data = {
            "host": "smtp.example.test",
            "port": 587,
            "username": "user@example.test",
            "password": PLAINTEXT,
            "use_tls": True,
            "use_ssl": False,
            "from_email": "Torque Digital <hello@example.test>",
            "notify_email": "notify@example.test",
        }
        data.update(extra)
        return data

    # auth
    def test_missing_token_is_401(self):
        self.assertEqual(self.post(self.valid(), token=None).status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    def test_wrong_token_is_401(self):
        self.assertEqual(self.post(self.valid(), token="wrong").status_code, 401)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    def test_unset_env_token_is_503_even_with_empty_bearer(self):
        with patch.dict(os.environ, {"SMTP_CONFIG_WEBHOOK_TOKEN": ""}):
            response = self.post(self.valid(), token="")
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"], "webhook disabled")
            self.assertEqual(self.post(self.valid()).status_code, 503)

    def test_other_methods_not_allowed(self):
        response = self.client.put(self.url, "{}", content_type="application/json",
                                   HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        self.assertEqual(response.status_code, 405)

    # storing
    def test_valid_post_stores_encrypted_password_and_hides_it(self):
        response = self.post(self.valid())
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["password_set"])
        self.assertEqual(data["host"], "smtp.example.test")
        self.assertNotIn("password", data)
        self.assertNotIn(PLAINTEXT, response.content.decode())
        row = SmtpConfig.objects.get(pk=1)
        self.assertNotEqual(row.password_encrypted, PLAINTEXT)
        self.assertNotIn(PLAINTEXT, row.password_encrypted)
        self.assertEqual(decrypt_password(row.password_encrypted), PLAINTEXT)
        self.assertEqual(row.updated_by_source, "webhook")

    def test_get_hides_password(self):
        self.post(self.valid())
        response = self.client.get(self.url, HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["password_set"])
        self.assertNotIn("password", data)
        self.assertNotIn(PLAINTEXT, response.content.decode())

    def test_get_before_configuring(self):
        data = self.client.get(self.url, HTTP_AUTHORIZATION=f"Bearer {TOKEN}").json()
        self.assertFalse(data["configured"])
        self.assertFalse(data["password_set"])

    def test_update_without_password_keeps_existing(self):
        self.post(self.valid())
        before = SmtpConfig.objects.get(pk=1).password_encrypted
        response = self.post({"port": 2525})
        self.assertEqual(response.status_code, 200)
        row = SmtpConfig.objects.get(pk=1)
        self.assertEqual(row.port, 2525)
        self.assertEqual(row.password_encrypted, before)
        self.assertTrue(response.json()["password_set"])
        self.assertEqual(SmtpConfig.objects.count(), 1)

    def test_ssl_true_switches_tls_off(self):
        response = self.post(self.valid(use_ssl=True, use_tls=None, port=465))
        self.assertEqual(response.status_code, 400)  # null is not a boolean
        data = self.valid(use_ssl=True, port=465)
        del data["use_tls"]
        response = self.post(data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.json()["use_tls"], response.json()["use_ssl"]), (False, True))

    def test_password_without_key_is_503(self):
        with patch.dict(os.environ, {"SMTP_CONFIG_ENCRYPTION_KEY": ""}):
            response = self.post(self.valid())
        self.assertEqual(response.status_code, 503)
        self.assertEqual(SmtpConfig.objects.count(), 0)

    # validation
    def test_validation_errors_are_400_and_do_not_echo_password(self):
        cases = [
            self.valid(host=""),
            self.valid(port=0),
            self.valid(port=70000),
            self.valid(port="abc"),
            self.valid(use_tls=True, use_ssl=True),
            self.valid(from_email="not-an-email"),
            self.valid(notify_email="nope"),
            self.valid(timeout=0),
        ]
        for case in cases:
            response = self.post(case)
            self.assertEqual(response.status_code, 400, case)
            self.assertFalse(response.json()["ok"])
            self.assertNotIn(PLAINTEXT, response.content.decode())
        self.assertEqual(self.post(None, raw="not json").status_code, 400)
        self.assertEqual(self.post([1, 2]).status_code, 400)
        self.assertEqual(self.post(self.valid(bogus=1)).status_code, 400)
        self.assertEqual(self.post({"port": 25}).status_code, 400)  # host still missing
        self.assertEqual(SmtpConfig.objects.count(), 0)

    # test connection
    def test_test_flag_reports_error_without_secrets(self):
        with patch("accounts.smtp_webhook.DbSmtpEmailBackend.open", side_effect=OSError(f"boom {PLAINTEXT}")):
            response = self.post(self.valid(test=True))
        self.assertEqual(response.status_code, 200)
        result = response.json()["smtp_test"]
        self.assertTrue(result.startswith("OSError"))
        self.assertNotIn(PLAINTEXT, result)

    def test_test_flag_ok(self):
        with patch("accounts.smtp_webhook.DbSmtpEmailBackend.open", return_value=True):
            response = self.post(self.valid(test=True))
        self.assertEqual(response.json()["smtp_test"], "ok")


class DbSmtpBackendTests(TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"SMTP_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode()})
        env.start()
        self.addCleanup(env.stop)

    def test_uses_db_config(self):
        from .smtp_crypto import encrypt_password

        SmtpConfig.objects.create(
            host="db.example.test", port=2525, username="dbuser",
            password_encrypted=encrypt_password(PLAINTEXT),
            use_tls=False, use_ssl=True, timeout=7,
        )
        backend = DbSmtpEmailBackend()
        self.assertEqual(
            (backend.host, backend.port, backend.username, backend.password,
             backend.use_tls, backend.use_ssl, backend.timeout),
            ("db.example.test", 2525, "dbuser", PLAINTEXT, False, True, 7),
        )

    def test_falls_back_to_settings_without_config(self):
        with self.settings(EMAIL_HOST="env.example.test", EMAIL_PORT=26,
                           EMAIL_HOST_USER="envuser", EMAIL_HOST_PASSWORD="envpass"):
            backend = DbSmtpEmailBackend()
        self.assertEqual((backend.host, backend.port, backend.username, backend.password),
                         ("env.example.test", 26, "envuser", "envpass"))

    def test_row_without_host_is_ignored(self):
        SmtpConfig.objects.create(host="", port=1)
        with self.settings(EMAIL_HOST="env.example.test"):
            self.assertEqual(DbSmtpEmailBackend().host, "env.example.test")

    def test_application_emails_use_db_from_and_notify(self):
        SmtpConfig.objects.create(
            host="db.example.test", from_email="Torque <from@example.test>",
            notify_email="notify@example.test",
        )
        from .emails import send_application_emails

        application = ProjectApplication.objects.create(
            name="Ann", email="ann@example.test", company="Acme",
            company_size="1-10", what_to_automate="things", modules=[],
        )
        with self.settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            send_application_emails(application)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].to, ["notify@example.test"])
        self.assertEqual(mail.outbox[0].from_email, "Torque <from@example.test>")
