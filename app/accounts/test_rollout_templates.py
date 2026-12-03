import datetime

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .agent_auth import issue_credential
from .models import (
    AdminChange,
    Agent,
    AgentApiCredential,
    AgentCompany,
    AgentServiceAccess,
    AgentType,
    AgentWorkflow,
    ClientCompany,
    Company,
    Rollout,
    RolloutHistory,
    RolloutTemplate,
    RolloutTemplateAgent,
    RolloutTemplateAgentCompany,
    RolloutTemplateAgentWorkflow,
    RolloutTemplateCompany,
    RolloutTemplateServiceAccess,
    Service,
    Workflow,
    WorkflowRun,
)


class RolloutTemplateTestCase(TestCase):
    def setUp(self):
        self.client = Client(HTTP_HOST="localhost")
        self.admin = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.viewer = User.objects.create_user("viewer", password="torque-test-pass-123")
        self.home = Company.objects.create(
            legal_name="Acme Plumbing (Pty) Ltd",
            brand_name="Acme Plumbing",
            settings={"tagline": "Acme Plumbing fixes leaks", "work_types_handled": ["Plumbing"]},
            contact_name="Jane Owner",
            contact_email="jane@acme.example",
            address="1 Main Road, Cape Town",
            google_maps_url="https://maps.app.goo.gl/acme",
            website="https://acme.example",
            registration_number="2020/123456/07",
        )
        self.partner = Company.objects.create(legal_name="Pipe Supplies CC", brand_name="Pipe Supplies")
        self.rollout = Rollout.objects.create(
            name="Acme Plumbing", date=datetime.date(2026, 11, 1), home_company=self.home
        )
        self.ops_type = AgentType.objects.create(name="Operations", description="Runs the office")
        self.sales_type = AgentType.objects.create(name="Sales", description="Sells")
        self.invoicing = Workflow.objects.create(name="Invoicing")
        self.quoting = Workflow.objects.create(name="Quoting")
        self.mail = Service.objects.create(name="Mail")
        self.crm = Service.objects.create(name="CRM")

        self.maya = Agent.objects.create(
            rollout=self.rollout,
            name="Maya Naidoo",
            title="Acme Plumbing Office Manager",
            role="Operations",
            job_specification="Maya Naidoo runs invoicing for Acme Plumbing (Pty) Ltd and Pipe Supplies.",
            implementation_plan="Set up Acme Plumbing mailboxes.",
            agent_type=self.ops_type,
            webhook_url="https://agents.example.test/maya",
            webhook_secret_ref="vault://agents/maya/webhook",
            picture="https://img.example/maya.png",
            phone_number="+27 21 000 0000",
        )
        AgentCompany.objects.create(agent=self.maya, company=self.partner)
        AgentCompany.objects.create(agent=self.maya, company=self.home, is_home_company=True)
        AgentWorkflow.objects.create(agent=self.maya, workflow=self.invoicing, can_alter=True)
        AgentWorkflow.objects.create(agent=self.maya, workflow=self.quoting)
        AgentServiceAccess.objects.create(
            agent=self.maya, service=self.mail, company=self.home,
            allowed_operations=["send", "read"], credential_ref="vault://acme/mail",
        )
        AgentServiceAccess.objects.create(
            agent=self.maya, service=self.crm, allowed_operations=["read"], credential_ref="vault://acme/crm",
        )
        self.sam = Agent.objects.create(
            rollout=self.rollout, name="Sam Dlamini", title="Sales Agent", role="Sales",
            agent_type=self.sales_type,
        )
        AgentCompany.objects.create(agent=self.sam, company=self.home, is_home_company=True)
        AgentWorkflow.objects.create(agent=self.sam, workflow=self.quoting)

        issue_credential(self.maya, "Bot key")
        profile = User.objects.create_user("jane@acme.example").client_profile
        ClientCompany.objects.create(client=profile, company=self.home, is_owner=True)
        RolloutHistory.objects.create(rollout=self.rollout, status="completed", logs=["ran"])

    def save_template(self, name="Plumber starter"):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("rollouts_save_template", args=[self.rollout.pk]), {"name": name, "description": ""}
        )
        template = RolloutTemplate.objects.get(name=name)
        self.assertRedirects(
            response, reverse("rollout_templates_detail", args=[template.pk]), fetch_redirect_response=False
        )
        return template

    def use_data(self, template, **overrides):
        data = {"rollout_name": "Bolt Electric", "date": "2026-12-03", "replace_labels": "on"}
        names = {"Acme Plumbing": ("Bolt Electric", "Bolt Electric (Pty) Ltd"), "Pipe Supplies": ("Wire World", "")}
        for slot in template.company_slots.all():
            brand, legal = names[slot.label]
            data[f"company_{slot.pk}_brand"] = brand
            data[f"company_{slot.pk}_legal"] = legal
        agent_names = {"Maya Naidoo": "Lerato Mokoena", "Sam Dlamini": "Thabo Nkosi"}
        for slot in template.agent_slots.all():
            data[f"agent_{slot.pk}_name"] = agent_names[slot.label]
        data.update(overrides)
        return data


class SaveTemplateTests(RolloutTemplateTestCase):
    def test_save_form_defaults_to_rollout_name(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("rollouts_save_template", args=[self.rollout.pk]))
        self.assertContains(response, 'value="Acme Plumbing"')
        detail = self.client.get(reverse("rollouts_detail", args=[self.rollout.pk]))
        self.assertContains(detail, "Save as template")

    def test_save_snapshots_agents_types_companies_workflows_and_links(self):
        template = self.save_template()
        self.assertEqual(template.source_rollout, self.rollout)
        self.assertEqual(template.rollout_label, "Acme Plumbing")

        slots = list(template.company_slots.all())
        self.assertEqual([s.label for s in slots], ["Acme Plumbing", "Pipe Supplies"])
        home_slot, partner_slot = slots
        self.assertTrue(home_slot.is_home)
        self.assertFalse(partner_slot.is_home)
        self.assertEqual(home_slot.legal_name_label, "Acme Plumbing (Pty) Ltd")
        self.assertEqual(home_slot.settings["work_types_handled"], ["Plumbing"])

        maya = template.agent_slots.get(label="Maya Naidoo")
        sam = template.agent_slots.get(label="Sam Dlamini")
        self.assertEqual(maya.agent_type, self.ops_type)
        self.assertEqual(sam.agent_type, self.sales_type)
        self.assertEqual(maya.title, "Acme Plumbing Office Manager")
        self.assertIn("runs invoicing", maya.job_specification)
        self.assertEqual(
            {(l.company_slot.label, l.is_home_company) for l in maya.company_links.all()},
            {("Acme Plumbing", True), ("Pipe Supplies", False)},
        )
        self.assertEqual(
            {(l.workflow, l.can_alter) for l in maya.workflow_links.all()},
            {(self.invoicing, True), (self.quoting, False)},
        )
        self.assertEqual([l.workflow for l in sam.workflow_links.all()], [self.quoting])
        grants = {(a.service.name, a.company_slot_id, tuple(a.allowed_operations)) for a in maya.service_access.all()}
        self.assertEqual(grants, {("Mail", home_slot.pk, ("send", "read")), ("CRM", None, ("read",))})
        # The shared catalog is referenced, not duplicated.
        self.assertEqual(AgentType.objects.count(), 2)
        self.assertEqual(Workflow.objects.count(), 2)
        self.assertEqual(Service.objects.count(), 2)

        page = self.client.get(reverse("rollout_templates_detail", args=[template.pk]))
        for text in ("Acme Plumbing", "Pipe Supplies", "Maya Naidoo", "Operations", "Invoicing", "Quoting", "can alter"):
            self.assertContains(page, text)
        self.assertContains(self.client.get(reverse("rollouts")), "Plumber starter")

    def test_save_leaves_out_credentials_history_and_client_details(self):
        before = (
            Rollout.objects.count(), Company.objects.count(), Agent.objects.count(),
            AgentApiCredential.objects.count(), RolloutHistory.objects.count(), ClientCompany.objects.count(),
        )
        template = self.save_template()
        dumped = repr(
            [
                list(m.objects.values())
                for m in (
                    RolloutTemplate, RolloutTemplateCompany, RolloutTemplateAgent,
                    RolloutTemplateAgentCompany, RolloutTemplateAgentWorkflow, RolloutTemplateServiceAccess,
                )
            ]
        )
        for secret_or_contact in (
            "vault://", "agents.example.test", "jane@acme.example", "Jane Owner", "1 Main Road",
            "maps.app.goo.gl", "2020/123456/07", "maya.png", "+27 21",
        ):
            self.assertNotIn(secret_or_contact, dumped)
        self.assertFalse(hasattr(RolloutTemplateServiceAccess, "credential_ref"))
        after = (
            Rollout.objects.count(), Company.objects.count(), Agent.objects.count(),
            AgentApiCredential.objects.count(), RolloutHistory.objects.count(), ClientCompany.objects.count(),
        )
        self.assertEqual(before, after)
        self.assertTrue(AdminChange.objects.filter(changes__0__model="rollout_template").exists())
        self.assertEqual(template.agent_slots.count(), 2)


class UseTemplateTests(RolloutTemplateTestCase):
    def test_use_form_prefills_labels_and_today(self):
        template = self.save_template()
        response = self.client.get(reverse("rollout_templates_use", args=[template.pk]))
        self.assertContains(response, 'value="Maya Naidoo"')
        self.assertContains(response, 'value="Acme Plumbing (Pty) Ltd"')
        self.assertContains(response, f'value="{timezone.localdate():%Y-%m-%d}"')

    def test_use_creates_new_rollout_companies_and_agents_with_new_names(self):
        template = self.save_template()
        source_agents = {a.pk: (a.name, a.title, a.job_specification, a.user_id) for a in self.rollout.agents.all()}
        source_links = set(AgentCompany.objects.values_list("agent_id", "company_id", "is_home_company"))
        users_before = User.objects.count()

        response = self.client.post(reverse("rollout_templates_use", args=[template.pk]), self.use_data(template))
        rollout = Rollout.objects.get(name="Bolt Electric")
        self.assertRedirects(response, reverse("rollouts_detail", args=[rollout.pk]), fetch_redirect_response=False)
        self.assertEqual(rollout.date, datetime.date(2026, 12, 3))

        bolt = rollout.home_company
        self.assertNotEqual(bolt.pk, self.home.pk)
        self.assertEqual((bolt.brand_name, bolt.legal_name), ("Bolt Electric", "Bolt Electric (Pty) Ltd"))
        self.assertEqual(bolt.settings["work_types_handled"], ["Plumbing"])
        self.assertEqual(bolt.settings["tagline"], "Bolt Electric fixes leaks")
        # No contact details or client links come across.
        self.assertEqual((bolt.contact_name, bolt.contact_email, bolt.address, bolt.google_maps_url), ("", "", "", ""))
        self.assertEqual((bolt.website, bolt.registration_number, bool(bolt.logo)), ("", "", False))
        self.assertFalse(bolt.client_links.exists())
        wire = Company.objects.get(brand_name="Wire World")
        self.assertEqual(wire.legal_name, "Wire World")

        lerato = rollout.agents.get(name="Lerato Mokoena")
        thabo = rollout.agents.get(name="Thabo Nkosi")
        self.assertEqual(lerato.agent_type, self.ops_type)
        self.assertEqual(thabo.agent_type, self.sales_type)
        self.assertEqual(lerato.title, "Bolt Electric Office Manager")
        self.assertEqual(
            lerato.job_specification, "Lerato Mokoena runs invoicing for Bolt Electric (Pty) Ltd and Wire World."
        )
        self.assertEqual(lerato.implementation_plan, "Set up Bolt Electric mailboxes.")
        self.assertEqual((lerato.webhook_url, lerato.webhook_secret_ref, lerato.picture), ("", "", ""))
        self.assertEqual(lerato.home_company, bolt)
        self.assertEqual(set(lerato.companies.all()), {bolt, wire})
        self.assertEqual(
            set(AgentWorkflow.objects.filter(agent=lerato).values_list("workflow_id", "can_alter")),
            {(self.invoicing.pk, True), (self.quoting.pk, False)},
        )
        self.assertEqual(list(thabo.workflows.all()), [self.quoting])
        grants = {(g.service_id, g.company_id, tuple(g.allowed_operations), g.credential_ref) for g in lerato.service_access.all()}
        self.assertEqual(grants, {(self.mail.pk, bolt.pk, ("send", "read"), None), (self.crm.pk, None, ("read",), None)})

        # Each agent has its own new user and a first Operating Bible; nothing else is copied.
        self.assertEqual(User.objects.count(), users_before + 2)
        self.assertNotEqual(lerato.user_id, self.maya.user_id)
        self.assertEqual(lerato.user.get_username(), "lerato.mokoena")
        self.assertIsNotNone(lerato.current_operating_bible_version)
        self.assertFalse(AgentApiCredential.objects.filter(agent__rollout=rollout).exists())
        self.assertFalse(RolloutHistory.objects.filter(rollout=rollout).exists())
        self.assertFalse(WorkflowRun.objects.filter(agent__rollout=rollout).exists())
        self.assertEqual(AgentType.objects.count(), 2)
        self.assertEqual(Workflow.objects.count(), 2)

        # Source rollout and template are unchanged.
        self.rollout.refresh_from_db()
        self.assertEqual((self.rollout.name, self.rollout.home_company_id), ("Acme Plumbing", self.home.pk))
        self.assertEqual(
            {a.pk: (a.name, a.title, a.job_specification, a.user_id) for a in self.rollout.agents.all()}, source_agents
        )
        self.assertTrue(source_links <= set(AgentCompany.objects.values_list("agent_id", "company_id", "is_home_company")))
        self.home.refresh_from_db()
        self.assertEqual((self.home.brand_name, self.home.contact_email), ("Acme Plumbing", "jane@acme.example"))
        self.assertEqual(template.agent_slots.get(label="Maya Naidoo").title, "Acme Plumbing Office Manager")
        self.assertEqual(template.company_slots.count(), 2)

    def test_use_without_relabelling_keeps_texts(self):
        template = self.save_template()
        data = self.use_data(template)
        data.pop("replace_labels")
        self.client.post(reverse("rollout_templates_use", args=[template.pk]), data)
        lerato = Agent.objects.get(name="Lerato Mokoena")
        self.assertEqual(lerato.title, "Acme Plumbing Office Manager")
        self.assertEqual(Company.objects.get(brand_name="Bolt Electric").settings["tagline"], "Acme Plumbing fixes leaks")

    def test_relabelling_matches_whole_words_only(self):
        from .rollout_templates import _relabeller

        relabel = _relabeller([("Acme", "Bolt"), ("Acme (Pty) Ltd", "Bolt Holdings")])
        self.assertEqual(relabel("Acme (Pty) Ltd and Acme, not Acmeville"), "Bolt Holdings and Bolt, not Acmeville")


class TemplatePermissionTests(RolloutTemplateTestCase):
    def test_non_admin_is_forbidden(self):
        template = self.save_template()
        self.client.force_login(self.viewer)
        save_url = reverse("rollouts_save_template", args=[self.rollout.pk])
        use_url = reverse("rollout_templates_use", args=[template.pk])
        delete_url = reverse("rollout_templates_delete", args=[template.pk])
        self.assertEqual(self.client.post(save_url, {"name": "Sneaky"}).status_code, 403)
        self.assertEqual(self.client.get(save_url).status_code, 403)
        self.assertEqual(self.client.post(use_url, self.use_data(template)).status_code, 403)
        self.assertEqual(self.client.get(use_url).status_code, 403)
        self.assertEqual(self.client.post(delete_url).status_code, 403)
        self.assertFalse(RolloutTemplate.objects.filter(name="Sneaky").exists())
        self.assertFalse(Rollout.objects.filter(name="Bolt Electric").exists())
        self.assertTrue(RolloutTemplate.objects.filter(pk=template.pk).exists())
        # Viewing is allowed, but without admin buttons.
        page = self.client.get(reverse("rollout_templates_detail", args=[template.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Use template")
        self.assertNotContains(self.client.get(reverse("rollouts_detail", args=[self.rollout.pk])), "Save as template")

    def test_admin_can_delete_template_without_touching_rollouts(self):
        template = self.save_template()
        self.client.post(reverse("rollout_templates_use", args=[template.pk]), self.use_data(template))
        response = self.client.post(reverse("rollout_templates_delete", args=[template.pk]))
        self.assertRedirects(response, reverse("rollouts"), fetch_redirect_response=False)
        self.assertFalse(RolloutTemplate.objects.exists())
        self.assertTrue(Rollout.objects.filter(name="Bolt Electric").exists())
        self.assertTrue(Rollout.objects.filter(pk=self.rollout.pk).exists())
