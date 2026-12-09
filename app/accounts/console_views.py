"""Rollouts, Agents (incl. workflows and connectors) and Companies tabs.

Signed-in users can view. Only administrators can save, and every save that
affects how an agent operates versions the affected agents' Operating Bibles
(see accounts/bible.py).
"""

import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Count, OuterRef, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .agent_auth import issue_credential, revoke_credential
from .bible import (
    agents_for_agent_type,
    agents_for_connector,
    load_template,
    record_admin_change,
    seed_implementation_plan,
    type_inception_workflows,
)
from .email_blank_slate import mail_candidates
from .enquiries import roll_out_enquiry
from .enquiry_lookup import lookup_enquiry
from .console_forms import (
    AgentForm,
    AgentTypeForm,
    CompanyForm,
    ConnectorForm,
    RolloutForm,
    SaveRolloutTemplateForm,
    ServiceAccessForm,
    UseRolloutTemplateForm,
    WorkflowActionForm,
    WorkflowForm,
)
from .models import (
    Agent,
    AgentType,
    AgentApiCredential,
    AgentCompany,
    AgentServiceAccess,
    AgentWorkflow,
    Company,
    Connector,
    ProjectApplication,
    Rollout,
    RolloutHistory,
    RolloutTemplate,
    Workflow,
    WorkflowAction,
)
from .permissions import is_admin_user
from .rollout_templates import create_rollout_from_template, save_rollout_as_template
from .runner import trigger_inception

# Vault references are not secrets, but change records keep them out anyway.
REDACTED_FIELDS = {"credential_ref", "webhook_secret_ref"}


def _require_admin(request):
    if not is_admin_user(request.user):
        raise PermissionDenied("Only administrators can change console configuration.")



def _safe_next(request, fallback):
    candidate = request.POST.get("next") or ""
    if candidate and url_has_allowed_host_and_scheme(
        candidate, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return candidate
    return fallback


def _jsonable(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder, default=str))


def _display(value):
    if hasattr(value, "pk"):
        return {"id": str(value.pk), "label": str(value)}
    if isinstance(value, (list, tuple)) or hasattr(value, "model"):
        return sorted(str(v) for v in value)
    return _jsonable(value)


def _field_changes(form, names=None):
    names = names if names is not None else form.changed_data
    changed = {}
    for name in names:
        if name not in form.changed_data:
            continue
        before = form.get_initial_for_field(form.fields[name], name) if name in form.fields else None
        if name in form.fields and hasattr(form.fields[name], "queryset") and before is not None:
            qs = form.fields[name].queryset
            if isinstance(before, (list, tuple)):
                before = list(qs.filter(pk__in=before))
            else:
                before = qs.filter(pk=getattr(before, "pk", before)).first()
        if name in REDACTED_FIELDS:
            changed[name] = {"changed": True, "value": "omitted"}
            continue
        changed[name] = {"from": _display(before), "to": _display(form.cleaned_data.get(name))}
    return changed


def _versioned_message(request, label, versions):
    if versions:
        names = ", ".join(f"{v.agent.name} → v{v.version}" for v in versions)
        text = f"{label} saved. New Operating Bible versions: {names}."
    else:
        text = f"{label} saved. No agent is affected, so no Operating Bible version was created."
    messages.success(request, text)


def _change(model, obj, action, fields=None, **extra):
    entry = {"model": model, "id": str(obj.pk), "label": str(obj), "action": action}
    if fields:
        entry["fields"] = fields
    entry.update(extra)
    return entry


# --------------------------------------------------------------------- rollouts

@login_required
def rollouts_list(request):
    latest = RolloutHistory.objects.filter(rollout=OuterRef("pk")).order_by("-started_at")
    rollouts = Rollout.objects.select_related("home_company").annotate(
        agent_count=Count("agents", distinct=True),
        latest_status=Subquery(latest.values("status")[:1]),
        latest_started=Subquery(latest.values("started_at")[:1]),
    )
    templates = RolloutTemplate.objects.select_related("source_rollout").annotate(
        company_count=Count("company_slots", distinct=True),
        agent_count=Count("agent_slots", distinct=True),
    )
    return render(
        request,
        "console/rollouts_list.html",
        {"rollouts": rollouts, "templates": templates, "nav_section": "rollouts"},
    )


@login_required
def rollouts_create(request):
    _require_admin(request)
    form = RolloutForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            rollout = form.save()
            record_admin_change(request.user, [_change("rollout", rollout, "create")], [])
        messages.success(request, f"Rollout {rollout.name} has been created.")
        return redirect("rollouts_detail", pk=rollout.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": "Add rollout",
            "submit_label": "Create rollout",
            "back_url": "rollouts",
            "back_label": "Back to rollouts",
            "nav_section": "rollouts",
        },
    )


@login_required
def rollouts_detail(request, pk):
    rollout = get_object_or_404(Rollout, pk=pk)
    form = None
    if is_admin_user(request.user):
        form = RolloutForm(request.POST or None, instance=rollout)
    elif request.method == "POST":
        raise PermissionDenied("Only administrators can change console configuration.")
    if request.method == "POST" and form.is_valid():
        if form.has_changed():
            with transaction.atomic():
                rollout = form.save()
                fields = _field_changes(form)
                _, versions = record_admin_change(
                    request.user,
                    [_change("rollout", rollout, "update", fields)],
                    rollout.agents.all(),
                )
            _versioned_message(request, f"Rollout {rollout.name}", versions)
        else:
            messages.info(request, "No changes to save.")
        return redirect("rollouts_detail", pk=rollout.pk)
    history = rollout.history.annotate(run_count=Count("workflow_runs")).prefetch_related(
        "workflow_runs__agent", "workflow_runs__workflow", "workflow_runs__operating_bible_version"
    )
    return render(
        request,
        "console/rollout_detail.html",
        {
            "rollout": rollout,
            "form": form,
            "agents": rollout.agents.select_related("current_operating_bible_version", "agent_type"),
            "history": history,
            "nav_section": "rollouts",
        },
    )


# ------------------------------------------------------------ rollout templates

@login_required
def rollouts_save_template(request, pk):
    """Save a rollout's setup as a white-labelled rollout template. Administrators only."""
    _require_admin(request)
    rollout = get_object_or_404(Rollout, pk=pk)
    form = SaveRolloutTemplateForm(request.POST or None, initial={"name": rollout.name})
    if request.method == "POST" and form.is_valid():
        template = save_rollout_as_template(
            rollout, form.cleaned_data["name"], request.user, form.cleaned_data["description"]
        )
        messages.success(
            request,
            f"Template {template.name} saved from rollout {rollout.name}: "
            f"{template.company_slots.count()} companies, {template.agent_slots.count()} agents.",
        )
        return redirect("rollout_templates_detail", pk=template.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": f"Save {rollout.name} as a template",
            "lede": (
                "Keeps this rollout's companies, agents, agent types, workflows, company links and service "
                "access, with names stored as labels you replace when you use the template. API tokens, "
                "webhooks, credential references, clients, contact details and run history are not saved. "
                "The rollout itself is not changed."
            ),
            "submit_label": "Save template",
            "back_url": "rollouts_detail",
            "back_arg": rollout.pk,
            "back_label": "Back to rollout",
            "nav_section": "rollouts",
        },
    )


@login_required
def rollout_templates_detail(request, pk):
    template = get_object_or_404(RolloutTemplate.objects.select_related("source_rollout"), pk=pk)
    company_slots = list(template.company_slots.all())
    agent_slots = list(
        template.agent_slots.select_related("agent_type").prefetch_related(
            "company_links__company_slot", "workflow_links__workflow", "service_access__service",
            "service_access__company_slot",
        )
    )
    return render(
        request,
        "console/rollout_template_detail.html",
        {
            "template": template,
            "company_slots": [
                (slot, json.dumps(slot.settings, indent=2, ensure_ascii=False)) for slot in company_slots
            ],
            "agent_slots": agent_slots,
            "nav_section": "rollouts",
        },
    )


@login_required
def rollout_templates_use(request, pk):
    """Create a new rollout, companies and agents from a template. Administrators only."""
    _require_admin(request)
    template = get_object_or_404(RolloutTemplate, pk=pk)
    form = UseRolloutTemplateForm(request.POST or None, template=template, today=timezone.localdate())
    if request.method == "POST" and form.is_valid():
        rollout, agents, versions = create_rollout_from_template(
            template,
            name=form.cleaned_data["rollout_name"].strip(),
            date=form.cleaned_data["date"],
            company_names=form.company_names(),
            agent_names=form.agent_names(),
            admin_user=request.user,
            replace_labels=form.cleaned_data["replace_labels"],
        )
        messages.success(
            request,
            f"Rollout {rollout.name} created from template {template.name} with "
            f"{len(form.company_slots)} new companies and {len(agents)} new agents.",
        )
        if agents:
            users = ", ".join(a.user.get_username() for a in agents)
            messages.info(request, f"Django users created in the agent role: {users}.")
        _versioned_message(request, f"Rollout {rollout.name}", versions)
        return redirect("rollouts_detail", pk=rollout.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": f"Use template {template.name}",
            "lede": (
                "Creates a new rollout with new companies and new agents under the names you give here. Agent "
                "types, workflows, company links and service access are recreated as in the template. Service "
                "access has no credentials: add them per agent afterwards. The template is not changed."
            ),
            "submit_label": "Create rollout",
            "back_url": "rollout_templates_detail",
            "back_arg": template.pk,
            "back_label": "Back to template",
            "nav_section": "rollouts",
        },
    )


@login_required
@require_POST
def rollout_templates_delete(request, pk):
    _require_admin(request)
    template = get_object_or_404(RolloutTemplate, pk=pk)
    name = template.name
    with transaction.atomic():
        record_admin_change(
            request.user,
            [{"model": "rollout_template", "id": str(template.pk), "label": name, "action": "delete"}],
            [],
        )
        template.delete()
    messages.success(request, f"Template {name} deleted. Rollouts created from it are not affected.")
    return redirect("rollouts")


# ---------------------------------------------------------------------- agents

@login_required
def agents_list(request):
    agents = Agent.objects.select_related("rollout", "current_operating_bible_version", "user", "agent_type")
    workflows = Workflow.objects.annotate(
        action_count=Count("actions", distinct=True),
        agent_count=Count("agent_links", distinct=True),
    )
    connectors = Connector.objects.annotate(action_count=Count("action_links", distinct=True))
    return render(
        request,
        "console/agents_list.html",
        {
            "agents": agents,
            "workflows": workflows,
            "connectors": connectors,
            "has_blank_slate": Connector.objects.filter(name__iexact="Email Blank Slate").exists(),
            "agent_types": AgentType.objects.annotate(
                service_count=Count("service_permissions", distinct=True),
                agent_count=Count("agents", distinct=True),
                inception_count=Count("inception_links", distinct=True),
            ),
            "nav_section": "agents",
        },
    )


def _apply_assignments(agent, form):
    companies = list(form.cleaned_data.get("companies") or [])
    home = form.cleaned_data.get("home_company")
    AgentCompany.objects.filter(agent=agent).exclude(company__in=companies).delete()
    # Clear the old home flag first so the one-home-company constraint holds.
    AgentCompany.objects.filter(agent=agent, is_home_company=True).exclude(company=home).update(
        is_home_company=False
    )
    for company in companies:
        link, _ = AgentCompany.objects.get_or_create(agent=agent, company=company)
        is_home = home is not None and company.pk == home.pk
        if link.is_home_company != is_home:
            link.is_home_company = is_home
            link.save(update_fields=["is_home_company"])
    # Company-scoped grants for companies no longer assigned are removed.
    AgentServiceAccess.objects.filter(agent=agent, company__isnull=False).exclude(
        company__in=companies
    ).delete()
    workflows = list(form.cleaned_data.get("workflows") or [])
    can_alter = {w.pk for w in (form.cleaned_data.get("can_alter_workflows") or [])}
    AgentWorkflow.objects.filter(agent=agent).exclude(workflow__in=workflows).delete()
    for workflow in workflows:
        link, _ = AgentWorkflow.objects.get_or_create(agent=agent, workflow=workflow)
        allowed = workflow.pk in can_alter
        if link.can_alter != allowed:
            link.can_alter = allowed
            link.save(update_fields=["can_alter"])


def _agent_form_page(request, form, agent=None):
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": agent.name if agent else "Add agent",
            "lede": "Saving creates a new Operating Bible version for this agent.",
            "submit_label": "Save agent" if agent else "Create agent",
            "back_url": "agents",
            "back_label": "Back to agents",
            "nav_section": "agents",
            "no_rollouts": not Rollout.objects.exists(),
        },
    )


@login_required
def agents_create(request):
    _require_admin(request)
    form = AgentForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            agent = form.save()  # also creates the agent's Django user in the "agent" role
            _apply_assignments(agent, form)
            seed_implementation_plan(agent)
            _, versions = record_admin_change(
                request.user,
                [_change("agent", agent, "create", _field_changes(form))],
                [agent],
            )
        _versioned_message(request, f"Agent {agent.name}", versions)
        messages.info(request, f"Django user {agent.user.get_username()} was created in the agent role.")
        return redirect("agents_detail", pk=agent.pk)
    return _agent_form_page(request, form)


@login_required
def agents_edit(request, pk):
    _require_admin(request)
    agent = get_object_or_404(Agent, pk=pk)
    form = AgentForm(request.POST or None, instance=agent)
    if request.method == "POST" and form.is_valid():
        if not form.has_changed():
            messages.info(request, "No changes to save.")
            return redirect("agents_detail", pk=agent.pk)
        with transaction.atomic():
            fields = _field_changes(form)
            agent = form.save()
            _apply_assignments(agent, form)
            _, versions = record_admin_change(
                request.user, [_change("agent", agent, "update", fields)], [agent]
            )
        _versioned_message(request, f"Agent {agent.name}", versions)
        return redirect("agents_detail", pk=agent.pk)
    return _agent_form_page(request, form, agent)



@login_required
@require_POST
def agents_onboard(request, pk):
    """Start the agent type's initial inception set. Administrators only; not run automatically on add."""
    _require_admin(request)
    agent = get_object_or_404(
        Agent.objects.select_related("rollout", "current_operating_bible_version", "agent_type"),
        pk=pk,
    )
    next_url = _safe_next(request, reverse("agents_detail", args=[agent.pk]))
    if not agent.agent_type_id:
        messages.error(request, f"{agent.name} has no agent type, so onboarding was not started.")
        return redirect(next_url)
    workflows = type_inception_workflows(agent.agent_type)
    if not workflows:
        messages.error(
            request,
            f"{agent.agent_type.name} has no initial inception workflow set, so onboarding was not started.",
        )
        return redirect(next_url)
    seed_implementation_plan(agent)
    agent.refresh_from_db()
    version = agent.current_operating_bible_version
    missing = version is None or any(version.workflow_entry(workflow.pk) is None for workflow in workflows)
    current_plan = ((version.document or {}).get("implementation_plan") or {}).get("instructions") if version else None
    if missing or current_plan != agent.implementation_plan:
        record_admin_change(
            request.user,
            [_change("agent_type", agent.agent_type, "onboard", agent_id=str(agent.pk))],
            [agent],
        )
        agent.refresh_from_db()
    _, runs = trigger_inception(agent)
    if not runs:
        messages.error(
            request,
            f"{agent.agent_type.name} has no initial inception workflow set, so onboarding was not started.",
        )
    else:
        names = ", ".join(run.workflow.name for run in runs)
        messages.success(
            request,
            f"Onboarded {agent.name}. Inception triggered from the {agent.agent_type.name} agent type: {names}.",
        )
    return redirect(next_url)


@login_required
def agents_detail(request, pk):
    agent = get_object_or_404(
        Agent.objects.select_related("rollout", "current_operating_bible_version", "agent_type"), pk=pk
    )
    access_form = None
    if is_admin_user(request.user):
        access_form = ServiceAccessForm(agent=agent)
    versions = agent.bible_versions.select_related("admin_change", "admin_change__admin").order_by("-version")
    grants = list(agent.service_access.select_related("service", "company"))
    candidates = {g.pk for g in mail_candidates(agent)}
    mail_status = "none"
    if len(candidates) == 1:
        mail_status = "single"
    elif len(candidates) > 1:
        mail_status = "ambiguous"
    for grant in grants:
        grant.blank_slate_candidate = grant.pk in candidates
    return render(
        request,
        "console/agent_detail.html",
        {
            "agent": agent,
            "company_links": agent.company_links.select_related("company").order_by(
                "-is_home_company", "company__brand_name"
            ),
            "workflow_links": agent.workflow_links.select_related("workflow").prefetch_related(
                "workflow__actions"
            ).order_by("workflow__name"),
            "credentials": agent.api_credentials.all(),
            "grants": grants,
            "mail_grant_status": mail_status,
            "type_permissions": (
                agent.agent_type.service_permissions.select_related("service") if agent.agent_type_id else []
            ),
            "versions": versions,
            "runs": agent.workflow_runs.select_related(
                "workflow", "operating_bible_version", "rollout_history"
            )[:20],
            "access_form": access_form,
            "nav_section": "agents",
        },
    )


def _template_ordered(document):
    """JSONB does not keep key order; show top-level sections in template order."""
    order = list(load_template().keys()) + [
        "rollout", "agent_type", "implementation_plan", "webhook", "agent_api", "workflows",
    ]
    ordered = {key: document[key] for key in order if key in document}
    ordered.update({k: v for k, v in document.items() if k not in ordered})
    return ordered


@login_required
def agents_bible(request, pk, version):
    agent = get_object_or_404(Agent, pk=pk)
    bible = get_object_or_404(
        agent.bible_versions.select_related("admin_change", "previous_version"), version=version
    )
    return render(
        request,
        "console/agent_bible.html",
        {
            "agent": agent,
            "bible": bible,
            "document_json": json.dumps(_template_ordered(bible.document), indent=2, ensure_ascii=False),
            "changes_json": json.dumps(
                bible.admin_change.changes if bible.admin_change else [], indent=2, ensure_ascii=False
            ),
            "is_current": agent.current_operating_bible_version_id == bible.pk,
            "nav_section": "agents",
        },
    )


@login_required
def agents_access(request, pk, access_pk=None):
    _require_admin(request)
    agent = get_object_or_404(Agent, pk=pk)
    grant = get_object_or_404(AgentServiceAccess, pk=access_pk, agent=agent) if access_pk else None
    form = ServiceAccessForm(request.POST or None, instance=grant, agent=agent)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            grant = form.save()
            _, versions = record_admin_change(
                request.user,
                [_change(
                    "agent_service_access", grant, "update" if access_pk else "create",
                    _field_changes(form), agent_id=str(agent.pk),
                )],
                [agent],
            )
        _versioned_message(request, f"Service access {grant.service.name}", versions)
        return redirect("agents_detail", pk=agent.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": f"{agent.name} · service access",
            "lede": (
                "Credentials stay in the vault; store only a reference here. The Email Blank Slate connector "
                "(POST /api/agent/connectors/email-blank-slate/) reads this agent's service access whose service "
                "name contains imap, email or mail (or the one named in the request). Put the vault reference of "
                "the IMAP account here; it should resolve to JSON with host, port, username, password and "
                "security (ssl or starttls), or to the password with host and username sent in the request."
            ),
            "submit_label": "Save access",
            "back_url": "agents_detail",
            "back_arg": agent.pk,
            "back_label": "Back to agent",
            "datalist_id": "service-names",
            "datalist": form.service_names,
            "nav_section": "agents",
        },
    )


@login_required
@require_POST
def agents_access_delete(request, pk, access_pk):
    _require_admin(request)
    agent = get_object_or_404(Agent, pk=pk)
    grant = get_object_or_404(AgentServiceAccess, pk=access_pk, agent=agent)
    with transaction.atomic():
        entry = _change("agent_service_access", grant, "delete", agent_id=str(agent.pk))
        grant.delete()
        _, versions = record_admin_change(request.user, [entry], [agent])
    _versioned_message(request, "Service access removal", versions)
    return redirect("agents_detail", pk=agent.pk)


# ------------------------------------------------------------------- workflows

@login_required
def workflows_create(request):
    _require_admin(request)
    form = WorkflowForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            workflow = form.save()
            record_admin_change(request.user, [_change("workflow", workflow, "create")], [])
        messages.success(request, f"Workflow {workflow.name} has been created. Add its actions below.")
        return redirect("workflows_detail", pk=workflow.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": "Add workflow",
            "submit_label": "Create workflow",
            "back_url": "agents",
            "back_label": "Back to agents",
            "nav_section": "agents",
        },
    )


@login_required
def workflows_detail(request, pk):
    workflow = get_object_or_404(Workflow, pk=pk)
    form = None
    if is_admin_user(request.user):
        form = WorkflowForm(request.POST or None, instance=workflow)
    elif request.method == "POST":
        raise PermissionDenied("Only administrators can change console configuration.")
    if request.method == "POST" and form.is_valid():
        if form.has_changed():
            with transaction.atomic():
                fields = _field_changes(form)
                workflow = form.save()
                _, versions = record_admin_change(
                    request.user,
                    [_change("workflow", workflow, "update", fields)],
                    workflow.agents.all(),
                )
            _versioned_message(request, f"Workflow {workflow.name}", versions)
        else:
            messages.info(request, "No changes to save.")
        return redirect("workflows_detail", pk=workflow.pk)
    actions = workflow.actions.order_by("position").prefetch_related("connectors")
    return render(
        request,
        "console/workflow_detail.html",
        {
            "workflow": workflow,
            "form": form,
            "actions": [
                {
                    "action": a,
                    "judgment_json": json.dumps(a.judgment, indent=2, ensure_ascii=False),
                    "mapping_json": json.dumps(a.connector_input_mapping, indent=2, ensure_ascii=False),
                }
                for a in actions
            ],
            "links": workflow.agent_links.select_related(
                "agent", "agent__current_operating_bible_version"
            ).order_by("agent__name"),
            "nav_section": "agents",
        },
    )


@login_required
def workflow_action_edit(request, pk, action_pk=None):
    _require_admin(request)
    workflow = get_object_or_404(Workflow, pk=pk)
    action = get_object_or_404(WorkflowAction, pk=action_pk, workflow=workflow) if action_pk else None
    initial = {}
    if action is None:
        last = workflow.actions.order_by("-position").first()
        initial = {"position": (last.position + 1) if last else 1, "judgment": {}}
    form = WorkflowActionForm(request.POST or None, instance=action, workflow=workflow, initial=initial)
    if request.method == "POST" and form.is_valid():
        if action is not None and not form.has_changed():
            messages.info(request, "No changes to save.")
            return redirect("workflows_detail", pk=workflow.pk)
        with transaction.atomic():
            fields = _field_changes(form)
            saved = form.save()
            _, versions = record_admin_change(
                request.user,
                [_change(
                    "workflow_action", saved, "update" if action else "create", fields,
                    workflow_id=str(workflow.pk),
                )],
                workflow.agents.all(),
            )
        _versioned_message(request, f"Action {saved.name}", versions)
        return redirect("workflows_detail", pk=workflow.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": f"{workflow.name} · {'edit action' if action else 'add action'}",
            "lede": "Saving creates a new Operating Bible version for every agent assigned to this workflow.",
            "submit_label": "Save action",
            "back_url": "workflows_detail",
            "back_arg": workflow.pk,
            "back_label": "Back to workflow",
            "nav_section": "agents",
        },
    )


@login_required
@require_POST
def workflow_action_delete(request, pk, action_pk):
    _require_admin(request)
    workflow = get_object_or_404(Workflow, pk=pk)
    action = get_object_or_404(WorkflowAction, pk=action_pk, workflow=workflow)
    if action.runs.exists():
        messages.error(request, "This action has run history, so it cannot be deleted.")
        return redirect("workflows_detail", pk=workflow.pk)
    with transaction.atomic():
        entry = _change("workflow_action", action, "delete", workflow_id=str(workflow.pk))
        action.delete()
        _, versions = record_admin_change(request.user, [entry], workflow.agents.all())
    _versioned_message(request, "Action removal", versions)
    return redirect("workflows_detail", pk=workflow.pk)


# ------------------------------------------------------------------- companies

@login_required
def companies_list(request):
    companies = Company.objects.annotate(agent_count=Count("agent_links", distinct=True))
    return render(
        request,
        "console/companies_list.html",
        {"companies": companies, "nav_section": "companies"},
    )


@login_required
def companies_create(request):
    _require_admin(request)
    form = CompanyForm(request.POST or None, request.FILES or None, initial={"settings": {}})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            company = form.save()
            record_admin_change(request.user, [_change("company", company, "create")], [])
        messages.success(request, f"Company {company.brand_name} has been created.")
        return redirect("companies_detail", pk=company.pk)
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": "Add company",
            "submit_label": "Create company",
            "back_url": "companies",
            "back_label": "Back to companies",
            "nav_section": "companies",
        },
    )


@login_required
def companies_detail(request, pk):
    company = get_object_or_404(Company, pk=pk)
    form = None
    if is_admin_user(request.user):
        form = CompanyForm(request.POST or None, request.FILES or None, instance=company)
    elif request.method == "POST":
        raise PermissionDenied("Only administrators can change console configuration.")
    if request.method == "POST" and form.is_valid():
        if form.has_changed():
            with transaction.atomic():
                fields = _field_changes(form)
                company = form.save()
                _, versions = record_admin_change(
                    request.user,
                    [_change("company", company, "update", fields)],
                    company.agents.all(),
                )
            _versioned_message(request, f"Company {company.brand_name}", versions)
        else:
            messages.info(request, "No changes to save.")
        return redirect("companies_detail", pk=company.pk)
    return render(
        request,
        "console/company_detail.html",
        {
            "company": company,
            "form": form,
            "links": company.agent_links.select_related(
                "agent", "agent__rollout", "agent__current_operating_bible_version"
            ).order_by("agent__name"),
            "client_links": (
                company.client_links.select_related("client", "client__user").order_by("-is_owner", "client__name")
                if is_admin_user(request.user)
                else []
            ),
            "settings_json": json.dumps(company.settings, indent=2, ensure_ascii=False),
            "nav_section": "companies",
        },
    )


# ------------------------------------------------------------------ enquiries

# Contact details lead the filled columns. Everything else keeps this order,
# with columns that have a value on the current tab ahead of empty ones.
ENQUIRY_LIST_COLUMNS = [
    {"key": "received", "label": "Received", "contact": False},
    {"key": "company", "label": "Company", "contact": True},
    {"key": "name", "label": "Contact name", "contact": True},
    {"key": "email", "label": "Email", "contact": True},
    {"key": "website", "label": "Website", "contact": False},
    {"key": "google_maps_url", "label": "Google share link", "contact": False},
    {"key": "registration_number", "label": "Registration number", "contact": False},
    {"key": "address", "label": "Address", "contact": False},
    {"key": "location", "label": "Location", "contact": False},
    {"key": "company_size", "label": "Company size (number of employees)", "contact": False},
    {"key": "company_turnover", "label": "Turnover", "contact": False},
    {"key": "type_of_work", "label": "Type of work", "contact": False},
    {"key": "what_to_automate", "label": "What to automate", "contact": False},
    {"key": "logo", "label": "Logo", "contact": False},
    {"key": "lookup", "label": "Lookup", "contact": False},
    {"key": "status", "label": "Status", "contact": False},
    {"key": "rolled_out", "label": "Rolled out", "contact": False},
]


def _enquiry_column_filled(row, key):
    enquiry = row["enquiry"]
    if key == "received":
        return enquiry.created_at is not None
    if key == "company":
        return bool(enquiry.company)
    if key == "name":
        return bool(enquiry.name)
    if key == "email":
        return bool(enquiry.email)
    if key == "website":
        return bool(enquiry.website)
    if key == "google_maps_url":
        return bool(enquiry.google_maps_url)
    if key == "registration_number":
        return bool(enquiry.registration_number)
    if key == "address":
        return bool(enquiry.address.strip())
    if key == "location":
        return bool(enquiry.location)
    if key == "company_size":
        return bool(row["company_size"])
    if key == "company_turnover":
        return bool(enquiry.company_turnover)
    if key == "type_of_work":
        return bool(enquiry.type_of_work.strip())
    if key == "what_to_automate":
        return bool(enquiry.what_to_automate.strip())
    if key == "logo":
        return bool(enquiry.logo)
    if key == "lookup":
        return bool(enquiry.lookup_status or enquiry.lookup_note or enquiry.looked_up_at)
    if key == "status":
        return bool(enquiry.process_status)
    if key == "rolled_out":
        return bool(enquiry.rollout_id)
    return False


def enquiry_list_columns(rows):
    """Actions first, then filled contact fields, then other filled fields, then blanks."""
    ranked = []
    for index, column in enumerate(ENQUIRY_LIST_COLUMNS):
        filled = any(_enquiry_column_filled(row, column["key"]) for row in rows)
        ranked.append((0 if filled else 1, 0 if column["contact"] else 1, index, column))
    ranked.sort()
    columns = [{"key": "actions", "label": ""}]
    columns.extend({"key": column["key"], "label": column["label"]} for *_, column in ranked)
    return columns


ENQUIRY_FIELDS = [
    ("name", "Contact name", "Company contact name and client name", "text"),
    ("email", "Email", "Company contact email and client (matched or created by email)", "text"),
    ("company", "Company", "Company brand and legal name, client company, rollout name and home company", "text"),
    ("website", "Website", "Company website", "url"),
    ("google_maps_url", "Google share link", "Company and client Google share link", "url"),
    ("registration_number", "Registration number", "Company registration number", "text"),
    ("address", "Address", "Company and client address", "text"),
    ("location", "Location", "Company location, latitude and longitude", "text"),
    ("company_size", "Company size (number of employees)", "Company size (number of employees)", "text"),
    ("company_turnover", "Turnover", "Company turnover", "text"),
    ("type_of_work", "Type of work", "Company type of work", "text"),
    ("what_to_automate", "What to automate", "Company what to automate", "text"),
]


@login_required
def enquiries_list(request):
    """Enquiry form submissions. Administrators only, like Clients and Users."""
    _require_admin(request)
    allowed = {key for key, _ in ProjectApplication.PROCESS_STATUS_CHOICES}
    current_status = request.GET.get("status") or ProjectApplication.STATUS_ENQUIRY
    if current_status not in allowed:
        current_status = ProjectApplication.STATUS_ENQUIRY
    counts = {
        row["process_status"]: row["n"]
        for row in ProjectApplication.objects.values("process_status").annotate(n=Count("id"))
    }
    tabs = [
        {
            "value": value,
            "label": label,
            "count": counts.get(value, 0),
            "url": reverse("enquiries") + f"?status={value}",
            "active": value == current_status,
        }
        for value, label in ProjectApplication.PROCESS_STATUS_CHOICES
    ]
    size_labels = dict(ProjectApplication.COMPANY_SIZE_CHOICES)
    rows = []
    enquiries = ProjectApplication.objects.filter(process_status=current_status).select_related(
        "rollout", "rollout__home_company"
    )
    for enquiry in enquiries:
        rows.append(
            {
                "enquiry": enquiry,
                "company_size": size_labels.get(enquiry.company_size, enquiry.company_size) or "",
                "maps_note": (
                    enquiry.get_google_maps_source_display()
                    if enquiry.google_maps_url and enquiry.google_maps_source
                    else ""
                ),
            }
        )
    return render(
        request,
        "console/enquiries_list.html",
        {
            "rows": rows,
            "tabs": tabs,
            "current_status": current_status,
            "process_status_choices": ProjectApplication.PROCESS_STATUS_CHOICES,
            "columns": enquiry_list_columns(rows),
            "nav_section": "enquiries",
        },
    )


@login_required
@require_POST
def enquiries_lookup(request, pk):
    """Run the website / Google share link lookup again, now. Administrators only."""
    _require_admin(request)
    enquiry = get_object_or_404(ProjectApplication, pk=pk)
    if not (enquiry.website or enquiry.google_maps_url):
        messages.error(request, "This enquiry has no website or Google share link to look up.")
        return redirect("enquiries")
    enquiry = lookup_enquiry(enquiry)
    text = f"Lookup for {enquiry.company}: {enquiry.get_lookup_status_display() or 'not run'}."
    if enquiry.lookup_note:
        text += f" {enquiry.lookup_note}"
    messages.info(request, text)
    return redirect(
        reverse("enquiries") + f"?status={enquiry.process_status}#enquiry-{enquiry.pk}"
    )


@login_required
@require_POST
def enquiries_roll_out(request, pk):
    _require_admin(request)
    get_object_or_404(ProjectApplication, pk=pk)
    enquiry, created, details = roll_out_enquiry(pk, request.user)
    if not created:
        messages.info(
            request,
            f"{enquiry.company} has already been rolled out as {enquiry.rollout.name}. Nothing was created.",
        )
        return redirect("enquiries")
    company = details["company"]
    text = (
        f"Rolled out {enquiry.company}. Rollout {details['rollout'].name} was created with "
        f"{company.brand_name} as its home company"
        f"{' (new company)' if details['company_created'] else ' (existing company)'}."
    )
    client = details["client"]
    text += f" Client {client} {'created' if details['client_created'] else 'matched'}"
    if details["is_owner"]:
        text += f" and set as owner of {company.brand_name}."
    elif details["other_owner"]:
        text += f" and linked to {company.brand_name}; it already has an owner, so no owner was changed."
    else:
        text += f" and linked to {company.brand_name}."
    if details["kept"]:
        text += " Existing company values were kept for: " + ", ".join(details["kept"]) + "."
    messages.success(request, text)
    return redirect("rollouts_detail", pk=details["rollout"].pk)


@login_required
@require_POST
def enquiries_status(request, pk):
    """Move an enquiry to another process-status tab. Administrators only."""
    _require_admin(request)
    enquiry = get_object_or_404(ProjectApplication, pk=pk)
    new_status = request.POST.get("process_status", "")
    labels = dict(ProjectApplication.PROCESS_STATUS_CHOICES)
    if new_status not in labels:
        messages.error(request, "That is not a valid enquiry status.")
        return redirect("enquiries")
    if enquiry.process_status != new_status:
        old_status = enquiry.process_status
        with transaction.atomic():
            enquiry.process_status = new_status
            enquiry.save(update_fields=["process_status"])
            record_admin_change(
                request.user,
                [
                    _change(
                        "enquiry",
                        enquiry,
                        "update",
                        {"process_status": {"from": old_status, "to": new_status}},
                    )
                ],
                [],
            )
        messages.success(request, f"{enquiry.company} moved to {labels[new_status]}.")
    return redirect(reverse("enquiries") + f"?status={new_status}")


@login_required
@require_POST
def enquiries_delete(request, pk):
    """Delete only the enquiry row. A linked rollout, company or client is left in place."""
    _require_admin(request)
    enquiry = get_object_or_404(ProjectApplication, pk=pk)
    company_name = enquiry.company
    status = enquiry.process_status
    with transaction.atomic():
        record_admin_change(request.user, [_change("enquiry", enquiry, "delete")], [])
        enquiry.delete()
    messages.success(request, f"Enquiry from {company_name} deleted.")
    if status in dict(ProjectApplication.PROCESS_STATUS_CHOICES):
        return redirect(reverse("enquiries") + f"?status={status}")
    return redirect("enquiries")


# ------------------------------------------------------------------ connectors

@login_required
def connectors_edit(request, pk=None):
    """Create or edit a connector. Edits publish for every agent on an action using it."""
    _require_admin(request)
    connector = get_object_or_404(Connector, pk=pk) if pk else None
    initial = {"name": request.GET.get("name", "")[:200]} if connector is None and request.method == "GET" else None
    form = ConnectorForm(request.POST or None, instance=connector, initial=initial)
    if request.method == "POST" and form.is_valid():
        if connector is not None and not form.has_changed():
            messages.info(request, "No changes to save.")
            return redirect("agents")
        with transaction.atomic():
            before = agents_for_connector(connector) if connector is not None else []
            fields = _field_changes(form)
            saved = form.save()
            affected = {a.pk: a for a in before + agents_for_connector(saved)}
            _, versions = record_admin_change(
                request.user,
                [_change("connector", saved, "update" if connector else "create", fields)],
                list(affected.values()),
            )
        _versioned_message(request, f"Connector {saved.name}", versions)
        return redirect("agents")
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": connector.name if connector else "Add connector",
            "lede": (
                "A connector is one of our tools, such as OCR or a video flow. Saving publishes a new "
                "Operating Bible for every agent assigned to an action that uses it. The Email Blank Slate "
                "connector (name it exactly that) moves an IMAP INBOX into INBOX/old; it has no credential "
                "of its own: it reads the IMAP account from the calling agent's service access."
            ),
            "submit_label": "Save connector",
            "back_url": "agents",
            "back_label": "Back to agents",
            "nav_section": "agents",
        },
    )


# ----------------------------------------------------------- API credentials

@login_required
def agents_credential_create(request, pk):
    """Issue a bot API token. The token is shown once and never stored in plain text."""
    _require_admin(request)
    agent = get_object_or_404(Agent, pk=pk)
    if request.method == "POST":
        label = (request.POST.get("label") or "").strip() or "Bot token"
        with transaction.atomic():
            credential, token = issue_credential(agent, label)
            record_admin_change(
                request.user,
                [_change("agent_api_credential", credential, "create", agent_id=str(agent.pk))],
                [],
            )
        response = render(
            request,
            "console/credential_issued.html",
            {"agent": agent, "credential": credential, "token": token, "nav_section": "agents"},
        )
        response["Cache-Control"] = "no-store"
        return response
    return render(
        request,
        "console/credential_form.html",
        {"agent": agent, "nav_section": "agents"},
    )


@login_required
@require_POST
def agents_credential_revoke(request, pk, credential_pk):
    _require_admin(request)
    agent = get_object_or_404(Agent, pk=pk)
    credential = get_object_or_404(AgentApiCredential, pk=credential_pk, agent=agent)
    with transaction.atomic():
        revoke_credential(credential)
        record_admin_change(
            request.user,
            [_change("agent_api_credential", credential, "revoke", agent_id=str(agent.pk))],
            [],
        )
    messages.success(request, f"Token {credential.token_id} has been revoked.")
    return redirect("agents_detail", pk=agent.pk)


# ----------------------------------------------------------------- agent types

@login_required
def agent_types_edit(request, pk=None):
    """Create or edit an agent type and its initial inception set."""
    _require_admin(request)
    agent_type = get_object_or_404(AgentType, pk=pk) if pk else None
    form = AgentTypeForm(request.POST or None, instance=agent_type)
    if request.method == "POST" and form.is_valid():
        if agent_type is not None and not form.has_changed():
            messages.info(request, "No changes to save.")
            return redirect("agents")
        with transaction.atomic():
            before = agents_for_agent_type(agent_type) if agent_type is not None else []
            fields = _field_changes(form)
            saved = form.save()
            affected = {a.pk: a for a in before + agents_for_agent_type(saved)}
            _, versions = record_admin_change(
                request.user,
                [_change("agent_type", saved, "update" if agent_type else "create", fields)],
                list(affected.values()),
            )
        _versioned_message(request, f"Agent type {saved.name}", versions)
        return redirect("agents")
    return render(
        request,
        "console/form.html",
        {
            "form": form,
            "heading": agent_type.name if agent_type else "Add agent type",
            "lede": (
                "An agent type has a name and a description, and holds the initial inception "
                "workflow set. Onboard for an agent of this type triggers that set. It also holds the base "
                "service permissions every agent of this type has, on top of its own service access. Saving "
                "publishes a new Operating Bible for every agent of this type."
            ),
            "submit_label": "Save agent type",
            "back_url": "agents",
            "back_label": "Back to agents",
            "nav_section": "agents",
        },
    )
