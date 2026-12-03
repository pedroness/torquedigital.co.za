"""Operating Bible versioning for the agent console.

Every saved admin change that affects how an agent operates produces a new,
complete Operating Bible version for each affected agent:

1. record_admin_change() records the AdminChange,
2. builds a full new document for every affected agent from that agent's
   current version (or the uploaded template for a first version),
3. saves the change, the new versions and the current-version pointers in a
   single database transaction, locking each affected agent row so concurrent
   changes to the same agent get consistent version numbers.

Connector edits publish for every agent assigned to an action that uses the
connector (agents_for_connector()). Workflow runs pin the version they start
with (see accounts/runner.py).
"""

import copy
import json
from functools import lru_cache
from pathlib import Path

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from .models import (
    AdminChange,
    Agent,
    AgentCompany,
    AgentServiceAccess,
    AgentTypeServiceAccess,
    AgentWorkflow,
    OperatingBibleVersion,
    Workflow,
)

TEMPLATE_PATH = Path(__file__).resolve().parent / "operating_bible_template.json"
CONSOLE_SOURCE = "admin_console"
TYPE_SOURCE = "agent_type"
STORED_IN_VAULT = "Stored in vault"


@lru_cache(maxsize=1)
def _template_text():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def load_template():
    """Return a fresh deep copy of the complete uploaded Operating Bible template."""
    return json.loads(_template_text())


def deep_merge(base, overrides):
    """Merge overrides into base. Dicts merge recursively; other values replace."""
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            deep_merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)
    return base


def _iso(value):
    return value.isoformat() if value is not None else None


def _company_entries(agent, template):
    links = list(
        AgentCompany.objects.filter(agent=agent)
        .select_related("company")
        .order_by("-is_home_company", "company__brand_name")
    )
    if not links:
        return copy.deepcopy(template["companies"]), None
    base = next(
        (c for c in template["companies"] if isinstance(c, dict) and "_repeat_rule" not in c),
        {},
    )
    entries = []
    home = None
    for number, link in enumerate(links, start=1):
        company = link.company
        entry = copy.deepcopy(base)
        entry["company_number"] = number
        entry["company_id"] = str(company.pk)
        entry["is_home_company"] = link.is_home_company
        entry["company_legal_name"] = company.legal_name
        entry["brand_name"] = company.brand_name
        deep_merge(entry, company.settings if isinstance(company.settings, dict) else {})
        # Settings may not override identity or assignment keys.
        entry["company_id"] = str(company.pk)
        entry["is_home_company"] = link.is_home_company
        entries.append(entry)
        if link.is_home_company:
            home = entry
    return entries, home


def _service_entries(agent):
    entries = []
    grants = (
        AgentServiceAccess.objects.filter(agent=agent)
        .select_related("service", "company")
        .order_by("service__name", "company__brand_name")
    )
    if agent.agent_type_id:
        for base in AgentTypeServiceAccess.objects.filter(agent_type_id=agent.agent_type_id).select_related(
            "service", "agent_type"
        ).order_by("service__name"):
            entries.append({
                "source": TYPE_SOURCE,
                "agent_type": base.agent_type.name,
                "agent_type_service_access_id": str(base.pk),
                "service": base.service.name,
                "description": f"Base permission from the {base.agent_type.name} agent type",
                "applies_to": "every assigned company in companies[] (shared scope)",
                "allowed_operations": list(base.allowed_operations or []),
                "credentials": "None on the agent type; credentials come from the agent's own service access.",
            })
    for grant in grants:
        credentials = "Stored in vault"
        if grant.credential_ref:
            credentials = f"Stored in vault (ref: {grant.credential_ref})"
        entries.append({
            "source": CONSOLE_SOURCE,
            "service_access_id": str(grant.pk),
            "service": grant.service.name,
            "description": "Granted in the admin console",
            "applies_to": (
                grant.company.brand_name
                if grant.company
                else "every assigned company in companies[] (shared scope)"
            ),
            "allowed_operations": list(grant.allowed_operations or []),
            "credentials": credentials,
        })
    return entries


def _connector_entries(action):
    if not action.connector_enabled:
        return []
    return [
        {"id": str(c.pk), "name": c.name}
        for c in action.connectors.order_by("name")
    ]


def action_entry(action):
    return {
        "id": str(action.pk),
        "workflow_id": str(action.workflow_id),
        "position": action.position,
        "name": action.name,
        "instruction": action.instruction,
        "judgment": copy.deepcopy(action.judgment or {}),
        "connector_enabled": bool(action.connector_enabled),
        "connectors": _connector_entries(action),
        "connector_input_mapping": copy.deepcopy(action.connector_input_mapping or {}),
    }


def _workflow_entries(agent):
    entries = []
    links = (
        AgentWorkflow.objects.filter(agent=agent)
        .select_related("workflow")
        .prefetch_related("workflow__actions__connectors")
        .order_by("workflow__name")
    )
    for link in links:
        workflow = link.workflow
        triggers = ["inception"] if workflow.is_inception else []
        if link.can_alter:
            triggers.append("incoming_webhook")
        entries.append({
            "id": str(workflow.pk),
            "name": workflow.name,
            "description": workflow.description,
            "workflow_type": workflow.workflow_type,
            "can_alter": link.can_alter,
            "triggers": triggers,
            "actions": [action_entry(a) for a in workflow.actions.order_by("position")],
        })
    return entries


def type_inception_workflows(agent_type):
    """The initial inception set stored on an agent type. Empty if the type has none."""
    if agent_type is None:
        return []
    return list(
        agent_type.inception_workflows.filter(workflow_type=Workflow.TYPE_INCEPTION)
        .prefetch_related("actions", "actions__connectors")
        .order_by("name")
    )


def format_inception_instructions(workflows):
    parts = []
    for workflow in workflows:
        lines = [f"{workflow.name}" + (f": {workflow.description}" if workflow.description else "")]
        for action in workflow.actions.order_by("position"):
            text = f"{action.position}. {action.name}"
            if action.instruction:
                text += f" - {action.instruction}"
            lines.append(text)
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def inception_instructions_from_type(agent):
    """The agent type's initial inception instructions, not the agent's assigned workflows."""
    return format_inception_instructions(
        type_inception_workflows(agent.agent_type if agent.agent_type_id else None)
    )


def seed_implementation_plan(agent):
    """Source the implementation plan from the agent type's initial set when the plan is still blank.

    Never overwrites a plan that was already set or updated for this agent.
    """
    if agent.implementation_plan:
        return False
    plan = inception_instructions_from_type(agent)
    if not plan:
        return False
    agent.implementation_plan = plan
    agent.save(update_fields=["implementation_plan"])
    return True


def agent_type_entry(agent_type):
    if agent_type is None:
        return None
    return {
        "id": str(agent_type.pk),
        "name": agent_type.name,
        "description": agent_type.description,
        "service_permissions": [
            {
                "service": base.service.name,
                "allowed_operations": list(base.allowed_operations or []),
                "source": TYPE_SOURCE,
            }
            for base in agent_type.service_permissions.select_related("service").order_by("service__name")
        ],
        "inception_workflows": [
            {
                "id": str(workflow.pk),
                "name": workflow.name,
                "description": workflow.description,
                "workflow_type": workflow.workflow_type,
                "source": "agent_type_inception",
                "actions": [action_entry(action) for action in workflow.actions.order_by("position")],
            }
            for workflow in type_inception_workflows(agent_type)
        ],
    }


def build_document(agent, previous_document, version_number, change_summary, today=None):
    """Return a complete Operating Bible for agent.

    Starts from the previous version (or the template), re-applies everything
    configured in the console to the relevant sections, and carries every
    other section forward untouched.
    """
    template = load_template()
    doc = copy.deepcopy(previous_document) if previous_document else template
    for key, value in template.items():
        doc.setdefault(key, copy.deepcopy(value))  # never drop a template section
    today = (today or timezone.localdate()).isoformat()
    label = f"v{version_number}"

    bible = doc["operating_bible"]
    bible["agent"] = f"{agent.name} · {agent.title}"
    bible["version"] = label
    bible["last_updated"] = today
    bible["file_naming"] = bible.get("file_naming", "<agent-first-name>-operating-bible-v<N>.json")
    entry = {"version": label, "date": today, "change": change_summary}
    if previous_document:
        bible.setdefault("change_log", []).append(entry)
    else:
        entry["change"] = f"Initial setup from blueprint. {change_summary}".strip()
        bible["change_log"] = [entry]

    parts = agent.name.split()
    identity = doc["identity"]
    identity["name"] = agent.name
    identity["first_name"] = parts[0] if parts else agent.name
    identity["surname"] = " ".join(parts[1:]) if len(parts) > 1 else ""
    identity["title"] = agent.title
    identity["role"] = agent.role
    # Picture, birthday, phone number and voice match the agent's profile.
    identity["picture"] = agent.picture
    identity["birthday"] = _iso(agent.birthday)
    identity["phone_number"] = agent.phone_number
    identity["voice"] = agent.voice
    identity["django_username"] = agent.user.get_username() if agent.user_id else None

    doc["job_description"]["primary_objective"] = agent.job_specification

    doc["rollout"] = {
        "id": str(agent.rollout_id),
        "name": agent.rollout.name,
        "date": _iso(agent.rollout.date),
    }
    doc["webhook"] = {
        "url": agent.webhook_url,
        "secret": STORED_IN_VAULT,
        "purpose": "Separate credential for signing or verifying webhook requests.",
    }
    workflows = _workflow_entries(agent)
    type_doc = agent_type_entry(agent.agent_type if agent.agent_type_id else None)
    doc["agent_type"] = type_doc or {}
    doc["implementation_plan"] = {
        "description": (
            "Inception instructions. Originally sourced from the agent's type, then "
            "updated individually for this agent. Onboard triggers the type's initial set."
        ),
        "workflow_type": "inception",
        "source_agent_type": agent.agent_type.name if agent.agent_type_id else "",
        "instructions": agent.implementation_plan,
        "inception_workflows": [
            workflow["id"] for workflow in (type_doc or {}).get("inception_workflows", [])
        ],
    }
    doc["agent_api"] = {
        "authentication": "Authorization: Bearer <token_id>.<secret>",
        "credentials": STORED_IN_VAULT,
        "workflow_webhook": (
            "POST /api/agent/workflows/<workflow_id>/trigger/ - only for workflows where can_alter is true"
        ),
        "connector_webhook": "POST /api/agent/connectors/<connector_id>/trigger/",
        "email_blank_slate": (
            "POST /api/agent/connectors/email-blank-slate/ - IMAP account comes from the agent's own service access"
        ),
        "action_dispatch": "POST /api/agent/runs/<run_id>/actions/<action_id>/",
    }

    companies, home = _company_entries(agent, template)
    doc["companies"] = companies
    if home is not None:
        doc["company_profile"]["home_company"] = home["brand_name"]
        domain = home.get("domain")
        identity["business"] = (
            f"{home['brand_name']} ({domain})"
            if domain and not str(domain).startswith("{{")
            else home["brand_name"]
        )
    if companies and "_repeat_rule" not in companies[-1]:
        doc["company_profile"]["company_count"] = len(companies)

    services = [
        s for s in doc.get("services_allowed_to_admin", [])
        if not (isinstance(s, dict) and s.get("source") in (CONSOLE_SOURCE, TYPE_SOURCE))
    ]
    doc["services_allowed_to_admin"] = services + _service_entries(agent)

    doc["workflows"] = workflows
    return doc


def summarise(changes):
    parts = []
    for change in changes:
        label = change.get("label") or change.get("model", "change")
        action = change.get("action", "update")
        fields = change.get("fields")
        if fields:
            parts.append(f"{action} {label}: {', '.join(sorted(fields))}")
        else:
            parts.append(f"{action} {label}")
    return "; ".join(parts) or "Admin console change"


def agents_for_workflow(workflow):
    return list(Agent.objects.filter(workflow_links__workflow=workflow).distinct())


def agents_for_agent_type(agent_type):
    return list(Agent.objects.filter(agent_type=agent_type))


def agents_for_connector(connector):
    """Every agent assigned to a workflow with an action that uses this connector."""
    return list(
        Agent.objects.filter(
            workflow_links__workflow__actions__connector_links__connector=connector
        ).distinct()
    )


def record_admin_change(admin_user, changes, agents):
    """Record an admin change and version every affected agent's bible.

    Runs inside one transaction (nested inside the caller's, if any). Returns
    (admin_change, [new OperatingBibleVersion, ...]).
    """
    agent_ids = sorted({a.pk if hasattr(a, "pk") else a for a in agents}, key=str)
    summary = summarise(changes)
    is_user = admin_user is not None and getattr(admin_user, "pk", None) is not None
    with transaction.atomic():
        change = AdminChange.objects.create(
            admin=admin_user if is_user else None,
            admin_username=admin_user.get_username() if is_user else "system",
            changes=changes,
        )
        versions = []
        for agent in Agent.objects.select_for_update(of=("self",)).filter(pk__in=agent_ids).select_related(
            "rollout", "current_operating_bible_version", "user", "agent_type"
        ).order_by("pk"):
            current = agent.current_operating_bible_version
            if current is None:
                current = agent.bible_versions.order_by("-version").first()
            highest = agent.bible_versions.aggregate(m=Max("version"))["m"] or 0
            number = highest + 1
            document = build_document(
                agent, current.document if current else None, number, summary
            )
            version = OperatingBibleVersion.objects.create(
                agent=agent,
                version=number,
                previous_version=current,
                admin_change=change,
                document=document,
            )
            agent.current_operating_bible_version = version
            agent.save(update_fields=["current_operating_bible_version"])
            versions.append(version)
    return change, versions


def start_workflow_run(rollout_history, agent, workflow, company=None, **kwargs):
    """Start a run pinned to the agent's current Operating Bible version."""
    from .runner import start_workflow_run as _start

    return _start(rollout_history, agent, workflow, company=company, **kwargs)
