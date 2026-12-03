from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from .permissions import ADMIN_GROUP_NAME, is_admin_user


class UsersAdminTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "boss", password="torque-test-pass-123", is_staff=True
        )
        self.client_user = User.objects.create_user(
            "client1", password="torque-test-pass-123"
        )

    def test_anonymous_is_redirected_from_users(self):
        response = self.client.get(reverse("users_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_non_admin_gets_403_on_users(self):
        self.client.force_login(self.client_user)
        for name in ("users_list", "users_create"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 403)
        response = self.client.get(reverse("users_edit", args=[self.admin.pk]))
        self.assertEqual(response.status_code, 403)

    def test_admin_sees_users_and_nav_link(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("users_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "boss")
        self.assertContains(response, "client1")
        self.assertContains(response, "Users</a>")

    def test_admin_can_create_administrator(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("users_create"),
            {
                "username": "smtp-helper",
                "email": "helper@example.test",
                "password1": "torque-test-pass-456",
                "password2": "torque-test-pass-456",
                "is_admin": "on",
                "is_active": "on",
            },
        )
        user = User.objects.get(username="smtp-helper")
        self.assertRedirects(response, reverse("users_edit", args=[user.pk]))
        self.assertTrue(is_admin_user(user))
        self.assertTrue(user.is_active)
        self.assertTrue(user.has_usable_password())

    def test_admin_can_set_password_and_remove_admin_role(self):
        target = User.objects.create_user("mail-admin", password="old-pass-12345")
        group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
        target.groups.add(group)
        target.is_staff = True
        target.save()
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("users_edit", args=[target.pk]),
            {
                "username": "mail-admin",
                "email": "",
                "is_active": "on",
                "new_password1": "torque-test-pass-789",
                "new_password2": "torque-test-pass-789",
            },
        )
        self.assertRedirects(response, reverse("users_edit", args=[target.pk]))
        target.refresh_from_db()
        self.assertTrue(target.check_password("torque-test-pass-789"))
        self.assertFalse(is_admin_user(target))

    def test_admin_cannot_remove_own_admin_role_or_deactivate_self(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("users_edit", args=[self.admin.pk]),
            {
                "username": "boss",
                "email": "",
                "new_password1": "",
                "new_password2": "",
            },
        )
        self.assertRedirects(response, reverse("users_edit", args=[self.admin.pk]))
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)
        self.assertTrue(is_admin_user(self.admin))

    def test_migration_creates_smtp_admin_as_administrator(self):
        user = User.objects.get(username="smtp-admin")
        self.assertTrue(user.is_active)
        self.assertTrue(is_admin_user(user))
        self.assertFalse(user.has_usable_password())
