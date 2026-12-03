"""Save a rollout as a white-labelled template, and create new rollouts from one.

What a template keeps: the rollout's companies (brand and legal name as labels,
settings JSON, which one is home), its agents (name as a label, title, role,
job specification, implementation plan, voice, agent type) and the links
between them: agent → company (with home flag), agent → workflow (with
can_alter) and the shape of each agent's service access (service, company
scope, allowed operations).

What it never keeps: API credentials, webhook URLs and secret references,
service-access credential references, client links, company contact and
profile details (contact name/email, address, logo, Google share link and the
rest), agent personal details (picture, birthday, phone) and execution data
(rollout history, workflow and action runs, Operating Bible versions).

AgentType, Workflow, Service and Connector are shared catalog entries and are
referenced, never cloned.
"""

import re

from django.db import transaction

from .bible import record_admin_change, seed_implementation_plan
from .models import (
    Agent,
    AgentCompany,
    AgentServiceAccess,
    AgentWorkflow,
    Company,
    Rollout,
    RolloutTemplate,
    RolloutTemplateAgent,
    RolloutTemplateAgentCompany,
    RolloutTemplateAgentWorkflow,
    RolloutTemplateCompany,
    RolloutTemplateServiceAccess,
)


def rollout_companies(rollout):
    """The rollout's home company first, then every company its agents are assigned to."""
    ids = set(
        AgentCompany.objects.filter(agent__rollout=rollout).values_list("company_id", flat=True)
    )
    if rollout.home_company_id:
        ids.add(rollout.home_company_id)
    companies = list(Company.objects.filter(pk__in=ids).order_by("brand_name", "legal_name"))
    companies.sort(key=lambda c: c.pk != rollout.home_company_id)
    return companies


def save_rollout_as_template(rollout, name, admin_user, description=""):
    with transaction.atomic():
        template = RolloutTemplate.objects.create(
            name=name,
            description=description,
            rollout_label=rollout.name,
            source_rollout=rollout,
            created_by=admin_user if getattr(admin_user, "pk", None) else None,
        )
        company_slots = {}
        for position, company in enumerate(rollout_companies(rollout), start=1):
            company_slots[company.pk] = RolloutTemplateCompany.objects.create(
                template=template,
                position=position,
                label=company.brand_name or company.legal_name,
                legal_name_label=company.legal_name,
                settings=company.settings or {},
                is_home=company.pk == rollout.home_company_id,
            )
        agents = rollout.agents.select_related("agent_type").order_by("name")
        for position, agent in enumerate(agents, start=1):
            slot = RolloutTemplateAgent.objects.create(
                template=template,
                position=position,
                label=agent.name,
                title=agent.title,
                role=agent.role,
                job_specification=agent.job_specification,
                implementation_plan=agent.implementation_plan,
                voice=agent.voice,
                agent_type=agent.agent_type,
            )
            for link in agent.company_links.all():
                RolloutTemplateAgentCompany.objects.create(
                    agent_slot=slot,
                    company_slot=company_slots[link.company_id],
                    is_home_company=link.is_home_company,
                )
            for link in agent.workflow_links.all():
                RolloutTemplateAgentWorkflow.objects.create(
                    agent_slot=slot, workflow_id=link.workflow_id, can_alter=link.can_alter
                )
            for access in agent.service_access.all():
                # credential_ref is deliberately not copied.
                RolloutTemplateServiceAccess.objects.create(
                    agent_slot=slot,
                    service_id=access.service_id,
                    company_slot=company_slots.get(access.company_id) if access.company_id else None,
                    allowed_operations=list(access.allowed_operations or []),
                )
        record_admin_change(
            admin_user,
            [
                {
                    "model": "rollout_template",
                    "id": str(template.pk),
                    "label": str(template),
                    "action": "create",
                    "source_rollout_id": str(rollout.pk),
                }
            ],
            [],
        )
    return template


# ---------------------------------------------------------------- relabelling

def _relabeller(pairs):
    """Return a function that replaces each old label with its new name.

    Longer labels win (so "Acme (Pty) Ltd" is replaced before "Acme"), and a
    label is only replaced as a whole word, never inside another word.
    """
    mapping = {}
    for old, new in pairs:
        old = (old or "").strip()
        if old and new is not None and old != new and old not in mapping:
            mapping[old] = new
    if not mapping:
        return lambda text: text
    pattern = re.compile(
        "|".join(r"(?<!\w)" + re.escape(old) + r"(?!\w)" for old in sorted(mapping, key=len, reverse=True))
    )

    def relabel(text):
        if not text:
            return text
        return pattern.sub(lambda m: mapping[m.group(0)], text)

    return relabel


def _relabel_json(value, relabel):
    if isinstance(value, str):
        return relabel(value)
    if isinstance(value, list):
        return [_relabel_json(v, relabel) for v in value]
    if isinstance(value, dict):
        return {k: _relabel_json(v, relabel) for k, v in value.items()}
    return value


def create_rollout_from_template(
    template, *, name, date, company_names, agent_names, admin_user, replace_labels=True
):
    """Create a new rollout, companies and agents from a template.

    company_names maps company slot pk → (brand_name, legal_name).
    agent_names maps agent slot pk → agent name.
    The template and its source rollout are not changed.
    """
    company_slots = list(template.company_slots.all())
    agent_slots = list(
        template.agent_slots.select_related("agent_type").prefetch_related(
            "company_links", "workflow_links", "service_access"
        )
    )
    pairs = [(template.rollout_label, name)]
    for slot in company_slots:
        brand, legal = company_names[slot.pk]
        pairs += [(slot.legal_name_label, legal), (slot.label, brand)]
    for slot in agent_slots:
        pairs.append((slot.label, agent_names[slot.pk]))
    relabel = _relabeller(pairs) if replace_labels else (lambda text: text)

    with transaction.atomic():
        companies = {}
        for slot in company_slots:
            brand, legal = company_names[slot.pk]
            companies[slot.pk] = Company.objects.create(
                brand_name=brand,
                legal_name=legal or brand,
                settings=_relabel_json(slot.settings or {}, relabel),
            )
        home = next((companies[s.pk] for s in company_slots if s.is_home), None)
        rollout = Rollout.objects.create(name=name, date=date, home_company=home)
        changes = [
            {
                "model": "rollout",
                "id": str(rollout.pk),
                "label": str(rollout),
                "action": "create",
                "source": "rollout_template",
                "template_id": str(template.pk),
            }
        ]
        for slot in company_slots:
            company = companies[slot.pk]
            changes.append(
                {
                    "model": "company",
                    "id": str(company.pk),
                    "label": str(company),
                    "action": "create",
                    "source": "rollout_template",
                    "template_id": str(template.pk),
                    "template_label": slot.label,
                }
            )
        agents = []
        for slot in agent_slots:
            agent = Agent(
                rollout=rollout,
                name=agent_names[slot.pk],
                title=relabel(slot.title),
                role=relabel(slot.role),
                job_specification=relabel(slot.job_specification),
                implementation_plan=relabel(slot.implementation_plan),
                voice=slot.voice,
                agent_type=slot.agent_type,
            )
            agent.save()  # creates the agent's own Django user in the agent role
            # Non-home links first so the one-home-company constraint always holds.
            for link in sorted(slot.company_links.all(), key=lambda l: l.is_home_company):
                AgentCompany.objects.create(
                    agent=agent,
                    company=companies[link.company_slot_id],
                    is_home_company=link.is_home_company,
                )
            for link in slot.workflow_links.all():
                AgentWorkflow.objects.create(agent=agent, workflow_id=link.workflow_id, can_alter=link.can_alter)
            for access in slot.service_access.all():
                AgentServiceAccess.objects.create(
                    agent=agent,
                    service_id=access.service_id,
                    company=companies[access.company_slot_id] if access.company_slot_id else None,
                    allowed_operations=list(access.allowed_operations or []),
                    credential_ref=None,
                )
            seed_implementation_plan(agent)
            agents.append(agent)
            changes.append(
                {
                    "model": "agent",
                    "id": str(agent.pk),
                    "label": str(agent),
                    "action": "create",
                    "source": "rollout_template",
                    "template_id": str(template.pk),
                    "template_label": slot.label,
                }
            )
        _, versions = record_admin_change(admin_user, changes, agents)
    return rollout, agents, versions
