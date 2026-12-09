import datetime
import re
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
        for text in ("Thandi Nkosi", "thandi@acme.example", "Acme Plumbing",
                     "Company size (number of employees)", "Small: 11–50 employees",
                     "R5m–R10m", "Residential plumbing", "Quotes and invoicing"):
            self.assertIn(text, html)
        self.assertNotIn("AI team setup", html)
        self.assertNotIn("<th>Modules</th>", html)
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
        html = self.client.get(reverse("enquiries") + "?status=rolled_out").content.decode()
        rollout = Rollout.objects.get()
        self.assertIn("Rolled out", html)
        self.assertIn(reverse("rollouts_detail", args=[rollout.pk]), html)
        self.assertNotIn(">Roll out</button>", html)
        self.assertIn(">Delete</button>", html)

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
        for name in ("contact_name", "contact_email", "company_size",
                     "company_turnover", "type_of_work", "what_to_automate"):
            self.assertContains(response, f'name="{name}"')
        self.assertContains(response, "Company size (number of employees)")
        self.assertNotContains(response, 'name="number_of_employees"')
        self.assertNotContains(response, 'name="modules"')
        from .console_forms import CompanyForm
        form = CompanyForm(
            {
                "brand_name": company.brand_name,
                "legal_name": company.legal_name,
                "contact_name": company.contact_name,
                "contact_email": company.contact_email,
                "company_size": company.company_size,
                "company_turnover": company.company_turnover,
                "type_of_work": company.type_of_work,
                "what_to_automate": company.what_to_automate,
                "settings": "{}",
            },
            instance=company,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        company.refresh_from_db()
        self.assertEqual(company.modules, ["ai_team", "connectors"])


    def _first_cell(self, html, enquiry=None):
        enquiry = enquiry or self.enquiry
        start = html.find(f'id="enquiry-{enquiry.pk}"')
        self.assertNotEqual(start, -1)
        row = html[start:html.find("</tr>", start)]
        cells = row.split("<td")
        return "<td" + cells[1]

    def _headers(self, html):
        section = html[html.find("<thead>"):html.find("</thead>")]
        return re.findall(r"<th>([^<]*)</th>", section)

    def test_list_is_a_table_with_one_row_per_enquiry(self):
        other = ProjectApplication.objects.create(
            name="Sipho", email="sipho@other.example", company="Other Co",
            company_size="1-10", what_to_automate="Rostering",
        )
        self.client.login(username="boss", password="torque-test-pass-123")
        html = self.client.get(reverse("enquiries")).content.decode()
        self.assertIn('<div class="table-wrap">', html)
        self.assertIn('<table class="list', html)
        self.assertIn(f'id="enquiry-{self.enquiry.pk}"', html)
        self.assertIn(f'id="enquiry-{other.pk}"', html)
        self.assertEqual(html.count("<tbody>"), 1)
        self.assertEqual(html.count('id="enquiry-'), 2)

    def test_roll_out_and_delete_are_in_the_first_column(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        html = self.client.get(reverse("enquiries")).content.decode()
        first = self._first_cell(html)
        self.assertIn(">Roll out</button>", first)
        self.assertIn(">Delete</button>", first)
        self.assertIn("Delete this enquiry?", first)
        self.assertIn(reverse("enquiries_delete", args=[self.enquiry.pk]), first)
        self.assertIn(reverse("enquiries_roll_out", args=[self.enquiry.pk]), first)
        self.assertNotIn("Look up again", first)
        self.assertIn('<td class="actions">', first)

    def test_filled_fields_lead_with_contact_first(self):
        ProjectApplication.objects.create(
            name="Sipho", email="sipho@other.example", company="Other Co",
            company_size="1-10", what_to_automate="Rostering",
            website="https://other.example",
        )
        self.client.login(username="boss", password="torque-test-pass-123")
        labels = self._headers(self.client.get(reverse("enquiries")).content.decode())
        self.assertEqual(
            labels,
            [
                "",
                "Company",
                "Contact name",
                "Email",
                "Received",
                "Website",
                "Company size (number of employees)",
                "Turnover",
                "Type of work",
                "What to automate",
                "Status",
                "Google share link",
                "Registration number",
                "Address",
                "Location",
                "Logo",
                "Lookup",
                "Rolled out",
            ],
        )

    def test_delete_removes_enquiry_and_leaves_rollout_and_company(self):
        self.post_roll_out()
        rollout = Rollout.objects.get()
        company = Company.objects.get()
        page = self.client.get(reverse("enquiries") + "?status=rolled_out")
        token = page.context["csrf_token"]
        response = self.client.post(
            reverse("enquiries_delete", args=[self.enquiry.pk]),
            {"csrfmiddlewaretoken": str(token)},
        )
        self.assertRedirects(response, reverse("enquiries") + "?status=rolled_out")
        self.assertFalse(ProjectApplication.objects.filter(pk=self.enquiry.pk).exists())
        self.assertEqual(Rollout.objects.get().pk, rollout.pk)
        self.assertEqual(Company.objects.get().pk, company.pk)
        deletes = [
            c for c in AdminChange.objects.all()
            if c.changes and c.changes[0].get("model") == "enquiry" and c.changes[0].get("action") == "delete"
        ]
        self.assertEqual(len(deletes), 1)

    def test_non_admin_cannot_delete(self):
        self.client.login(username="viewer", password="torque-test-pass-123")
        response = self.client.post(reverse("enquiries_delete", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(ProjectApplication.objects.filter(pk=self.enquiry.pk).exists())

    def test_get_on_delete_is_not_allowed(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.get(reverse("enquiries_delete", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 405)
        self.assertTrue(ProjectApplication.objects.filter(pk=self.enquiry.pk).exists())

    def test_new_enquiry_defaults_to_enquiry(self):
        self.assertEqual(self.enquiry.process_status, ProjectApplication.STATUS_ENQUIRY)
        self.client.login(username="boss", password="torque-test-pass-123")
        html = self.client.get(reverse("enquiries")).content.decode()
        for label in ("Enquiry", "Application Review", "15min Discovery Call", "Define Implementation Road Map", "Quote", "Rolled out"):
            self.assertIn(label, html)
        self.assertIn("Acme Plumbing", html)
        self.assertIn("?status=enquiry", html)

    def test_tabs_filter_by_process_status(self):
        other = ProjectApplication.objects.create(
            name="Sipho", email="sipho@other.example", company="Other Co",
            company_size="1-10", what_to_automate="Rostering",
            process_status=ProjectApplication.STATUS_ROADMAP,
        )
        self.client.login(username="boss", password="torque-test-pass-123")
        apply_html = self.client.get(reverse("enquiries")).content.decode()
        self.assertIn("Acme Plumbing", apply_html)
        self.assertNotIn("Other Co", apply_html)
        self.assertIn(">Enquiry <span class=\"count\">1</span>", apply_html)
        self.assertIn(">Application Review</a>", apply_html)
        self.assertNotIn(">Application Review <span class=\"count\">0</span>", apply_html)
        self.assertNotIn(">Quote <span class=\"count\">", apply_html)
        roadmap_html = self.client.get(reverse("enquiries") + "?status=implementation_roadmap").content.decode()
        self.assertIn("Other Co", roadmap_html)
        self.assertNotIn("Acme Plumbing", roadmap_html)
        self.assertIn(f'id="enquiry-{other.pk}"', roadmap_html)

    def test_dropdown_changes_process_status(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        page = self.client.get(reverse("enquiries"))
        token = page.context["csrf_token"]
        response = self.client.post(
            reverse("enquiries_status", args=[self.enquiry.pk]),
            {"csrfmiddlewaretoken": str(token), "process_status": "implementation_roadmap"},
        )
        self.assertRedirects(response, reverse("enquiries") + "?status=implementation_roadmap")
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.process_status, ProjectApplication.STATUS_ROADMAP)
        html = self.client.get(reverse("enquiries") + "?status=implementation_roadmap").content.decode()
        self.assertIn("Acme Plumbing", html)
        self.assertNotIn("Acme Plumbing", self.client.get(reverse("enquiries")).content.decode())
        change = AdminChange.objects.latest("pk")
        self.assertEqual(change.changes[0]["fields"]["process_status"]["to"], "implementation_roadmap")

    def test_roll_out_sets_process_status_to_rolled_out(self):
        self.post_roll_out()
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.process_status, ProjectApplication.STATUS_ROLLED_OUT)
        marker = f'id="enquiry-{self.enquiry.pk}"'
        apply_html = self.client.get(reverse("enquiries")).content.decode()
        self.assertNotIn(marker, apply_html)
        rolled_html = self.client.get(reverse("enquiries") + "?status=rolled_out").content.decode()
        self.assertIn(marker, rolled_html)
        self.assertIn("Acme Plumbing", rolled_html)
        self.assertIn(reverse("rollouts_detail", args=[Rollout.objects.get().pk]), rolled_html)

    def test_non_admin_cannot_change_status(self):
        self.client.login(username="viewer", password="torque-test-pass-123")
        response = self.client.post(
            reverse("enquiries_status", args=[self.enquiry.pk]),
            {"process_status": "implementation_roadmap"},
        )
        self.assertEqual(response.status_code, 403)
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.process_status, ProjectApplication.STATUS_ENQUIRY)

    def test_get_on_status_is_not_allowed(self):
        self.client.login(username="boss", password="torque-test-pass-123")
        response = self.client.get(reverse("enquiries_status", args=[self.enquiry.pk]))
        self.assertEqual(response.status_code, 405)
        self.enquiry.refresh_from_db()
        self.assertEqual(self.enquiry.process_status, ProjectApplication.STATUS_ENQUIRY)
