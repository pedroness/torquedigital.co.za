import datetime
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import AdminChange, Agent, AgentCompany, Company, ProjectApplication, Rollout


class EnquiryRolloutTests(TestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost", enforce_csrf_checks=True)
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.viewer = User.objects.create_user("viewer", password="torque-test-pass-123")
        self.enquiry = ProjectApplication.objects.create(
            name="Thandi Nkosi",
            email="thandi@acme.example",
            company="Acme Plumbing",
            company_size=ProjectApplication.SIZE_11_50,
            number_of_employees=23,
            company_turnover="R5m–R10m",
            type_of_work="Residential plumbing",
            modules=["ai_team", "connectors"],
            what_to_automate="Quotes and invoicing",
        )

    def post_roll_out(self, enquiry=None, follow=False):
        enquiry = enquiry or self.enquiry
        self.client.login(username="boss", password="torque-test-pass-123")
        page = self.client.get(reverse("enquiries"))
        token = page.context["csrf_token"]
        return self.client.post(
            reverse("enquiries_roll_out", args=[enquiry.pk]),
            {"csrfmiddlewaretoken": str(token)},
            follow=follow,
        )

    def test_tab_visible_to_admin_and_lists_fields(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.get(reverse("enquiries"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn(reverse("enquiries"), html)
        for text in ("Thandi Nkosi", "thandi@acme.example", "Acme Plumbing", "11–50", "23",
                     "R5m–R10m", "Residential plumbing", "AI team setup", "Quotes and invoicing"):
            self.assertIn(text, html)
        self.assertIn(">Roll out</button>", html)

    def test_tab_hidden_from_and_blocked_for_non_admin(self):
        self.client.login(username="viewer", password="torque-test-pass-123")
        self.assertEqual(self.client.get(reverse("enquiries")).status_code, 403)
        self.assertNotIn(reverse("enquiries"), self.client.get(reverse("rollouts")).content.decode())
        response = self.client.post(reverse("enquiries_roll_out", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Rollout.objects.count(), 0)

    def test_anonymous_redirected_and_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("enquiries")).status_code, 302)
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.get(reverse("enquiries_roll_out", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 405)

    def test_post_without_csrf_token_is_rejected(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.post(reverse("enquiries_roll_out", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(Rollout.objects.count(), 0)

    def test_button_creates_rollout_and_company(self):
        response = self.post_roll_out()
        rollout = Rollout.objects.get()
        self.assertRedirects(response, reverse("rollouts_detail", args=[rollout.pk]))
        self.assertEqual(rollout.name, "Acme Plumbing")
        self.assertEqual(rollout.date, timezone.localdate())
        company = Company.objects.get()
        self.assertEqual(company.brand_name, "Acme Plumbing")
        self.assertEqual(company.legal_name, "Acme Plumbing")
        change = AdminChange.objects.latest("pk")
        self.assertEqual([c["model"] for c in change.changes], ["company", "client", "rollout"])

    def test_rollout_date_is_today_in_johannesburg(self):
        late_utc = datetime.datetime(2026, 12, 3, 22, 30, tzinfo=datetime.timezone.utc)
        with mock.patch("django.utils.timezone.now", return_value=late_utc):
            self.post_roll_out()
        self.assertEqual(Rollout.objects.get().date, datetime.date(2026, 12, 4))

    def test_missing_fields_are_stored_on_company(self):
        self.post_roll_out()
        company = Company.objects.get()
        self.assertEqual(company.contact_name, "Thandi Nkosi")
        self.assertEqual(company.contact_email, "thandi@acme.example")
        self.assertEqual(company.company_size, "11-50")
        self.assertEqual(company.number_of_employees, 23)
        self.assertEqual(company.company_turnover, "R5m–R10m")
        self.assertEqual(company.type_of_work, "Residential plumbing")
        self.assertEqual(company.modules, ["ai_team", "connectors"])
        self.assertEqual(company.what_to_automate, "Quotes and invoicing")
        self.assertEqual(company.settings, {})

    def test_home_company_set_on_rollout(self):
        self.post_roll_out()
        rollout = Rollout.objects.get()
        self.assertEqual(rollout.home_company, Company.objects.get())
        self.assertEqual(rollout.agents.count(), 0)
        self.assertFalse(Agent.objects.exists())
        self.assertFalse(AgentCompany.objects.exists())

    def test_second_click_does_not_duplicate(self):
        self.post_roll_out()
        response = self.post_roll_out(follow=True)
        self.assertEqual(Rollout.objects.count(), 1)
        self.assertEqual(Company.objects.count(), 1)
        self.assertContains(response, "already been rolled out")
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.rollout, Rollout.objects.get())
        self.assertEqual(AdminChange.objects.count(), 1)

    def test_rolled_out_enquiry_shows_status_and_link_instead_of_button(self):
        self.post_roll_out()
        html = self.client.get(reverse("enquiries")).content.decode()
        rollout = Rollout.objects.get()
        self.assertIn("Rolled out", html)
        self.assertIn(reverse("rollouts_detail", args=[rollout.pk]), html)
        self.assertNotIn(">Roll out</button>", html)

    def test_existing_company_is_reused_and_only_empty_fields_filled(self):
        existing = Company.objects.create(
            brand_name="acme plumbing", legal_name="Acme Plumbing (Pty) Ltd",
            contact_name="Existing Contact", settings={"domain": "acme.example"},
        )
        self.post_roll_out()
        self.assertEqual(Company.objects.count(), 1)
        existing.refresh_from_db()
        self.assertEqual(existing.brand_name, "acme plumbing")
        self.assertEqual(existing.legal_name, "Acme Plumbing (Pty) Ltd")
        self.assertEqual(existing.contact_name, "Existing Contact")
        self.assertEqual(existing.contact_email, "thandi@acme.example")
        self.assertEqual(existing.settings, {"domain": "acme.example"})
        self.assertEqual(Rollout.objects.get().home_company, existing)

    def test_two_enquiries_from_one_company_make_two_rollouts_one_company(self):
        other = ProjectApplication.objects.create(
            name="Sipho", email="sipho@acme.example", company="Acme Plumbing",
            company_size="1-10", what_to_automate="Rostering",
        )
        self.post_roll_out()
        self.post_roll_out(other)
        self.assertEqual(Rollout.objects.count(), 2)
        self.assertEqual(Company.objects.count(), 1)

    def test_rollout_shows_home_company(self):
        self.post_roll_out()
        rollout = Rollout.objects.get()
        html = self.client.get(reverse("rollouts_detail", args=[rollout.pk])).content.decode()
        self.assertIn("Home company", html)
        self.assertIn("Acme Plumbing", html)
        self.assertIn("Thandi Nkosi", html)

    def test_company_form_edits_new_fields(self):
        self.post_roll_out()
        company = Company.objects.get()
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.get(reverse("companies_detail", args=[company.pk]))
        for name in ("contact_name", "contact_email", "company_size", "number_of_employees",
                     "company_turnover", "type_of_work", "modules", "what_to_automate"):
            self.assertContains(response, f'name="{name}"')
