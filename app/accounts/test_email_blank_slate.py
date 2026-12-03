"""Tests for the Email Blank Slate connector, against an in-memory fake IMAP server.

No test connects to a real mailbox.
"""

import imaplib
import json
import os
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from . import connectors as connector_registry
from . import email_blank_slate as ebs
from .bible import record_admin_change
from .runner import start_workflow_run
from .test_spec import SpecTestCase
from .models import (
    AgentServiceAccess,
    AgentType,
    AgentTypeServiceAccess,
    Connector,
    RolloutHistory,
    Service,
    Workflow,
    WorkflowAction,
    WorkflowActionConnector,
)

PASSWORD = "imap-super-secret-pw-987"


class FakeImap:
    """Just enough IMAP4rev1 to exercise the connector. Mail is a list of (uid, flags) per folder."""

    instances = []

    def __init__(self, delimiter="/", caps="IMAP4REV1 MOVE UIDPLUS", inbox_count=3, folders=None, fail_copy=False,
                 flat=False):
        self.delimiter = delimiter
        self.caps = caps
        self.flat = flat
        self.fail_copy = fail_copy
        self.mail = {"INBOX": [[i, set()] for i in range(1, inbox_count + 1)]}
        self.mail["Sent"] = [[100, set()]]
        self.mail["Trash"] = [[200, set()]]
        for name in folders or []:
            self.mail[name] = []
        self.next_uid = 1000
        self.selected = None
        self.log = []
        self.logged_out = False

    # --- helpers
    def _delim(self):
        return "NIL" if self.flat else f'"{self.delimiter}"'

    def _uids(self, spec):
        wanted = set()
        for part in spec.split(","):
            wanted.add(int(part))
        return wanted

    def _add(self, folder, flags=()):
        self.next_uid += 1
        self.mail[folder].append([self.next_uid, set(flags)])

    # --- commands
    def capability(self):
        return "OK", [self.caps.encode()]

    def list(self, ref, pattern):
        self.log.append(("LIST", pattern))
        name = pattern.strip('"')
        if pattern == '""':
            return "OK", [f'(\\Noselect) {self._delim()} ""'.encode()]
        if name == "INBOX":
            return "OK", [f"(\\HasNoChildren) {self._delim()} INBOX".encode()]
        if name in self.mail:
            return "OK", [f'(\\HasNoChildren) {self._delim()} "{name}"'.encode()]
        return "OK", [None]

    def create(self, name):
        self.log.append(("CREATE", name))
        name = name.strip('"')
        assert name.startswith("INBOX" + self.delimiter), name
        self.mail[name] = []
        return "OK", [b"done"]

    def subscribe(self, name):
        self.log.append(("SUBSCRIBE", name))
        return "OK", [b"done"]

    def select(self, name, readonly=False):
        self.selected = name
        self.log.append(("SELECT", name, readonly))
        return "OK", [str(len(self.mail[name])).encode()]

    def uid(self, command, *args):
        command = command.upper()
        self.log.append(("UID " + command,) + tuple(a for a in args if a))
        box = self.mail[self.selected]
        if command == "SEARCH":
            return "OK", [" ".join(str(u) for u, _ in box).encode()]
        if command == "MOVE":
            assert "MOVE" in self.caps
            wanted, dest = self._uids(args[0]), args[1].strip('"')
            moving = [m for m in box if m[0] in wanted]
            self.mail[self.selected] = [m for m in box if m[0] not in wanted]
            for _, flags in moving:
                self._add(dest, flags)
            return "OK", [b"moved"]
        if command == "COPY":
            if self.fail_copy:
                return "NO", [b"copy failed"]
            wanted, dest = self._uids(args[0]), args[1].strip('"')
            for uid, flags in box:
                if uid in wanted:
                    self._add(dest, flags - {"\\Deleted"})
            return "OK", [b"copied"]
        if command == "STORE":
            for message in box:
                if message[0] in self._uids(args[0]):
                    message[1].add("\\Deleted")
            return "OK", [b"stored"]
        if command == "EXPUNGE":
            assert "UIDPLUS" in self.caps
            wanted = self._uids(args[0])
            self.mail[self.selected] = [m for m in box if not (m[0] in wanted and "\\Deleted" in m[1])]
            return "OK", [b"expunged"]
        raise AssertionError(command)

    def expunge(self):
        self.log.append(("EXPUNGE",))
        self.mail[self.selected] = [m for m in self.mail[self.selected] if "\\Deleted" not in m[1]]
        return "OK", [b"expunged"]

    def logout(self):
        self.logged_out = True
        return "BYE", [b""]

    def uids(self, folder):
        return [u for u, _ in self.mail[folder]]


def connect_to(fake):
    return mock.patch.object(ebs, "connect", return_value=fake)


class BlankSlateEngineTests(TestCase):
    def run_slate(self, fake, **kwargs):
        return ebs.blank_slate(fake, **kwargs)

    def test_move_when_server_supports_it(self):
        fake = FakeImap(delimiter="/")
        result = self.run_slate(fake)
        self.assertEqual(fake.uids("INBOX"), [])
        self.assertEqual(len(fake.mail["INBOX/old"]), 3)
        self.assertEqual(result["folder"], "INBOX/old")
        self.assertEqual(result["method"], "MOVE")
        self.assertEqual((result["moved"], result["inbox_remaining"], result["created_folder"]), (3, 0, True))
        self.assertIn(("UID MOVE", "1,2,3", '"INBOX/old"'), fake.log)
        self.assertNotIn(("EXPUNGE",), fake.log)

    def test_dot_delimiter_makes_child_of_inbox(self):
        fake = FakeImap(delimiter=".")
        result = self.run_slate(fake)
        self.assertEqual(result["folder"], "INBOX.old")
        self.assertEqual(len(fake.mail["INBOX.old"]), 3)
        self.assertEqual(fake.uids("INBOX"), [])

    def test_existing_old_folder_is_reused_not_recreated(self):
        fake = FakeImap(delimiter="/", folders=["INBOX/old"])
        fake.mail["INBOX/old"].append([5, set()])
        result = self.run_slate(fake)
        self.assertFalse(result["created_folder"])
        self.assertNotIn("CREATE", [entry[0] for entry in fake.log])
        self.assertEqual(len(fake.mail["INBOX/old"]), 4)  # existing mail kept, new mail added

    def test_other_folders_untouched(self):
        fake = FakeImap()
        self.run_slate(fake)
        self.assertEqual(fake.uids("Sent"), [100])
        self.assertEqual(fake.uids("Trash"), [200])

    def test_copy_fallback_without_move_uses_uid_expunge_for_copied_only(self):
        fake = FakeImap(caps="IMAP4REV1 UIDPLUS")
        result = self.run_slate(fake)
        self.assertEqual(result["method"], "COPY+EXPUNGE")
        self.assertEqual(fake.uids("INBOX"), [])
        self.assertEqual(len(fake.mail["INBOX/old"]), 3)
        commands = [entry[0] for entry in fake.log]
        self.assertIn("UID COPY", commands)
        self.assertIn("UID EXPUNGE", commands)
        self.assertNotIn("EXPUNGE", commands)

    def test_copy_fallback_without_uidplus_expunges_after_every_copy(self):
        fake = FakeImap(caps="IMAP4REV1")
        # a message the user already flagged \Deleted must be copied too, not lost
        fake.mail["INBOX"][0][1].add("\\Deleted")
        result = self.run_slate(fake)
        self.assertEqual(fake.uids("INBOX"), [])
        self.assertEqual(len(fake.mail["INBOX/old"]), 3)
        commands = [entry[0] for entry in fake.log]
        self.assertLess(max(i for i, c in enumerate(commands) if c == "UID COPY"), commands.index("EXPUNGE"))
        self.assertEqual(result["moved"], 3)

    def test_failed_copy_deletes_nothing(self):
        fake = FakeImap(caps="IMAP4REV1 UIDPLUS", fail_copy=True)
        with self.assertRaises(ebs.BlankSlateError):
            self.run_slate(fake)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])
        commands = [entry[0] for entry in fake.log]
        self.assertNotIn("UID STORE", commands)
        self.assertNotIn("UID EXPUNGE", commands)
        self.assertNotIn("EXPUNGE", commands)

    def test_batches_large_inbox(self):
        fake = FakeImap(inbox_count=1203)
        with mock.patch.object(ebs, "BATCH_SIZE", 500):
            result = self.run_slate(fake)
        self.assertEqual(result["moved"], 1203)
        self.assertEqual(len([e for e in fake.log if e[0] == "UID MOVE"]), 3)
        self.assertEqual(fake.uids("INBOX"), [])

    def test_empty_inbox_is_fine(self):
        fake = FakeImap(inbox_count=0)
        result = self.run_slate(fake)
        self.assertEqual((result["moved"], result["inbox_remaining"], result["method"]), (0, 0, None))

    def test_dry_run_changes_nothing(self):
        fake = FakeImap()
        result = self.run_slate(fake, dry_run=True)
        self.assertEqual((result["found"], result["moved"], result["dry_run"]), (3, 0, True))
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])
        self.assertNotIn("INBOX/old", fake.mail)
        self.assertIn(("SELECT", "INBOX", True), fake.log)

    def test_flat_namespace_without_delimiter_is_an_error(self):
        fake = FakeImap(flat=True)
        with self.assertRaises(ebs.BlankSlateError):
            self.run_slate(fake)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])


class BuildAccountTests(TestCase):
    def test_plain_password_credential_with_inputs(self):
        account = ebs.build_account(PASSWORD, {"host": "imap.example.com", "username": "me@example.com"})
        self.assertEqual(
            (account["host"], account["port"], account["security"], account["password"]),
            ("imap.example.com", 993, "ssl", PASSWORD),
        )

    def test_json_credential_wins_over_inputs(self):
        blob = json.dumps({"host": "imap.vaulted.example", "username": "u", "password": PASSWORD, "port": 1993})
        account = ebs.build_account(blob, {"host": "evil.example", "username": "other"})
        self.assertEqual((account["host"], account["username"], account["port"]), ("imap.vaulted.example", "u", 1993))

    def test_raw_password_in_inputs_is_rejected(self):
        with self.assertRaises(ebs.BlankSlateError):
            ebs.build_account(PASSWORD, {"host": "h", "username": "u", "password": "x"})

    def test_plaintext_security_is_rejected(self):
        with self.assertRaises(ebs.BlankSlateError):
            ebs.build_account(PASSWORD, {"host": "h", "username": "u", "security": "none"})

    def test_starttls_default_port(self):
        account = ebs.build_account(PASSWORD, {"host": "h", "username": "u", "security": "starttls"})
        self.assertEqual(account["port"], 143)

    def test_host_and_username_required(self):
        with self.assertRaises(ebs.BlankSlateError):
            ebs.build_account(PASSWORD, {"username": "u"})
        with self.assertRaises(ebs.BlankSlateError):
            ebs.build_account(PASSWORD, {"host": "h"})

    def test_private_hosts_are_refused(self):
        with mock.patch.object(ebs, "_resolve_addresses", return_value={"10.0.0.5"}):
            with self.assertRaises(ebs.BlankSlateError):
                ebs.check_host("mail.internal", 993)
            with override_settings(EMAIL_BLANK_SLATE_ALLOWED_HOSTS=["mail.internal"]):
                ebs.check_host("mail.internal", 993)
        with mock.patch.object(ebs, "_resolve_addresses", return_value={"93.184.216.34"}):
            ebs.check_host("imap.example.com", 993)


class BlankSlateEndpointTests(SpecTestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("agent_api_email_blank_slate")
        env = mock.patch.dict(os.environ, {"TD_TEST_IMAP_PW": PASSWORD, "TD_TEST_IMAP_JSON": json.dumps(
            {"host": "imap.vaulted.example", "username": "vaulted@example.com", "password": PASSWORD}
        )})
        env.start()
        self.addCleanup(env.stop)
        addresses = mock.patch.object(ebs, "_resolve_addresses", return_value={"93.184.216.34"})
        addresses.start()
        self.addCleanup(addresses.stop)
        # The connector has no credential of its own: the IMAP account is on the agent's service access.
        self.connector = Connector.objects.create(name="Email Blank Slate")
        self.fresh = Workflow.objects.create(name="Fresh start", description="Clear the inbox")
        action = WorkflowAction.objects.create(
            workflow=self.fresh, position=1, name="Blank slate", connector_enabled=True
        )
        WorkflowActionConnector.objects.create(action=action, connector=self.connector)
        self.agent = self.add_agent("Maya Naidoo", [self.fresh])
        self.other = self.add_agent("Sipho Dlamini", [self.fresh])
        self.agent.token_header = self.bearer(self.agent)
        self.other.token_header = self.bearer(self.other)
        self.imap = AgentServiceAccess.objects.create(
            agent=self.agent, service=Service.objects.create(name="IMAP mailbox"),
            allowed_operations=["blank_slate"], credential_ref="env://TD_TEST_IMAP_PW",
        )

    def post(self, body=None, agent=None, **extra):
        headers = agent.token_header if agent else {}
        return self.client.post(self.url, json.dumps(body or {}), content_type="application/json", **headers, **extra)

    def post_to(self, url, body, agent):
        return self.client.post(url, json.dumps(body), content_type="application/json", **agent.token_header)

    def body(self, **inputs):
        return {"inputs": {"host": "imap.example.com", "username": "me@example.com", **inputs}}

    def test_requires_authentication(self):
        fake = FakeImap()
        with connect_to(fake):
            self.assertEqual(self.post(self.body()).status_code, 401)
            self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_bad_token_is_rejected(self):
        fake = FakeImap()
        self.agent.token_header = {"HTTP_AUTHORIZATION": "Bearer tda_0000000000000000.wrong"}
        with connect_to(fake):
            self.assertEqual(self.post(self.body(), agent=self.agent).status_code, 401)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_agent_without_the_connector_is_forbidden(self):
        loner = self.add_agent("Thandi Zulu", [])
        loner.token_header = self.bearer(loner)
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(), agent=loner)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_connector_record_missing_is_404(self):
        self.connector.delete()
        self.assertEqual(self.post(self.body(), agent=self.agent).status_code, 404)

    def test_moves_inbox_into_old_using_service_access_credential(self):
        fake = FakeImap(delimiter=".")
        with connect_to(fake) as connect:
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        self.assertEqual((result["folder"], result["moved"], result["inbox_remaining"]), ("INBOX.old", 3, 0))
        self.assertEqual((result["service"], result["service_access_id"]), ("IMAP mailbox", str(self.imap.pk)))
        self.assertEqual(fake.uids("INBOX"), [])
        self.assertEqual(len(fake.mail["INBOX.old"]), 3)
        self.assertTrue(fake.logged_out)
        account = connect.call_args[0][0]
        self.assertEqual((account["host"], account["username"], account["password"]), ("imap.example.com", "me@example.com", PASSWORD))
        self.assertNotIn(PASSWORD, response.content.decode())

    def test_json_credential_on_service_access_supplies_the_account(self):
        self.imap.credential_ref = "env://TD_TEST_IMAP_JSON"
        self.imap.save()
        fake = FakeImap()
        with connect_to(fake) as connect:
            response = self.post({}, agent=self.agent)
        self.assertEqual(response.status_code, 200, response.content)
        account = connect.call_args[0][0]
        self.assertEqual((account["host"], account["username"], account["password"]), ("imap.vaulted.example", "vaulted@example.com", PASSWORD))
        self.assertNotIn(PASSWORD, response.content.decode())

    def test_grant_without_credential_reference_fails_without_moving(self):
        self.imap.credential_ref = None
        self.imap.save()
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_generic_trigger_endpoint_uses_the_same_service_access(self):
        fake = FakeImap()
        url = reverse("agent_api_trigger_connector", args=[self.connector.pk])
        with connect_to(fake):
            response = self.post_to(url, self.body(), self.agent)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["result"]["service"], "IMAP mailbox")
        self.assertEqual(fake.uids("INBOX"), [])

    def test_generic_trigger_ambiguous_grant_is_409_and_moves_nothing(self):
        AgentServiceAccess.objects.create(
            agent=self.agent, service=Service.objects.create(name="Support email"), credential_ref="env://TD_TEST_IMAP_PW"
        )
        fake = FakeImap()
        url = reverse("agent_api_trigger_connector", args=[self.connector.pk])
        with connect_to(fake):
            response = self.post_to(url, self.body(), self.agent)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_workflow_action_dispatch_uses_the_agents_service_access(self):
        history = RolloutHistory.objects.create(rollout=self.rollout)
        action = self.fresh.actions.get()
        self.assertTrue(action.connector_enabled)
        action.connector_input_mapping = {"host": "workflow.input.host", "username": "workflow.input.username"}
        action.save()
        record_admin_change(self.boss, [{"model": "workflow_action", "action": "update", "label": "x"}], [self.agent])
        run = start_workflow_run(
            history, self.agent, self.fresh, company=self.company,
            input={"host": "imap.example.com", "username": "me@example.com"},
        )
        fake = FakeImap()
        with connect_to(fake) as connect:
            response = self.client.post(
                reverse("agent_api_dispatch", args=[run.pk, action.pk]), "{}", content_type="application/json",
                **self.agent.token_header,
            )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["action_run"]["status"], "succeeded")
        self.assertEqual(fake.uids("INBOX"), [])
        self.assertEqual(connect.call_args[0][0]["password"], PASSWORD)
        self.assertNotIn(PASSWORD, response.content.decode())

    def test_agent_never_uses_another_agents_grant(self):
        fake = FakeImap()
        with connect_to(fake):
            no_grant = self.post(self.body(), agent=self.other)
            by_id = self.post(self.body(service_access_id=str(self.imap.pk)), agent=self.other)
            by_service = self.post(self.body(service="IMAP mailbox"), agent=self.other)
        self.assertEqual((no_grant.status_code, by_id.status_code, by_service.status_code), (404, 404, 404))
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_malformed_service_access_id_is_404(self):
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(service_access_id="not-a-uuid"), agent=self.agent)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_ambiguous_grants_fail_until_one_is_named(self):
        second = AgentServiceAccess.objects.create(
            agent=self.agent, service=Service.objects.create(name="Support email"),
            credential_ref="env://TD_TEST_IMAP_JSON",
        )
        fake = FakeImap()
        with connect_to(fake):
            ambiguous = self.post(self.body(), agent=self.agent)
        self.assertEqual(ambiguous.status_code, 409)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])
        with connect_to(fake) as connect:
            by_id = self.post(self.body(service_access_id=str(second.pk)), agent=self.agent)
        self.assertEqual(by_id.status_code, 200, by_id.content)
        self.assertEqual(connect.call_args[0][0]["host"], "imap.vaulted.example")
        fake2 = FakeImap()
        with connect_to(fake2) as connect:
            by_name = self.post(self.body(service="imap MAILBOX"), agent=self.agent)
        self.assertEqual(by_name.status_code, 200, by_name.content)
        self.assertEqual(connect.call_args[0][0]["host"], "imap.example.com")

    def test_no_mail_grant_fails_without_moving(self):
        self.imap.delete()
        AgentServiceAccess.objects.create(
            agent=self.agent, service=Service.objects.create(name="Yebo360"), credential_ref="env://TD_TEST_IMAP_PW"
        )
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 404)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_agent_type_cannot_supply_the_credential(self):
        self.imap.delete()
        base = AgentTypeServiceAccess.objects.create(
            agent_type=self.agent_type, service=Service.objects.create(name="Type IMAP"), allowed_operations=["blank_slate"]
        )
        self.assertFalse(hasattr(base, "credential_ref"))
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 404)

    def test_password_in_body_is_rejected_and_nothing_moves(self):
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(password="hunter2"), agent=self.agent)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("hunter2", response.content.decode())
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_login_failure_does_not_leak_the_password(self):
        with mock.patch.object(ebs, "connect", side_effect=ebs.BlankSlateError("The IMAP server rejected the login.")):
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(PASSWORD, response.content.decode())
        self.assertIn("rejected the login", response.json()["error"])

    def test_imap_library_errors_are_sanitised(self):
        with mock.patch.object(ebs, "connect", side_effect=imaplib.IMAP4.error(f"boom {PASSWORD}")):
            response = self.post(self.body(), agent=self.agent)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn(PASSWORD, response.content.decode())

    def test_dry_run(self):
        fake = FakeImap()
        with connect_to(fake):
            response = self.post(self.body(dry_run=True), agent=self.agent)
        self.assertEqual(response.json()["result"]["found"], 3)
        self.assertEqual(fake.uids("INBOX"), [1, 2, 3])

    def test_registered_as_connector_handler(self):
        self.assertIs(connector_registry.get_handler(self.connector), ebs.email_blank_slate)


class AgentTypeBasePermissionTests(SpecTestCase):
    """Base service permissions on the agent type: live, additive, editable in the UI."""

    def setUp(self):
        super().setUp()
        self.confirm.judgment = {"rule": "x", "requires": {"service": "Yebo360", "operation": "create_invoice"}}
        self.confirm.save()
        self.agent = self.add_agent("Maya Naidoo", [self.workflow])
        record_admin_change(self.boss, [{"model": "workflow_action", "action": "update", "label": "x"}], [self.agent])
        self.run = start_workflow_run(
            RolloutHistory.objects.create(rollout=self.rollout), self.agent, self.workflow, company=self.company,
            input={"invoice": {"number": "INV-9"}},
        )
        self.dispatch = reverse("agent_api_dispatch", args=[self.run.pk, self.confirm.pk])
        self.auth = self.bearer(self.agent)

    def edit_type(self, text, **extra):
        self.client.force_login(self.boss)
        data = {
            "name": self.agent_type.name, "description": self.agent_type.description,
            "inception_workflows": [str(self.inception.pk)], "service_permissions": text,
        }
        data.update(extra)
        response = self.client.post(reverse("agent_types_edit", args=[self.agent_type.pk]), data)
        self.client.logout()
        return response

    def test_base_permission_authorises_live_and_is_additive(self):
        self.assertEqual(self.post(self.dispatch, self.auth, {}).status_code, 403)
        self.assertEqual(self.edit_type("Yebo360: create_invoice, post_invoice").status_code, 302)
        row = AgentTypeServiceAccess.objects.get()
        self.assertEqual((row.service.name, row.allowed_operations), ("Yebo360", ["create_invoice", "post_invoice"]))
        # Nothing was copied into the agent's own grants.
        self.assertFalse(AgentServiceAccess.objects.filter(agent=self.agent).exists())
        self.assertEqual(self.post(self.dispatch, self.auth, {}).status_code, 201)

    def test_removing_the_base_permission_takes_effect_for_the_agent(self):
        self.edit_type("Yebo360: create_invoice")
        self.edit_type("")
        self.assertFalse(AgentTypeServiceAccess.objects.exists())
        self.assertEqual(self.post(self.dispatch, self.auth, {}).status_code, 403)

    def test_own_grant_still_works_without_base_permission(self):
        AgentServiceAccess.objects.create(
            agent=self.agent, service=Service.objects.create(name="Yebo360"), allowed_operations=["create_invoice"]
        )
        self.assertEqual(self.post(self.dispatch, self.auth, {}).status_code, 201)

    def test_base_permission_of_another_type_does_not_apply(self):
        other_type = AgentType.objects.create(name="Other type")
        AgentTypeServiceAccess.objects.create(
            agent_type=other_type, service=Service.objects.create(name="Yebo360"), allowed_operations=["create_invoice"]
        )
        self.assertEqual(self.post(self.dispatch, self.auth, {}).status_code, 403)

    def test_editing_publishes_a_new_bible_marked_as_agent_type(self):
        self.agent.refresh_from_db()
        before = self.agent.current_operating_bible_version.version
        self.edit_type("Yebo360: create_invoice")
        self.agent.refresh_from_db()
        version = self.agent.current_operating_bible_version
        self.assertEqual(version.version, before + 1)
        entries = [s for s in version.document["services_allowed_to_admin"] if s.get("source") == "agent_type"]
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["service"], entries[0]["allowed_operations"]), ("Yebo360", ["create_invoice"]))
        self.assertEqual(entries[0]["agent_type"], self.agent_type.name)
        self.assertNotIn("credential_ref", json.dumps(entries[0]))
        self.assertEqual(version.document["agent_type"]["service_permissions"][0]["service"], "Yebo360")
        # An own grant is exported next to it, marked as the agent's own, and the type entry is not duplicated.
        self.client.force_login(self.boss)
        self.client.post(
            reverse("agents_access_create", args=[self.agent.pk]),
            {"service_name": "IMAP mailbox", "operations": "blank_slate", "credential_ref": "vault://mail/maya"},
        )
        self.agent.refresh_from_db()
        sources = sorted(s["source"] for s in self.agent.current_operating_bible_version.document["services_allowed_to_admin"] if s.get("source"))
        self.assertEqual(sources, ["admin_console", "agent_type"])

    def test_type_form_edits_adds_and_removes(self):
        self.edit_type("Yebo360: create_invoice\nGmail: read")
        self.assertEqual(AgentTypeServiceAccess.objects.count(), 2)
        self.edit_type("Yebo360: read\nIMAP mailbox")
        rows = {r.service.name: r.allowed_operations for r in AgentTypeServiceAccess.objects.select_related("service")}
        self.assertEqual(rows, {"Yebo360": ["read"], "IMAP mailbox": []})
        self.client.force_login(self.boss)
        page = self.client.get(reverse("agent_types_edit", args=[self.agent_type.pk]))
        self.assertContains(page, "Yebo360: read")
        self.assertContains(page, "Base service permissions")

    def test_duplicate_service_lines_are_rejected(self):
        response = self.edit_type("Yebo360: read\nyebo360: create_invoice")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(AgentTypeServiceAccess.objects.exists())

    def test_only_admins_edit_type_permissions(self):
        staff = User.objects.create_user("viewer", password="torque-test-pass-123")
        self.client.force_login(staff)
        response = self.client.post(
            reverse("agent_types_edit", args=[self.agent_type.pk]),
            {"name": "x", "service_permissions": "Yebo360: read"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AgentTypeServiceAccess.objects.exists())


class BlankSlateConsoleUiTests(SpecTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)

    def test_connector_can_be_created_in_the_ui_with_no_credential(self):
        page = self.client.get(reverse("agents"))
        self.assertContains(page, "Add the Email Blank Slate connector")
        form = self.client.get(reverse("connectors_create") + "?name=Email%20Blank%20Slate")
        self.assertContains(form, 'value="Email Blank Slate"')
        response = self.client.post(reverse("connectors_create"), {"name": "Email Blank Slate", "credential_ref": ""})
        self.assertEqual(response.status_code, 302)
        connector = Connector.objects.get(name="Email Blank Slate")
        page = self.client.get(reverse("agents"))
        self.assertNotContains(page, "Add the Email Blank Slate connector")

    def test_connector_form_has_no_credential_field(self):
        form = self.client.get(reverse("connectors_create"))
        self.assertNotContains(form, "credential_ref")
        self.assertNotContains(form, "Credential reference")
        page = self.client.get(reverse("agents"))
        self.assertNotContains(page, "<th>Credentials</th>")

    def test_service_access_form_sets_the_imap_reference_and_agent_page_shows_sources(self):
        agent = self.add_agent("Maya Naidoo", [])
        AgentTypeServiceAccess.objects.create(
            agent_type=self.agent_type, service=Service.objects.create(name="Yebo360"), allowed_operations=["read"]
        )
        self.client.force_login(self.boss)
        form = self.client.get(reverse("agents_access_create", args=[agent.pk]))
        self.assertContains(form, "email-blank-slate")
        response = self.client.post(
            reverse("agents_access_create", args=[agent.pk]),
            {"service_name": "IMAP mailbox", "operations": "blank_slate", "credential_ref": "vault://mail/maya"},
        )
        self.assertEqual(response.status_code, 302)
        grant = AgentServiceAccess.objects.get(agent=agent)
        self.assertEqual(grant.credential_ref, "vault://mail/maya")
        page = self.client.get(reverse("agents_detail", args=[agent.pk]))
        self.assertContains(page, "Agent type")
        self.assertContains(page, "Yebo360")
        self.assertContains(page, "Email Blank Slate reads this")
        self.assertContains(page, "vault://mail/maya")
