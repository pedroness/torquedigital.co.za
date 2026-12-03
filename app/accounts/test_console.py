import datetime

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import reverse

from .bible import load_template, record_admin_change, start_workflow_run
from .models import (
    AdminChange,
    Agent,
    AgentCompany,
    AgentServiceAccess,
    AgentWorkflow,
    Company,
    OperatingBibleVersion,
    Rollout,
    RolloutHistory,
    Service,
    Workflow,
    WorkflowAction,
    WorkflowRun,
)

TEMPLATE_SECTIONS = [
    "operating_bible", "onboarding_bootstrap", "company_profile", "companies", "identity",
    "character_sheet", "disposition", "job_description", "skills_and_development",
    "responsibilities_and_assignments", "team", "services_allowed_to_admin", "global_rules",
    "processes_and_habits", "post_setup_tasks",
]


class ConsoleTestCase(TestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.viewer = User.objects.create_user("viewer", password="torque-test-pass-123")
        self.rollout = Rollout.objects.create(name="Wave One", date=datetime.date(2026, 12, 1))
        self.company = Company.objects.create(
            legal_name="Torque Digital (Pty) Ltd", brand_name="Torque Digital",
            settings={"domain": "torquedigital.co.za", "work_types_handled": ["Web builds"]},
        )
        self.other_company = Company.objects.create(legal_name="ULM Holdings", brand_name="Urban Legend Makers")
        self.workflow = Workflow.objects.create(name="Invoicing", description="Raise and post invoices")
        self.action = WorkflowAction.objects.create(
            workflow=self.workflow, position=1, name="Select billing company",
            instruction="Pick the company to invoice under.", judgment={"rule": "Always ask the owner."},
        )

    def create_agent_via_site(self, name, workflows=(), companies=(), home=None):
        data = {
            "rollout": str(self.rollout.pk),
            "name": name,
            "title": "Operations Agent",
            "role": "Operations",
            "job_specification": f"{name} keeps invoicing and admin moving.",
            "webhook_url": "https://agents.example.test/hook",
            "webhook_secret_ref": f"vault://agents/{name.lower()}/webhook",
            "companies": [str(c.pk) for c in companies],
            "workflows": [str(w.pk) for w in workflows],
        }
        if home is not None:
            data["home_company"] = str(home.pk)
        self.client.force_login(self.admin)
        response = self.client.post(reverse("agents_create"), data)
        agent = Agent.objects.get(name=name)
        self.assertRedirects(response, reverse("agents_detail", args=[agent.pk]), fetch_redirect_response=False)
        return agent


class ConsoleTabsTests(ConsoleTestCase):
    def test_tabs_list_real_records_without_placeholders(self):
        agent = self.create_agent_via_site("Maya Naidoo", [self.workflow], [self.company], self.company)
        self.client.force_login(self.viewer)
        for name, expected in (
            ("rollouts", ["Wave One"]),
            ("agents", ["Maya Naidoo", "Operations Agent", "v1", "Invoicing"]),
            ("companies", ["Torque Digital", "Torque Digital (Pty) Ltd", "Urban Legend Makers"]),
        ):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)
            for text in expected:
                self.assertContains(response, text, msg_prefix=name)
            for placeholder in ("Sample board", "placeholder", "Google account setup", "Invite Maya Naidoo"):
                self.assertNotContains(response, placeholder, msg_prefix=name)
        for url in (
            reverse("rollouts_detail", args=[self.rollout.pk]),
            reverse("agents_detail", args=[agent.pk]),
            reverse("agents_bible", args=[agent.pk, 1]),
            reverse("workflows_detail", args=[self.workflow.pk]),
            reverse("companies_detail", args=[self.company.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_viewer_does_not_see_admin_buttons(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("agents"))
        self.assertNotContains(response, "Add agent")
        response = self.client.get(reverse("companies_detail", args=[self.company.pk]))
        self.assertNotContains(response, "Edit company")

    def test_rollouts_tab_shows_history(self):
        RolloutHistory.objects.create(
            rollout=self.rollout, status="failed",
            logs=[{"message": "Started onboarding"}], errors=[{"message": "Mailbox not reachable"}],
        )
        self.client.force_login(self.viewer)
        list_page = self.client.get(reverse("rollouts"))
        self.assertContains(list_page, "failed")
        detail = self.client.get(reverse("rollouts_detail", args=[self.rollout.pk]))
        self.assertContains(detail, "Started onboarding")
        self.assertContains(detail, "Mailbox not reachable")


class ConsolePermissionTests(ConsoleTestCase):
    def test_admin_can_save_company(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("companies_create"),
            {"brand_name": "Acme", "legal_name": "Acme (Pty) Ltd", "settings": '{"domain": "acme.test"}'},
        )
        company = Company.objects.get(brand_name="Acme")
        self.assertRedirects(response, reverse("companies_detail", args=[company.pk]), fetch_redirect_response=False)
        self.assertEqual(company.settings, {"domain": "acme.test"})
        self.assertEqual(AdminChange.objects.filter(admin=self.admin, admin_username="boss").count(), 1)

    def test_non_admin_cannot_save(self):
        self.client.force_login(self.viewer)
        posts = [
            (reverse("rollouts_create"), {"name": "X", "date": "2026-12-03"}),
            (reverse("rollouts_detail", args=[self.rollout.pk]), {"name": "Renamed", "date": "2026-12-03"}),
            (reverse("agents_create"), {"name": "Nope"}),
            (reverse("companies_create"), {"brand_name": "Nope", "legal_name": "Nope", "settings": "{}"}),
            (reverse("companies_detail", args=[self.company.pk]), {"brand_name": "Hacked", "legal_name": "x", "settings": "{}"}),
            (reverse("workflows_create"), {"name": "Nope"}),
            (reverse("workflows_detail", args=[self.workflow.pk]), {"name": "Hacked"}),
            (reverse("workflow_action_edit", args=[self.workflow.pk, self.action.pk]),
             {"position": 1, "name": "x", "instruction": "", "judgment": "{}"}),
        ]
        for url, data in posts:
            response = self.client.post(url, data)
            self.assertEqual(response.status_code, 403, url)
        self.rollout.refresh_from_db()
        self.company.refresh_from_db()
        self.workflow.refresh_from_db()
        self.assertEqual(self.rollout.name, "Wave One")
        self.assertEqual(self.company.brand_name, "Torque Digital")
        self.assertEqual(self.workflow.name, "Invoicing")
        self.assertFalse(AdminChange.objects.exists())
        self.assertFalse(Agent.objects.exists())

    def test_anonymous_redirected(self):
        for name in ("rollouts", "agents", "companies"):
            response = Client(HTTP_HOST="localhost").get(reverse(name))
            self.assertEqual(response.status_code, 302)


class OperatingBibleTests(ConsoleTestCase):
    def test_creating_agent_creates_v1_from_template(self):
        agent = self.create_agent_via_site("Maya Naidoo", [self.workflow], [self.company], self.company)
        versions = list(agent.bible_versions.all())
        self.assertEqual(len(versions), 1)
        v1 = versions[0]
        self.assertEqual(v1.version, 1)
        self.assertIsNone(v1.previous_version)
        self.assertEqual(agent.current_operating_bible_version, v1)
        self.assertEqual(v1.admin_change.admin, self.admin)
        self.assertEqual(v1.admin_change.saved_by, "boss")
        doc = v1.document
        for section in TEMPLATE_SECTIONS:
            self.assertIn(section, doc)
        template = load_template()
        # Untouched sections are carried over verbatim from the template.
        for section in ("onboarding_bootstrap", "character_sheet", "global_rules", "post_setup_tasks"):
            self.assertEqual(doc[section], template[section])
        self.assertEqual(doc["identity"]["name"], "Maya Naidoo")
        self.assertEqual(doc["identity"]["title"], "Operations Agent")
        self.assertEqual(doc["identity"]["role"], "Operations")
        self.assertEqual(doc["operating_bible"]["agent"], "Maya Naidoo · Operations Agent")
        self.assertEqual(doc["operating_bible"]["version"], "v1")
        self.assertEqual(len(doc["operating_bible"]["change_log"]), 1)
        self.assertEqual(doc["job_description"]["primary_objective"], "Maya Naidoo keeps invoicing and admin moving.")
        self.assertEqual(doc["company_profile"]["home_company"], "Torque Digital")
        self.assertEqual(doc["rollout"]["name"], "Wave One")
        company = doc["companies"][0]
        self.assertEqual(company["company_legal_name"], "Torque Digital (Pty) Ltd")
        self.assertTrue(company["is_home_company"])
        self.assertEqual(company["domain"], "torquedigital.co.za")
        self.assertEqual(company["work_types_handled"], ["Web builds"])
        # Template keys the settings don't override are kept.
        self.assertIn("invoicing", company)
        self.assertIn("email", company)
        self.assertEqual(doc["workflows"][0]["actions"][0]["judgment"], {"rule": "Always ask the owner."})
        # Template services remain; webhook secret is only a reference.
        self.assertGreaterEqual(len(doc["services_allowed_to_admin"]), len(template["services_allowed_to_admin"]))
        self.assertEqual(doc["webhook"]["secret"], "Stored in vault")
        self.assertNotIn("vault://", str(doc["webhook"]))

    def test_action_judgment_change_versions_only_assigned_agents(self):
        assigned_a = self.create_agent_via_site("Maya Naidoo", [self.workflow], [self.company], self.company)
        assigned_b = self.create_agent_via_site("Sipho Dlamini", [self.workflow], [self.company, self.other_company], self.company)
        unassigned = self.create_agent_via_site("Lerato Mokoena", [], [self.other_company], self.other_company)
        rule = {
            "rule": "If exactly one assigned company matches the work type, select it automatically; "
                    "otherwise ask the owner to confirm the billing company.",
        }
        import json
        response = self.client.post(
            reverse("workflow_action_edit", args=[self.workflow.pk, self.action.pk]),
            {"position": 1, "name": "Select billing company",
             "instruction": "Pick the company to invoice under.", "judgment": json.dumps(rule)},
        )
        self.assertRedirects(response, reverse("workflows_detail", args=[self.workflow.pk]), fetch_redirect_response=False)
        self.action.refresh_from_db()
        self.assertEqual(self.action.judgment, rule)
        for agent in (assigned_a, assigned_b):
            agent.refresh_from_db()
            current = agent.current_operating_bible_version
            self.assertEqual(current.version, 2)
            self.assertEqual(current.previous_version.version, 1)
            self.assertEqual(current.document["workflows"][0]["actions"][0]["judgment"], rule)
            self.assertEqual(current.document["operating_bible"]["version"], "v2")
            self.assertEqual(len(current.document["operating_bible"]["change_log"]), 2)
        unassigned.refresh_from_db()
        self.assertEqual(unassigned.current_operating_bible_version.version, 1)
        self.assertEqual(unassigned.bible_versions.count(), 1)
        change = AdminChange.objects.order_by("-saved_at").first()
        self.assertEqual(change.bible_versions.count(), 2)
        self.assertEqual(change.changes[0]["model"], "workflow_action")
        self.assertIn("judgment", change.changes[0]["fields"])

    def test_company_settings_change_versions_assigned_agents(self):
        agent = self.create_agent_via_site("Maya Naidoo", [], [self.company], self.company)
        self.client.post(
            reverse("companies_detail", args=[self.company.pk]),
            {"brand_name": "Torque Digital", "legal_name": "Torque Digital (Pty) Ltd",
             "settings": '{"domain": "torque.example", "tagline": "In gear"}'},
        )
        agent.refresh_from_db()
        doc = agent.current_operating_bible_version.document
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        self.assertEqual(doc["companies"][0]["domain"], "torque.example")
        self.assertEqual(doc["companies"][0]["tagline"], "In gear")

    def test_service_access_goes_into_bible_without_secrets(self):
        agent = self.create_agent_via_site("Maya Naidoo", [], [self.company], self.company)
        response = self.client.post(
            reverse("agents_access_create", args=[agent.pk]),
            {"service_name": "YeboSmart Business", "company": str(self.company.pk),
             "operations": "read, create_invoice", "credential_ref": "vault://yebosmart/torque"},
        )
        self.assertEqual(response.status_code, 302)
        agent.refresh_from_db()
        doc = agent.current_operating_bible_version.document
        entry = [s for s in doc["services_allowed_to_admin"] if s.get("source") == "admin_console"][0]
        self.assertEqual(entry["allowed_operations"], ["read", "create_invoice"])
        self.assertEqual(entry["credentials"], "Stored in vault (ref: vault://yebosmart/torque)")
        self.assertEqual(entry["applies_to"], "Torque Digital")

    def test_service_access_company_must_be_assigned(self):
        agent = self.create_agent_via_site("Maya Naidoo", [], [self.company], self.company)
        service = Service.objects.create(name="Gmail")
        with self.assertRaises(Exception):
            AgentServiceAccess.objects.create(agent=agent, service=service, company=self.other_company)
        AgentServiceAccess.objects.create(agent=agent, service=service, company=None)

    def test_workflow_run_keeps_version_it_started_with(self):
        agent = self.create_agent_via_site("Maya Naidoo", [self.workflow], [self.company], self.company)
        history = RolloutHistory.objects.create(rollout=self.rollout)
        run = start_workflow_run(history, agent, self.workflow, company=self.company)
        v1 = agent.bible_versions.get(version=1)
        self.assertEqual(run.operating_bible_version, v1)
        record_admin_change(self.admin, [{"model": "agent", "action": "update", "label": "x"}], [agent])
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        run.refresh_from_db()
        self.assertEqual(run.operating_bible_version, v1)
        new_run = start_workflow_run(history, agent, self.workflow)
        self.assertEqual(new_run.operating_bible_version.version, 2)
        run.operating_bible_version = agent.current_operating_bible_version
        with self.assertRaises(Exception):
            run.save()
        run.refresh_from_db()
        self.assertEqual(run.operating_bible_version, v1)

    def test_same_agent_rules_for_versions(self):
        a = self.create_agent_via_site("Maya Naidoo")
        b = self.create_agent_via_site("Sipho Dlamini")
        b_v1 = b.bible_versions.get(version=1)
        a.current_operating_bible_version = b_v1
        with self.assertRaises(Exception):
            a.save()
        with self.assertRaises(Exception):
            OperatingBibleVersion.objects.create(agent=a, version=9, previous_version=b_v1, document={})
        history = RolloutHistory.objects.create(rollout=self.rollout)
        with self.assertRaises(Exception):
            WorkflowRun.objects.create(
                rollout_history=history, agent=a, workflow=self.workflow, operating_bible_version=b_v1
            )

    def test_one_home_company_per_agent(self):
        agent = self.create_agent_via_site("Maya Naidoo", [], [self.company, self.other_company], self.company)
        self.assertEqual(AgentCompany.objects.filter(agent=agent, is_home_company=True).count(), 1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AgentCompany.objects.filter(agent=agent, company=self.other_company).update(is_home_company=True)
        # Switching home through the site moves the flag.
        response = self.client.post(
            reverse("agents_edit", args=[agent.pk]),
            {
                "rollout": str(self.rollout.pk), "name": agent.name, "title": agent.title,
                "role": agent.role, "job_specification": agent.job_specification,
                "webhook_url": agent.webhook_url, "webhook_secret_ref": agent.webhook_secret_ref,
                "companies": [str(self.company.pk), str(self.other_company.pk)],
                "home_company": str(self.other_company.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        homes = AgentCompany.objects.filter(agent=agent, is_home_company=True)
        self.assertEqual([h.company for h in homes], [self.other_company])
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.document["company_profile"]["home_company"], "Urban Legend Makers")

    def test_home_company_must_be_ticked(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("agents_create"), {
            "rollout": str(self.rollout.pk), "name": "Maya", "title": "T", "role": "R",
            "companies": [str(self.company.pk)], "home_company": str(self.other_company.pk),
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tick the home company")
        self.assertFalse(Agent.objects.exists())

    def test_assigning_workflow_versions_agent(self):
        agent = self.create_agent_via_site("Maya Naidoo")
        self.assertEqual(agent.current_operating_bible_version.document["workflows"], [])
        self.client.post(reverse("agents_edit", args=[agent.pk]), {
            "rollout": str(self.rollout.pk), "name": agent.name, "title": agent.title,
            "role": agent.role, "job_specification": agent.job_specification,
            "webhook_url": agent.webhook_url, "webhook_secret_ref": agent.webhook_secret_ref,
            "workflows": [str(self.workflow.pk)],
        })
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        self.assertEqual(agent.current_operating_bible_version.document["workflows"][0]["name"], "Invoicing")
        self.assertTrue(AgentWorkflow.objects.filter(agent=agent, workflow=self.workflow).exists())

    def test_rollout_rename_versions_rollout_agents(self):
        agent = self.create_agent_via_site("Maya Naidoo")
        self.client.post(reverse("rollouts_detail", args=[self.rollout.pk]), {"name": "Wave Two", "date": "2026-12-05"})
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        self.assertEqual(agent.current_operating_bible_version.document["rollout"]["name"], "Wave Two")
