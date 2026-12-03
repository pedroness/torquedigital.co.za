"""Acceptance tests for the Agent Operating Bible and Workflow Execution Specification."""

import datetime
import json
import os
from unittest import mock

from django.contrib.auth.models import User
from django.db.models import ProtectedError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from . import connectors as connector_registry
from .agent_auth import issue_credential, revoke_credential
from .bible import record_admin_change
from .models import (
    ActionRun,
    Agent,
    AgentServiceAccess,
    AgentWorkflow,
    AgentType,
    Company,
    Connector,
    Rollout,
    RolloutHistory,
    Service,
    Workflow,
    WorkflowAction,
    WorkflowActionConnector,
    WorkflowRun,
)
from .permissions import AGENT_GROUP_NAME, is_agent_user
from .runner import finish_workflow_run, start_workflow_run

SECRET_VALUE = "ocr-super-secret-value-123"
CALLS = []


def fake_ocr(*, connector, credential, inputs, idempotency_key):
    CALLS.append({"credential_ok": credential == SECRET_VALUE, "inputs": inputs, "key": idempotency_key})
    return {"text": "INV-001", "pages": 1}


class SpecTestCase(TestCase):
    def setUp(self):
        CALLS.clear()
        connector_registry.register("OCR")(fake_ocr)
        self.addCleanup(connector_registry.unregister, "OCR")
        env = mock.patch.dict(os.environ, {"TD_TEST_OCR_KEY": SECRET_VALUE})
        env.start()
        self.addCleanup(env.stop)
        self.client = Client(HTTP_HOST="localhost")
        self.boss = User.objects.create_user("boss", password="torque-test-pass-123", is_staff=True)
        self.rollout = Rollout.objects.create(name="Wave One", date=datetime.date(2026, 12, 1))
        self.company = Company.objects.create(legal_name="Torque Digital (Pty) Ltd", brand_name="Torque Digital")
        self.ocr = Connector.objects.create(name="OCR", credential_ref="env://TD_TEST_OCR_KEY")
        self.workflow = Workflow.objects.create(name="Invoicing", description="Raise invoices")
        self.read = WorkflowAction.objects.create(
            workflow=self.workflow, position=1, name="Read supplier invoice", instruction="OCR the PDF.",
            judgment={"rule": "Ask if unreadable."}, connector_enabled=True,
            connector_input_mapping={"company_id": "billing_company.id", "invoice": "workflow.input.invoice"},
        )
        WorkflowActionConnector.objects.create(action=self.read, connector=self.ocr)
        self.confirm = WorkflowAction.objects.create(
            workflow=self.workflow, position=2, name="Confirm with owner", instruction="Ask the owner.",
        )
        self.inception = Workflow.objects.create(
            name="Operations onboarding", workflow_type=Workflow.TYPE_INCEPTION, description="First run"
        )
        WorkflowAction.objects.create(
            workflow=self.inception, position=1, name="Collect logins", instruction="Use vault forms."
        )
        self.agent_type = AgentType.objects.create(
            name="Operations type", description="Handles operations work"
        )
        self.agent_type.inception_workflows.add(self.inception)

    def add_agent(self, name, workflows=(), can_alter=(), agent_type="default", **extra):
        data = {
            "rollout": str(self.rollout.pk), "name": name, "title": "Operations Agent", "role": "Operations",
            "job_specification": "Keeps admin moving.", "picture": "https://cdn.example.test/maya.png",
            "birthday": "1994-03-21", "phone_number": "+27 82 555 0101", "voice": "Warm alto (en-ZA)",
            "webhook_url": "https://agents.example.test/hook", "webhook_secret_ref": "vault://agents/hook",
            "companies": [str(self.company.pk)], "home_company": str(self.company.pk),
            "workflows": [str(w.pk) for w in workflows], "can_alter_workflows": [str(w.pk) for w in can_alter],
        }
        if agent_type == "default":
            data["agent_type"] = str(self.agent_type.pk)
        elif agent_type:
            data["agent_type"] = str(agent_type.pk)
        data.update(extra)
        self.client.force_login(self.boss)
        response = self.client.post(reverse("agents_create"), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["form"].errors)
        self.client.logout()
        return Agent.objects.get(name=name)

    def bearer(self, agent):
        _, token = issue_credential(agent, "test")
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def post(self, url, auth, body=None, **extra):
        return self.client.post(url, data=json.dumps(body or {}), content_type="application/json", **auth, **extra)


class AgentUserTests(SpecTestCase):
    def test_adding_agent_creates_its_own_user_in_agent_role(self):
        agent = self.add_agent("Maya Naidoo")
        self.assertIsNotNone(agent.user)
        self.assertEqual(agent.user.username, "maya.naidoo")
        self.assertTrue(agent.user.groups.filter(name=AGENT_GROUP_NAME).exists())
        self.assertTrue(is_agent_user(agent.user))
        self.assertFalse(agent.user.has_usable_password())
        self.assertFalse(agent.user.is_staff)
        self.assertEqual(agent.role, "Operations")  # job role stays separate from the Django role

    def test_usernames_unique_and_never_admin(self):
        a = self.add_agent("Admin")
        b = Agent.objects.create(rollout=self.rollout, name="Admin", title="T", role="R")
        c = Agent.objects.create(rollout=self.rollout, name="Maya Naidoo", title="T", role="R")
        d = Agent.objects.create(rollout=self.rollout, name="Maya Naidoo", title="T", role="R")
        self.assertEqual(a.user.username, "admin.agent")
        self.assertEqual(b.user.username, "admin.agent.2")
        self.assertNotEqual(c.user.username, d.user.username)
        self.assertFalse(User.objects.filter(username="admin").exists())

    def test_django_admin_add_creates_user_and_publishes_v1(self):
        self.client.force_login(User.objects.create_superuser("root", password="torque-test-pass-123"))
        prefix = {
            "company_links-TOTAL_FORMS": "0", "company_links-INITIAL_FORMS": "0",
            "workflow_links-TOTAL_FORMS": "1", "workflow_links-INITIAL_FORMS": "0",
            "workflow_links-0-workflow": str(self.inception.pk), "workflow_links-0-can_alter": "on",
            "service_access-TOTAL_FORMS": "0", "service_access-INITIAL_FORMS": "0",
            "api_credentials-TOTAL_FORMS": "0", "api_credentials-INITIAL_FORMS": "0",
        }
        response = self.client.post(reverse("admin:accounts_agent_add"), {
            "rollout": str(self.rollout.pk), "name": "Sipho Dlamini", "title": "Ops", "role": "Operations",
            "agent_type": str(self.agent_type.pk),
            **prefix,
        })
        self.assertEqual(response.status_code, 302)
        agent = Agent.objects.get(name="Sipho Dlamini")
        self.assertTrue(is_agent_user(agent.user))
        self.assertEqual(agent.current_operating_bible_version.version, 1)
        self.assertEqual(agent.role, "Operations")
        self.assertEqual(agent.agent_type, self.agent_type)
        self.assertIn("Collect logins", agent.implementation_plan)
        self.assertFalse(agent.workflow_runs.filter(trigger=WorkflowRun.TRIGGER_INCEPTION).exists())


class BibleContentTests(SpecTestCase):
    def test_profile_fields_and_implementation_plan_in_bible(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        doc = agent.current_operating_bible_version.document
        identity = doc["identity"]
        self.assertEqual(identity["picture"], "https://cdn.example.test/maya.png")
        self.assertEqual(identity["birthday"], "1994-03-21")
        self.assertEqual(identity["phone_number"], "+27 82 555 0101")
        self.assertEqual(identity["voice"], "Warm alto (en-ZA)")
        self.assertEqual(identity["role"], "Operations")
        plan = doc["implementation_plan"]
        self.assertEqual(plan["workflow_type"], "inception")
        self.assertEqual(plan["source_agent_type"], "Operations type")
        self.assertIn("Collect logins", plan["instructions"])  # sourced from the agent type's initial set
        self.assertEqual(plan["inception_workflows"], [str(self.inception.pk)])
        self.assertEqual(doc["agent_type"]["name"], "Operations type")
        self.assertEqual(doc["agent_type"]["description"], "Handles operations work")

    def test_individually_updated_plan_is_kept(self):
        agent = self.add_agent("Maya Naidoo", [self.inception], implementation_plan="Custom plan for Maya.")
        self.assertEqual(agent.implementation_plan, "Custom plan for Maya.")
        self.assertEqual(
            agent.current_operating_bible_version.document["implementation_plan"]["instructions"],
            "Custom plan for Maya.",
        )

    def test_action_exports_connectors_stored_in_vault(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow], can_alter=[self.workflow])
        doc = agent.current_operating_bible_version.document
        wf = next(w for w in doc["workflows"] if w["id"] == str(self.workflow.pk))
        self.assertTrue(wf["can_alter"])
        self.assertIn("incoming_webhook", wf["triggers"])
        read, confirm = wf["actions"]
        self.assertEqual(read["workflow_id"], str(self.workflow.pk))
        self.assertTrue(read["connector_enabled"])
        self.assertEqual(read["connectors"], [{"id": str(self.ocr.pk), "name": "OCR", "credentials": "Stored in vault"}])
        self.assertEqual(read["connector_input_mapping"]["invoice"], "workflow.input.invoice")
        self.assertFalse(confirm["connector_enabled"])
        self.assertEqual(confirm["connectors"], [])
        text = json.dumps(doc)
        self.assertNotIn(SECRET_VALUE, text)
        self.assertNotIn("env://TD_TEST_OCR_KEY", text)
        self.assertNotIn("vault://agents/hook", text)
        self.assertEqual(doc["webhook"]["secret"], "Stored in vault")

    def test_connector_edit_publishes_for_agents_using_it(self):
        user_a = self.add_agent("Maya Naidoo", [self.workflow])
        user_b = self.add_agent("Sipho Dlamini", [self.workflow])
        other = self.add_agent("Lerato Mokoena", [self.inception])
        self.client.force_login(self.boss)
        response = self.client.post(
            reverse("connectors_edit", args=[self.ocr.pk]), {"name": "OCR Pro", "credential_ref": "env://TD_TEST_OCR_KEY"}
        )
        self.assertEqual(response.status_code, 302)
        for agent, expected in ((user_a, 2), (user_b, 2), (other, 1)):
            agent.refresh_from_db()
            self.assertEqual(agent.current_operating_bible_version.version, expected, agent.name)
        doc = user_a.current_operating_bible_version.document
        self.assertEqual(doc["workflows"][0]["actions"][0]["connectors"][0]["name"], "OCR Pro")
        self.assertIn("company_profile", doc)  # other template sections preserved
        change = user_a.current_operating_bible_version.admin_change
        self.assertEqual(change.changes[0]["fields"]["name"], {"from": "OCR", "to": "OCR Pro"})

    def test_console_action_form_sets_connectors(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.client.force_login(self.boss)
        response = self.client.post(reverse("workflow_action_edit", args=[self.workflow.pk, self.confirm.pk]), {
            "position": "2", "name": "Confirm with owner", "instruction": "Ask.", "judgment": "{}",
            "connector_enabled": "on", "connectors": [str(self.ocr.pk)],
            "connector_input_mapping": '{"x": "workflow.input.x"}',
        })
        self.assertEqual(response.status_code, 302)
        self.confirm.refresh_from_db()
        self.assertTrue(self.confirm.connector_enabled)
        self.assertEqual(list(self.confirm.connectors.all()), [self.ocr])
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)

    def test_connector_enabled_requires_a_connector(self):
        self.client.force_login(self.boss)
        response = self.client.post(reverse("workflow_action_edit", args=[self.workflow.pk, self.confirm.pk]), {
            "position": "2", "name": "Confirm", "judgment": "{}", "connector_enabled": "on",
            "connector_input_mapping": "{}",
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pick at least one connector")

    def test_can_alter_must_be_assigned(self):
        self.client.force_login(self.boss)
        response = self.client.post(reverse("agents_create"), {
            "rollout": str(self.rollout.pk), "name": "Maya", "title": "T", "role": "R",
            "can_alter_workflows": [str(self.workflow.pk)],
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tick these workflows under Workflows too")


class ExecutionTests(SpecTestCase):
    def test_inception_not_triggered_on_add(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.assertFalse(agent.workflow_runs.exists())
        self.assertFalse(RolloutHistory.objects.exists())
        self.assertIn("Collect logins", agent.implementation_plan)

    def test_bot_auth(self):
        agent = self.add_agent("Maya Naidoo")
        url = reverse("agent_api_me")
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION="Bearer nodot").status_code, 401)
        credential, token = issue_credential(agent, "bot")
        self.assertNotIn(token.split(".", 1)[1], credential.secret_hash)
        bad = token.split(".")[0] + ".wrong"
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {bad}").status_code, 401)
        ok = self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["agent"]["username"], "maya.naidoo")
        credential.expires_at = timezone.now() - datetime.timedelta(minutes=1)
        credential.save()
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)
        credential.expires_at = None
        credential.save()
        revoke_credential(credential)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)

    def test_webhook_trigger_requires_can_alter(self):
        no = self.add_agent("Maya Naidoo", [self.workflow])
        yes = self.add_agent("Sipho Dlamini", [self.workflow], can_alter=[self.workflow])
        url = reverse("agent_api_trigger_workflow", args=[self.workflow.pk])
        self.assertEqual(self.post(url, self.bearer(no)).status_code, 403)
        self.assertFalse(WorkflowRun.objects.filter(agent=no).exists())
        history_before = RolloutHistory.objects.count()
        response = self.post(url, self.bearer(yes), {"input": {"invoice": {"number": "INV-1"}}})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(RolloutHistory.objects.count(), history_before + 1)
        run = WorkflowRun.objects.get(pk=response.json()["run"]["id"])
        self.assertEqual(run.trigger, WorkflowRun.TRIGGER_WEBHOOK)
        self.assertEqual(run.operating_bible_version, yes.current_operating_bible_version)

    def _run(self, agent):
        history = RolloutHistory.objects.create(rollout=self.rollout)
        return start_workflow_run(history, agent, self.workflow, company=self.company,
                                  input={"invoice": {"number": "INV-9"}})

    def test_connector_action_uses_tool_and_records_it(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        run = self._run(agent)
        auth = self.bearer(agent)
        url = reverse("agent_api_dispatch", args=[run.pk, self.read.pk])
        response = self.post(url, auth, {"context": {"billing_company": {"id": "co-1"}}}, HTTP_IDEMPOTENCY_KEY="key-1")
        self.assertEqual(response.status_code, 201, response.content)
        action_run = ActionRun.objects.get(pk=response.json()["action_run"]["id"])
        self.assertEqual(action_run.connector, self.ocr)
        self.assertEqual(action_run.status, "succeeded")
        self.assertEqual(action_run.result, {"text": "INV-001", "pages": 1})
        self.assertEqual(action_run.idempotency_key, "key-1")
        self.assertEqual(CALLS, [{
            "credential_ok": True, "inputs": {"company_id": "co-1", "invoice": {"number": "INV-9"}}, "key": "key-1",
        }])
        self.assertNotIn(SECRET_VALUE, response.content.decode())
        self.assertNotIn(SECRET_VALUE, json.dumps([action_run.result, action_run.errors]))
        # Same idempotency key: no second side effect.
        again = self.post(url, auth, {}, HTTP_IDEMPOTENCY_KEY="key-1")
        self.assertEqual(again.status_code, 200)
        self.assertEqual(len(CALLS), 1)

    def test_agent_does_non_connector_action_itself(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        run = self._run(agent)
        response = self.post(
            reverse("agent_api_dispatch", args=[run.pk, self.confirm.pk]), self.bearer(agent),
            {"decision": {"outcome": "confirmed", "rationale": "Owner said yes"}, "result": {"ok": True}},
        )
        self.assertEqual(response.status_code, 201)
        action_run = ActionRun.objects.get(pk=response.json()["action_run"]["id"])
        self.assertIsNone(action_run.connector)
        self.assertEqual(action_run.decision["outcome"], "confirmed")
        self.assertEqual(CALLS, [])

    def test_run_uses_pinned_bible_and_current_authorization(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        run = self._run(agent)
        pinned = run.operating_bible_version
        # Later edit: mapping changes and a new version is published; the run keeps the old one.
        self.read.connector_input_mapping = {"only": "workflow.input"}
        self.read.save()
        record_admin_change(self.boss, [{"model": "workflow_action", "action": "update", "label": "x"}], [agent])
        agent.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        auth = self.bearer(agent)
        response = self.post(reverse("agent_api_dispatch", args=[run.pk, self.read.pk]), auth, {})
        self.assertEqual(response.status_code, 201)
        self.assertIn("invoice", CALLS[0]["inputs"])
        run.refresh_from_db()
        self.assertEqual(run.operating_bible_version, pinned)
        # Revoked access takes effect for the existing run.
        AgentWorkflow.objects.filter(agent=agent, workflow=self.workflow).delete()
        response = self.post(reverse("agent_api_dispatch", args=[run.pk, self.confirm.pk]), auth, {})
        self.assertEqual(response.status_code, 403)

    def test_token_only_reaches_own_runs(self):
        maya = self.add_agent("Maya Naidoo", [self.workflow])
        sipho = self.add_agent("Sipho Dlamini", [self.workflow])
        run = self._run(maya)
        response = self.post(reverse("agent_api_dispatch", args=[run.pk, self.confirm.pk]), self.bearer(sipho), {})
        self.assertEqual(response.status_code, 404)

    def test_service_permission_required_by_action(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.confirm.judgment = {"rule": "x", "requires": {"service": "Yebo360", "operation": "create_invoice"}}
        self.confirm.save()
        record_admin_change(self.boss, [{"model": "workflow_action", "action": "update", "label": "x"}], [agent])
        run = self._run(agent)
        auth = self.bearer(agent)
        url = reverse("agent_api_dispatch", args=[run.pk, self.confirm.pk])
        self.assertEqual(self.post(url, auth, {}).status_code, 403)
        AgentServiceAccess.objects.create(
            agent=agent, service=Service.objects.create(name="Yebo360"), allowed_operations=["create_invoice"]
        )
        self.assertEqual(self.post(url, auth, {}).status_code, 201)

    def test_connector_webhook_trigger(self):
        allowed = self.add_agent("Maya Naidoo", [self.workflow])
        denied = self.add_agent("Sipho Dlamini", [self.inception])
        url = reverse("agent_api_trigger_connector", args=[self.ocr.pk])
        self.assertEqual(self.post(url, self.bearer(denied), {"inputs": {"a": 1}}).status_code, 403)
        response = self.post(url, self.bearer(allowed), {"inputs": {"a": 1}}, HTTP_IDEMPOTENCY_KEY="k")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"]["text"], "INV-001")
        self.assertEqual(CALLS[0]["key"], "k")

    def test_missing_vault_value_fails_without_leaking(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.ocr.credential_ref = "vault://connectors/ocr"
        self.ocr.save()
        run = self._run(agent)
        response = self.post(reverse("agent_api_dispatch", args=[run.pk, self.read.pk]), self.bearer(agent), {})
        action_run = ActionRun.objects.get(pk=response.json()["action_run"]["id"])
        self.assertEqual(action_run.status, "failed")
        self.assertIn("No vault resolver", action_run.errors[0]["message"])
        self.assertEqual(CALLS, [])




class OnboardTests(SpecTestCase):
    def test_onboard_button_on_agent_listings(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.client.force_login(self.boss)
        pages = [
            reverse("agents"),
            reverse("rollouts_detail", args=[self.rollout.pk]),
            reverse("agents_detail", args=[agent.pk]),
            reverse("companies_detail", args=[self.company.pk]),
            reverse("workflows_detail", args=[self.workflow.pk]),
        ]
        onboard_url = reverse("agents_onboard", args=[agent.pk])
        for url in pages:
            page = self.client.get(url)
            self.assertContains(page, 'type="submit">Onboard</button>', msg_prefix=url)
            self.assertContains(page, onboard_url, msg_prefix=url)
        viewer = User.objects.create_user("watcher", password="torque-test-pass-123")
        self.client.force_login(viewer)
        for url in pages:
            self.assertNotContains(self.client.get(url), onboard_url, msg_prefix=url)

    def test_onboard_triggers_type_inception_set(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        self.assertFalse(agent.workflow_runs.exists())
        self.client.force_login(self.boss)
        list_url = reverse("agents")
        response = self.client.post(reverse("agents_onboard", args=[agent.pk]), {"next": list_url})
        self.assertRedirects(response, list_url)
        response = self.client.get(list_url)
        self.assertContains(response, "Operations onboarding")
        self.assertContains(response, "Operations type")
        runs = list(agent.workflow_runs.filter(trigger=WorkflowRun.TRIGGER_INCEPTION))
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run.workflow, self.inception)
        self.assertEqual(run.rollout_history.rollout, self.rollout)
        finish_workflow_run(run)
        run.rollout_history.refresh_from_db()
        self.assertIsNotNone(run.rollout_history.ended_at)
        self.assertEqual(run.rollout_history.status, "completed")

    def test_onboard_uses_type_set_not_agent_assignments(self):
        only_on_agent = Workflow.objects.create(
            name="Only on the agent", workflow_type=Workflow.TYPE_INCEPTION
        )
        WorkflowAction.objects.create(workflow=only_on_agent, position=1, name="Agent-only step")
        agent = self.add_agent("Maya Naidoo", [only_on_agent])
        self.assertIn("Collect logins", agent.implementation_plan)
        self.assertNotIn("Agent-only step", agent.implementation_plan)
        self.client.force_login(self.boss)
        self.client.post(reverse("agents_onboard", args=[agent.pk]), {"next": reverse("agents")})
        self.assertEqual(
            list(agent.workflow_runs.filter(trigger=WorkflowRun.TRIGGER_INCEPTION).values_list("workflow", flat=True)),
            [self.inception.pk],
        )

    def test_onboard_does_not_overwrite_custom_plan(self):
        agent = self.add_agent("Maya Naidoo", implementation_plan="Custom plan for Maya.")
        self.assertEqual(agent.implementation_plan, "Custom plan for Maya.")
        self.client.force_login(self.boss)
        self.client.post(reverse("agents_onboard", args=[agent.pk]), {"next": reverse("agents")})
        agent.refresh_from_db()
        self.assertEqual(agent.implementation_plan, "Custom plan for Maya.")
        self.assertEqual(
            agent.current_operating_bible_version.document["implementation_plan"]["instructions"],
            "Custom plan for Maya.",
        )
        self.assertTrue(agent.workflow_runs.filter(workflow=self.inception).exists())

    def test_onboard_without_agent_type_does_not_create_history(self):
        agent = self.add_agent("Maya Naidoo", agent_type=None)
        self.assertIsNone(agent.agent_type)
        self.assertFalse(agent.implementation_plan)
        self.client.force_login(self.boss)
        response = self.client.post(
            reverse("agents_onboard", args=[agent.pk]),
            {"next": reverse("agents_detail", args=[agent.pk])},
            follow=True,
        )
        self.assertContains(response, "has no agent type")
        self.assertFalse(RolloutHistory.objects.exists())
        self.assertFalse(agent.workflow_runs.exists())

    def test_onboard_when_type_has_no_inception_set(self):
        empty = AgentType.objects.create(name="Empty type", description="No set yet")
        agent = self.add_agent("Maya Naidoo", agent_type=empty)
        self.client.force_login(self.boss)
        response = self.client.post(
            reverse("agents_onboard", args=[agent.pk]),
            {"next": reverse("agents")},
            follow=True,
        )
        self.assertContains(response, "Empty type has no initial inception workflow set")
        self.assertFalse(RolloutHistory.objects.exists())
        self.assertFalse(agent.workflow_runs.exists())

    def test_non_admin_cannot_onboard(self):
        agent = self.add_agent("Maya Naidoo")
        self.client.force_login(User.objects.create_user("viewer2", password="torque-test-pass-123"))
        response = self.client.post(reverse("agents_onboard", args=[agent.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(agent.workflow_runs.exists())

    def test_editing_type_set_publishes_for_agents_of_that_type(self):
        agent = self.add_agent("Maya Naidoo")
        other = self.add_agent("Sipho Dlamini", agent_type=None)
        self.client.force_login(self.boss)
        response = self.client.post(
            reverse("agent_types_edit", args=[self.agent_type.pk]),
            {
                "name": "Operations type",
                "description": "Updated description",
                "inception_workflows": [str(self.inception.pk)],
            },
        )
        self.assertEqual(response.status_code, 302)
        agent.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(agent.current_operating_bible_version.version, 2)
        self.assertEqual(agent.current_operating_bible_version.document["agent_type"]["description"], "Updated description")
        self.assertEqual(other.current_operating_bible_version.version, 1)


class IntegrityTests(SpecTestCase):
    def test_run_validation(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        other_rollout = Rollout.objects.create(name="Wave Two", date=datetime.date(2026, 12, 2))
        with self.assertRaises(Exception):
            WorkflowRun.objects.create(
                rollout_history=RolloutHistory.objects.create(rollout=other_rollout), agent=agent,
                workflow=self.workflow, operating_bible_version=agent.current_operating_bible_version,
            )
        foreign_workflow = Workflow.objects.create(name="Unrelated")
        foreign_action = WorkflowAction.objects.create(
            workflow=foreign_workflow, position=1, name="Not in this bible"
        )
        with self.assertRaises(Exception):  # workflow not in pinned Bible
            WorkflowRun.objects.create(
                rollout_history=RolloutHistory.objects.create(rollout=self.rollout), agent=agent,
                workflow=foreign_workflow, operating_bible_version=agent.current_operating_bible_version,
            )
        run = start_workflow_run(RolloutHistory.objects.create(rollout=self.rollout), agent, self.workflow)
        foreign = foreign_action
        with self.assertRaises(Exception):
            ActionRun.objects.create(workflow_run=run, action=foreign)
        with self.assertRaises(Exception):  # connector not enabled on this action
            ActionRun.objects.create(workflow_run=run, action=self.confirm, connector=self.ocr)

    def test_history_protected_from_deletion(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow])
        history = RolloutHistory.objects.create(rollout=self.rollout)
        start_workflow_run(history, agent, self.workflow)
        with_history = Rollout.objects.create(name="Only history", date=datetime.date(2026, 1, 1))
        RolloutHistory.objects.create(rollout=with_history)
        with self.assertRaises(ProtectedError):
            with_history.delete()
        with self.assertRaises(ProtectedError):
            history.delete()
        with self.assertRaises(ProtectedError):
            agent.bible_versions.first().agent.delete()
        self.assertEqual(agent.bible_versions.count(), 1)

    def test_agent_page_shows_new_fields(self):
        agent = self.add_agent("Maya Naidoo", [self.workflow], can_alter=[self.workflow])
        self.client.force_login(self.boss)
        page = self.client.get(reverse("agents_detail", args=[agent.pk]))
        for text in ("maya.naidoo", "Warm alto", "+27 82 555 0101", "Issue API token", "Can alter", "Onboard", "Operations type"):
            self.assertContains(page, text)
        page = self.client.get(reverse("agents"))
        self.assertContains(page, "Connectors")
        self.assertContains(page, "OCR")
        edit = self.client.get(reverse("agents_edit", args=[agent.pk]))
        for name in ("picture", "birthday", "phone_number", "voice", "implementation_plan", "can_alter_workflows"):
            self.assertContains(edit, f'name="{name}"')

    def test_issue_token_page_shows_token_once(self):
        agent = self.add_agent("Maya Naidoo")
        self.client.force_login(self.boss)
        response = self.client.post(reverse("agents_credential_create", args=[agent.pk]), {"label": "Main bot"})
        self.assertEqual(response.status_code, 200)
        token = response.context["token"]
        credential = agent.api_credentials.get()
        self.assertTrue(token.startswith(credential.token_id + "."))
        self.assertNotIn(token.split(".", 1)[1], json.dumps(list(agent.api_credentials.values("secret_hash"))))
        self.assertEqual(self.client.get(reverse("agent_api_me"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)
