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


class RolloutRoleTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            "boss", password="torque-test-pass-123", is_staff=True
        )

    def test_admin_can_give_a_user_the_rollout_role(self):
        target = User.objects.create_user("rollout-client", password="torque-test-pass-123")
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("users_edit", args=[target.pk]),
            {
                "username": "rollout-client",
                "email": "",
                "is_active": "on",
                "is_rollout": "on",
            },
        )
        self.assertRedirects(response, reverse("users_edit", args=[target.pk]))
        from .permissions import is_rollout_user
        target.refresh_from_db()
        self.assertTrue(is_rollout_user(target))

        listing = self.client.get(reverse("users_list"))
        self.assertContains(listing, "Rollout")

    def test_migration_creates_rollout_group(self):
        group = Group.objects.filter(name="rollout")
        self.assertTrue(group.exists())

    def test_migration_assigns_rollout_to_admin_when_present(self):
        from django.apps import apps
        from importlib import import_module

        migration = import_module("accounts.migrations.0008_rollout_role")
        admin = User.objects.create_user("admin", password="torque-test-pass-123")
        migration.add_rollout_role(apps, None)
        from .permissions import is_rollout_user
        self.assertTrue(is_rollout_user(admin))
        self.assertTrue(hasattr(admin, "client_profile"))


class DjangoAdminRoleTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            "boss", password="torque-test-pass-123", email="boss@example.com"
        )
        self.target = User.objects.create_user(
            "client1", password="torque-test-pass-123"
        )

    def _change_payload(self, user, **extra):
        data = {
            "username": user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "date_joined_0": user.date_joined.strftime("%Y-%m-%d"),
            "date_joined_1": user.date_joined.strftime("%H:%M:%S"),
            "initial-date_joined_0": user.date_joined.strftime("%Y-%m-%d"),
            "initial-date_joined_1": user.date_joined.strftime("%H:%M:%S"),
            "_save": "Save",
        }
        if user.is_active:
            data["is_active"] = "on"
        data.update(extra)
        return data

    def test_django_admin_user_page_has_role_checkboxes(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("admin:auth_user_change", args=[self.target.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Roles")
        self.assertContains(response, 'name="is_administrator"')
        self.assertContains(response, 'name="is_rollout"')

    def test_django_admin_can_assign_and_remove_rollout(self):
        from .permissions import is_rollout_user

        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_change", args=[self.target.pk])
        response = self.client.post(url, self._change_payload(self.target, is_rollout="on"))
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(is_rollout_user(self.target))

        response = self.client.post(url, self._change_payload(self.target))
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertFalse(is_rollout_user(self.target))

    def test_django_admin_can_assign_administrator(self):
        from .permissions import is_admin_user

        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_change", args=[self.target.pk])
        response = self.client.post(
            url, self._change_payload(self.target, is_administrator="on")
        )
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(is_admin_user(self.target))
        self.assertTrue(self.target.is_staff)

    def test_django_admin_cannot_remove_own_administrator_role(self):
        from .permissions import is_admin_user

        self.client.force_login(self.admin)
        url = reverse("admin:auth_user_change", args=[self.admin.pk])
        page = self.client.get(url)
        self.assertContains(page, 'name="is_administrator" disabled')
        response = self.client.post(url, self._change_payload(self.admin))
        self.assertEqual(response.status_code, 302)
        self.admin.refresh_from_db()
        self.assertTrue(is_admin_user(self.admin))

    def test_django_admin_add_user_can_set_rollout(self):
        from .permissions import is_rollout_user

        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("admin:auth_user_add"),
            {
                "username": "new-rollout",
                "password1": "torque-test-pass-123",
                "password2": "torque-test-pass-123",
                "is_rollout": "on",
                "_save": "Save",
            },
        )
        self.assertEqual(response.status_code, 302)
        created = User.objects.get(username="new-rollout")
        self.assertTrue(is_rollout_user(created))
