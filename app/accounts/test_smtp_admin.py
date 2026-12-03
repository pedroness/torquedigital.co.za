import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import SmtpConfig
from .smtp_crypto import decrypt_password


class SmtpAdminAddTests(TestCase):
    def setUp(self):
        env = patch.dict(
            os.environ,
            {"SMTP_CONFIG_ENCRYPTION_KEY": Fernet.generate_key().decode()},
        )
        env.start()
        self.addCleanup(env.stop)
        User = get_user_model()
        self.admin = User.objects.create_superuser(
            username="django-admin",
            email="django-admin@example.test",
            password="admin-pass",
        )
        self.client.force_login(self.admin)
        self.list_url = reverse("admin:accounts_smtpconfig_changelist")
        self.add_url = reverse("admin:accounts_smtpconfig_add")

    def payload(self, **extra):
        data = {
            "host": "smtp.example.test",
            "port": "465",
            "username": "user@example.test",
            "password": "unit-test-password",
            "use_ssl": "on",
            "from_email": "Torque Digital <enquiries@example.test>",
            "notify_email": "enquiries@example.test",
            "timeout": "10",
            "_save": "Save",
        }
        data.update(extra)
        return data

    def test_empty_list_offers_add(self):
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.add_url)

    def test_admin_can_add_smtp_configuration(self):
        response = self.client.post(self.add_url, self.payload())
        self.assertEqual(response.status_code, 302)
        config = SmtpConfig.load()
        self.assertIsNotNone(config)
        self.assertEqual(config.host, "smtp.example.test")
        self.assertEqual(config.port, 465)
        self.assertTrue(config.use_ssl)
        self.assertFalse(config.use_tls)
        self.assertEqual(config.updated_by_source, "django admin")
        self.assertEqual(decrypt_password(config.password_encrypted), "unit-test-password")

    def test_add_is_hidden_once_a_configuration_exists(self):
        SmtpConfig.objects.create(host="smtp.example.test")
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, self.add_url)
        response = self.client.get(self.add_url)
        self.assertEqual(response.status_code, 403)

    def test_admin_can_change_existing_configuration_without_clearing_password(self):
        config = SmtpConfig.objects.create(host="smtp.example.test", port=587)
        from .smtp_crypto import encrypt_password

        config.password_encrypted = encrypt_password("kept-password")
        config.save()
        change_url = reverse("admin:accounts_smtpconfig_change", args=[config.pk])
        response = self.client.post(
            change_url,
            self.payload(host="smtp.changed.test", password=""),
        )
        self.assertEqual(response.status_code, 302)
        config.refresh_from_db()
        self.assertEqual(config.host, "smtp.changed.test")
        self.assertEqual(decrypt_password(config.password_encrypted), "kept-password")
