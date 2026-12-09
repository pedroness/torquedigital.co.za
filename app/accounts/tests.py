from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .captcha import CAPTCHA_ERROR, SESSION_ANSWER_KEY, SESSION_QUESTION_KEY
from .forms import ProjectApplicationForm
from .models import ClientProfile, ProjectApplication
from .permissions import ADMIN_GROUP_NAME, is_admin_user, set_rollout, signed_in_home


def post_with_captcha(client, url, data, get_url=None):
    """GET the form so a captcha is issued, then POST using the session answer."""
    client.get(get_url or url)
    payload = dict(data)
    payload["captcha"] = client.session[SESSION_ANSWER_KEY]
    return client.post(url, payload)


class ClientProfileSignupTests(TestCase):
    def test_profile_is_created_automatically_on_signup(self):
        response = post_with_captcha(
            self.client,
            reverse("signup"),
            {
                "username": "newclient",
                "name": "New Client",
                "email": "newclient@example.com",
                "company": "Acme",
                "phone": "011 123 4567",
                "password1": "torque-test-pass-123",
                "password2": "torque-test-pass-123",
            },
        )
        self.assertRedirects(response, reverse("profile"))
        user = User.objects.get(username="newclient")
        self.assertEqual(user.email, "newclient@example.com")
        profile = ClientProfile.objects.get(user=user)
        self.assertEqual(profile.name, "New Client")
        self.assertEqual(profile.company, "Acme")
        self.assertEqual(profile.phone, "011 123 4567")

    def test_profile_is_created_for_createsuperuser_path(self):
        admin = User.objects.create_superuser("rootadmin", "root@example.com", "torque-test-pass-123")
        self.assertTrue(hasattr(admin, "client_profile"))
        self.assertEqual(admin.client_profile.name, "rootadmin")


class ProfilePermissionTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user("alice", password="torque-test-pass-123")
        self.bob = User.objects.create_user("bob", password="torque-test-pass-123")
        self.alice.client_profile.name = "Alice Adams"
        self.alice.client_profile.save()
        self.bob.client_profile.name = "Bob Brown"
        self.bob.client_profile.save()

    def test_anonymous_user_is_redirected_from_profile(self):
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_client_can_view_and_edit_own_profile(self):
        self.client.force_login(self.alice)
        response = self.client.get(reverse("profile"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice Adams")
        self.assertNotContains(response, "Bob Brown")

        response = self.client.post(
            reverse("profile"),
            {"name": "Alice A.", "company": "Alice Co", "phone": "021 000 1111"},
        )
        self.assertRedirects(response, reverse("profile"))
        self.alice.client_profile.refresh_from_db()
        self.assertEqual(self.alice.client_profile.name, "Alice A.")
        self.assertEqual(self.alice.client_profile.company, "Alice Co")

    def test_client_cannot_reach_another_profile_via_clients_url(self):
        self.client.force_login(self.alice)
        response = self.client.get(
            reverse("clients_detail", args=[self.bob.client_profile.pk])
        )
        self.assertEqual(response.status_code, 403)
        self.bob.client_profile.refresh_from_db()
        self.assertEqual(self.bob.client_profile.name, "Bob Brown")

    def test_there_is_no_profile_id_url_for_clients(self):
        # Own profile lives only at /profile/; a numeric profile URL is admin-only.
        self.client.force_login(self.alice)
        response = self.client.get(f"/profile/{self.bob.client_profile.pk}/")
        self.assertEqual(response.status_code, 404)


class AdminClientPermissionTests(TestCase):
    def setUp(self):
        self.client_user = User.objects.create_user("client1", password="torque-test-pass-123")
        self.client_user.client_profile.name = "Client One"
        self.client_user.client_profile.company = "One Ltd"
        self.client_user.client_profile.save()

        self.other = User.objects.create_user("client2", password="torque-test-pass-123")
        self.other.client_profile.name = "Client Two"
        self.other.client_profile.save()

        self.staff_admin = User.objects.create_user(
            "staffy", password="torque-test-pass-123", is_staff=True
        )
        group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
        self.group_admin = User.objects.create_user("groupy", password="torque-test-pass-123")
        self.group_admin.groups.add(group)

    def test_is_admin_user_recognises_staff_and_admin_group(self):
        self.assertFalse(is_admin_user(self.client_user))
        self.assertTrue(is_admin_user(self.staff_admin))
        self.assertTrue(is_admin_user(self.group_admin))

    def test_anonymous_is_redirected_from_clients(self):
        response = self.client.get(reverse("clients_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_non_admin_gets_403_on_clients_list_and_detail(self):
        self.client.force_login(self.client_user)
        list_response = self.client.get(reverse("clients_list"))
        detail_response = self.client.get(
            reverse("clients_detail", args=[self.other.client_profile.pk])
        )
        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)
        self.assertNotContains(list_response, "Client Two", status_code=403)

    def test_staff_admin_sees_only_rollout_clients(self):
        set_rollout(self.client_user, True)
        self.client.force_login(self.staff_admin)
        response = self.client.get(reverse("clients_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Client One")
        self.assertNotContains(response, "Client Two")
        self.assertContains(response, "Clients</a>")  # navbar link
        self.assertContains(response, "users with the rollout role are listed here")

        response = self.client.get(reverse("clients_list"), {"q": "One Ltd"})
        self.assertContains(response, "Client One")
        self.assertNotContains(response, "Client Two")

    def test_clients_detail_hides_users_without_rollout(self):
        self.client.force_login(self.staff_admin)
        url = reverse("clients_detail", args=[self.other.client_profile.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_group_admin_can_view_and_edit_rollout_profile(self):
        set_rollout(self.other, True)
        self.client.force_login(self.group_admin)
        url = reverse("clients_detail", args=[self.other.client_profile.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Client Two")

        response = self.client.post(
            url, {"name": "Client Two Edited", "company": "Two Inc", "phone": "000"}
        )
        self.assertRedirects(response, url)
        self.other.client_profile.refresh_from_db()
        self.assertEqual(self.other.client_profile.name, "Client Two Edited")
        self.assertEqual(self.other.client_profile.company, "Two Inc")

    def test_admin_login_lands_on_enquiries_first(self):
        response = post_with_captcha(
            self.client,
            reverse("login"),
            {"username": "staffy", "password": "torque-test-pass-123"},
        )
        self.assertRedirects(response, reverse("enquiries"))
        board = self.client.get(reverse("enquiries"))
        html = board.content.decode()
        self.assertLess(html.find(">Enquiries</a>"), html.find(">Rollouts</a>"))
        self.assertLess(html.find(">Rollouts</a>"), html.find(">Agents</a>"))
        self.assertLess(html.find(">Agents</a>"), html.find(">Companies</a>"))

        self.client.logout()
        kept = post_with_captcha(
            self.client,
            reverse("login"),
            {"username": "staffy", "password": "torque-test-pass-123", "next": reverse("rollouts")},
        )
        self.assertRedirects(kept, reverse("rollouts"))

    def test_admin_home_redirects_to_enquiries(self):
        self.client.force_login(self.staff_admin)
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, reverse("enquiries"))
        self.assertEqual(signed_in_home(self.client_user), "rollouts")

    def test_clients_nav_link_hidden_from_non_admin(self):
        self.client.force_login(self.client_user)
        response = self.client.get(reverse("rollouts"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'href="/clients/"')


class PublicSiteTests(TestCase):
    def test_logged_out_home_shows_navbar_and_key_headings(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "torque-digital-logo-nav-crop.png")
        self.assertContains(response, "Sign in")
        self.assertContains(response, "Apply for a quote")
        self.assertContains(response, "Put your business workflows in gear.")
        self.assertContains(response, "Priced by module, sized to your business")
        self.assertContains(response, "Submit application")
        self.assertNotContains(response, "per hour")
        self.assertNotContains(response, "R595")
        self.assertNotContains(response, "Google account setup")
        self.assertNotContains(response, "To do")
        self.assertNotContains(response, ">Rollouts</a>")
        self.assertNotContains(response, ">Agents</a>")
        self.assertNotContains(response, ">Companies</a>")
        self.assertNotContains(response, ">Clients</a>")

    def test_auth_pages_use_the_same_navbar(self):
        for name in ("login", "signup"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "torque-digital-logo-nav-crop.png")
            self.assertContains(response, "Sign in")
            self.assertContains(response, "Apply for a quote")
            self.assertContains(response, "Services")
            self.assertContains(response, "How it works")

    def test_app_sections_require_login(self):
        for name in ("rollouts", "agents", "companies", "profile", "clients_list"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 302, msg=name)
            self.assertIn(reverse("login"), response["Location"])

    def test_logged_in_home_redirects_to_rollouts(self):
        user = User.objects.create_user("maya", password="torque-test-pass-123")
        self.client.force_login(user)
        response = self.client.get(reverse("home"))
        self.assertRedirects(response, reverse("rollouts"))
        board = self.client.get(reverse("rollouts"))
        self.assertEqual(board.status_code, 200)
        self.assertNotContains(board, "Google account setup")
        self.assertNotContains(board, "Sample board")
        self.assertContains(board, "No rollouts yet.")
        self.assertContains(board, ">Rollouts</a>")
        self.assertContains(board, "Sign out")
        self.assertNotContains(board, ">Clients</a>")


class PasswordResetTests(TestCase):
    def setUp(self):
        self.username = "resetme"
        self.email = "resetme@example.com"
        self.old_password = "torque-old-pass-123"
        self.new_password = "torque-new-pass-456"
        self.user = User.objects.create_user(
            self.username, email=self.email, password=self.old_password
        )

    def test_login_page_has_forgot_password_link(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Forgot password?")
        self.assertContains(response, reverse("password_reset"))

    def test_reset_email_is_sent_and_confirm_link_sets_new_password(self):
        from django.core import mail
        import re

        response = post_with_captcha(
            self.client, reverse("password_reset"), {"email": self.email}
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(self.email, mail.outbox[0].to)
        body = mail.outbox[0].body
        match = re.search(r"/password-reset/[^\s]+/[^\s]+/", body)
        self.assertIsNotNone(match, msg=body)
        confirm_path = match.group(0).rstrip(".")
        response = self.client.get(confirm_path)
        self.assertEqual(response.status_code, 302)
        set_password_url = response["Location"]
        response = self.client.get(set_password_url)
        self.assertEqual(response.status_code, 200)
        response = self.client.post(
            set_password_url,
            {"new_password1": self.new_password, "new_password2": self.new_password},
        )
        self.assertRedirects(response, reverse("password_reset_complete"))

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))
        self.assertFalse(self.user.check_password(self.old_password))
        self.assertTrue(self.client.login(username=self.username, password=self.new_password))

    def test_logged_in_user_can_open_password_change(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("password_change"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Change password")


class MathCaptchaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            "captchauser",
            email="captcha@example.com",
            password="torque-test-pass-123",
        )

    def _assert_question_on_page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        question = self.client.session[SESSION_QUESTION_KEY]
        answer = self.client.session[SESSION_ANSWER_KEY]
        self.assertRegex(question, r"^What is [1-9] \+ [1-9]\?$")
        self.assertContains(response, question)
        self.assertNotContains(response, f'name="{SESSION_ANSWER_KEY}"')
        self.assertNotIn(b'type="hidden"', response.content.split(b'name="captcha"')[0][-200:] if b'name="captcha"' in response.content else b"")
        # The answer must live in the session, not as a hidden form field.
        hidden_answer = f'type="hidden" value="{answer}"'
        self.assertNotContains(response, hidden_answer)
        return response, question, answer

    def test_signup_login_and_reset_show_a_session_captcha(self):
        for name in ("signup", "login", "password_reset"):
            with self.subTest(name=name):
                self._assert_question_on_page(reverse(name))

    def test_wrong_answer_is_rejected_on_signup_login_and_reset(self):
        cases = [
            (
                "signup",
                {
                    "username": "someone",
                    "name": "Someone",
                    "email": "someone@example.com",
                    "password1": "torque-test-pass-123",
                    "password2": "torque-test-pass-123",
                },
            ),
            (
                "login",
                {"username": "captchauser", "password": "torque-test-pass-123"},
            ),
            (
                "password_reset",
                {"email": "captcha@example.com"},
            ),
        ]
        for name, data in cases:
            with self.subTest(name=name):
                url = reverse(name)
                _response, _question, answer = self._assert_question_on_page(url)
                wrong = "0" if answer != "0" else "99"
                response = self.client.post(url, {**data, "captcha": wrong})
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, CAPTCHA_ERROR)
                # A new question is issued after a failed attempt.
                self.assertIn(SESSION_ANSWER_KEY, self.client.session)
                self.assertIn(SESSION_QUESTION_KEY, self.client.session)
                self.assertRegex(
                    self.client.session[SESSION_QUESTION_KEY],
                    r"^What is [1-9] \+ [1-9]\?$",
                )
                self.assertContains(response, self.client.session[SESSION_QUESTION_KEY])

    def test_right_answer_passes_on_signup_login_and_reset(self):
        # Sign up
        response = post_with_captcha(
            self.client,
            reverse("signup"),
            {
                "username": "freshuser",
                "name": "Fresh User",
                "email": "fresh@example.com",
                "password1": "torque-test-pass-123",
                "password2": "torque-test-pass-123",
            },
        )
        self.assertRedirects(response, reverse("profile"))
        self.client.logout()

        # Sign in
        response = post_with_captcha(
            self.client,
            reverse("login"),
            {"username": "freshuser", "password": "torque-test-pass-123"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], reverse("rollouts"))
        self.client.logout()

        # Forgot password
        from django.core import mail

        response = post_with_captcha(
            self.client,
            reverse("password_reset"),
            {"email": "fresh@example.com"},
        )
        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)

class ProjectApplicationTests(TestCase):
    def _payload(self, **overrides):
        data = {
            "name": "Alex Buyer",
            "email": "alex@example.com",
            "company": "Buyer Co",
            "company_link": "buyer.example.com",
            "company_size": "11-50",
            "company_turnover": "5m-10m",
            "type_of_work": "Professional services for retail clients",
            "what_to_automate": "Inbox triage and invoicing",
        }
        data.update(overrides)
        return data

    def test_application_saves_with_correct_captcha(self):
        response = post_with_captcha(self.client, reverse("home"), self._payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/#apply")
        application = ProjectApplication.objects.get(email="alex@example.com")
        self.assertEqual(application.name, "Alex Buyer")
        self.assertEqual(application.company, "Buyer Co")
        self.assertEqual(application.company_size, "11-50")
        self.assertEqual(application.company_turnover, "5m-10m")
        self.assertEqual(application.type_of_work, "Professional services for retail clients")
        self.assertEqual(application.modules, [])
        self.assertEqual(application.what_to_automate, "Inbox triage and invoicing")
        follow = self.client.get(reverse("home"))
        self.assertContains(follow, "Thank you. We have received your application")

    def test_company_size_choices_display_new_labels_in_order(self):
        labels = [label for _value, label in ProjectApplication.COMPANY_SIZE_CHOICES]
        self.assertEqual(
            labels,
            [
                "Micro: 1–10 employees",
                "Small: 11–50 employees",
                "Medium: 51–250 employees",
                "Large: 251+ employees",
            ],
        )
        self.assertEqual(
            [value for value, _label in ProjectApplication.COMPANY_SIZE_CHOICES],
            ["1-10", "11-50", "51-200", "200+"],
        )
        form = ProjectApplicationForm()
        self.assertEqual(form.fields["company_size"].label, "Company size (number of employees)")
        form_labels = [label for value, label in form.fields["company_size"].choices if value]
        self.assertEqual(form_labels, labels)
        response = self.client.get(reverse("home"))
        html = response.content.decode()
        self.assertIn("Company size (number of employees)", html)
        positions = [html.index(label) for label in labels]
        self.assertEqual(positions, sorted(positions))

    def test_application_rejects_wrong_captcha(self):
        self.client.get(reverse("home"))
        payload = self._payload()
        payload["captcha"] = "999"
        response = self.client.post(reverse("home"), payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ProjectApplication.objects.count(), 0)
        self.assertContains(response, CAPTCHA_ERROR)

    @override_settings(APPLICATION_NOTIFY_EMAIL="hello@torquedigital.co.za")
    def test_application_sends_notification_and_confirmation_emails(self):
        response = post_with_captcha(self.client, reverse("home"), self._payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(len(mail.outbox), 2)

        notify = next(message for message in mail.outbox if "hello@torquedigital.co.za" in message.to)
        confirm = next(message for message in mail.outbox if "alex@example.com" in message.to)

        application = ProjectApplication.objects.get(email="alex@example.com")
        admin_url = (
            f"/admin/accounts/projectapplication/{application.pk}/change/"
        )

        self.assertEqual(notify.to, ["hello@torquedigital.co.za"])
        self.assertEqual(notify.subject, "New quote application: Buyer Co (Small: 11–50 employees)")
        self.assertEqual(notify.reply_to, ["alex@example.com"])
        self.assertIn("Alex Buyer", notify.body)
        self.assertIn("alex@example.com", notify.body)
        self.assertIn("Buyer Co", notify.body)
        self.assertIn("Company size (number of employees): Small: 11–50 employees", notify.body)
        self.assertIn("Company turnover: R5 million – R10 million", notify.body)
        self.assertIn("Professional services for retail clients", notify.body)
        self.assertNotIn("Modules of interest", notify.body)
        self.assertNotIn("AI team setup", notify.body)
        self.assertNotIn("Connectors & automations", notify.body)
        self.assertIn("Inbox triage and invoicing", notify.body)
        self.assertIn(admin_url, notify.body)
        self.assertTrue(notify.alternatives)
        html = notify.alternatives[0][0]
        self.assertEqual(notify.alternatives[0][1], "text/html")
        self.assertIn("Alex Buyer", html)
        self.assertIn("Company size (number of employees)", html)
        self.assertIn("Small: 11–50 employees", html)
        self.assertIn("Company turnover", html)
        self.assertIn("R5 million – R10 million", html)
        self.assertIn("Type of work", html)
        self.assertIn("Professional services for retail clients", html)
        self.assertNotIn("Modules of interest", html)
        self.assertIn(admin_url, html)

        self.assertEqual(confirm.to, ["alex@example.com"])
        self.assertIn("Thanks, we received your application", confirm.body)
        self.assertIn("tailored quote", confirm.body)
        self.assertTrue(confirm.alternatives)
        self.assertEqual(confirm.alternatives[0][1], "text/html")
        self.assertIn("Thanks, we received your application", confirm.alternatives[0][0])
        phases = [
            "Application",
            "Application Review",
            "15min Discovery Call",
            "Define Implementation Road Map",
            "Quote",
        ]
        for body in (confirm.body, confirm.alternatives[0][0]):
            positions = [body.index(phase) for phase in phases]
            self.assertEqual(positions, sorted(positions))
        self.assertIn("One of us will reach out to you shortly.", confirm.body)
        self.assertIn("Remote Video meet and greet", confirm.body)
        self.assertIn("Tailored Implementation Plan built around your workflows and scale", confirm.body)
        self.assertIn("&#10003;", confirm.alternatives[0][0])
        self.assertNotIn("Assessment", confirm.alternatives[0][0])

    def test_application_still_saves_when_email_send_fails(self):
        with patch(
            "accounts.emails.EmailMultiAlternatives.send",
            side_effect=OSError("smtp down"),
        ):
            response = post_with_captcha(self.client, reverse("home"), self._payload())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/#apply")
        self.assertEqual(ProjectApplication.objects.count(), 1)
        follow = self.client.get(reverse("home"))
        self.assertContains(follow, "Thank you. We have received your application")


class PublicLegalPageTests(TestCase):
    def test_privacy_terms_and_contact_are_public(self):
        for name in ("privacy", "terms", "contact"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, msg=name)
            self.assertContains(response, "/privacy/")
            self.assertContains(response, "/terms/")
            self.assertContains(response, "/contact/")

    def test_home_footer_contains_legal_contact_and_social_placeholders(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "/privacy/")
        self.assertContains(response, "/privacy/#popia")
        self.assertContains(response, "/terms/")
        self.assertContains(response, "/contact/")
        self.assertContains(response, "Johannesburg, South Africa")
        self.assertContains(response, "TODO: add real social URLs")

    def test_privacy_page_has_popia_section(self):
        response = self.client.get(reverse("privacy"))
        self.assertContains(response, 'id="popia"')
        self.assertContains(response, "Information Regulator")
        self.assertContains(response, "inforegulator.org.za")
        self.assertContains(response, "Last updated: 3 December 2026")
