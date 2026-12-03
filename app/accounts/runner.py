"""Workflow execution.

- A run pins the agent's current Operating Bible version when it starts. The
  action, judgment, input mapping and connector references are resolved from
  that pinned version for the whole run.
- Current authorization is checked before every dispatch, so revoked access
  (workflow unassigned, company removed, service grant withdrawn, token
  revoked) takes effect even for a run that already started.
- When connector_enabled is true the runner uses the enabled connector: it
  resolves the connector credential server-side from the vault, calls the
  handler with the action run's idempotency key, and records the connector and
  the result on the action run. When it is false, the agent does the action
  itself and reports the result.
- Credentials and authentication headers never go into run logs or records.
"""

import copy

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .connectors import ConnectorUnavailable, get_handler
from .bible import type_inception_workflows
from .models import (
    ActionRun,
    Agent,
    AgentCompany,
    AgentServiceAccess,
    AgentTypeServiceAccess,
    AgentWorkflow,
    Connector,
    RolloutHistory,
    Workflow,
    WorkflowAction,
    WorkflowRun,
)
from .vault import VaultError, resolve

FINISHED = {"succeeded", "failed", "cancelled", "completed"}


class RunError(Exception):
    """A dispatch was refused. status is the HTTP status the API should use."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------- rollout history

def start_rollout_execution(rollout, logs=None):
    """Insert one RolloutHistory row for this execution."""
    return RolloutHistory.objects.create(rollout=rollout, logs=list(logs or []))


def finish_rollout_execution(history, status="completed", log=None, error=None):
    """Fill the end time when the execution finishes."""
    with transaction.atomic():
        history = RolloutHistory.objects.select_for_update().get(pk=history.pk)
        if log:
            history.logs = list(history.logs or []) + [log]
        if error:
            history.errors = list(history.errors or []) + [error]
        history.status = status
        history.ended_at = timezone.now()
        history.save(update_fields=["logs", "errors", "status", "ended_at"])
    return history


# -------------------------------------------------------------------- runs

def start_workflow_run(rollout_history, agent, workflow, company=None, trigger=WorkflowRun.TRIGGER_MANUAL, input=None):
    """Start a run pinned to the agent's current Operating Bible version."""
    agent = Agent.objects.select_related("current_operating_bible_version").get(pk=agent.pk)
    version = agent.current_operating_bible_version
    if version is None:
        raise ValueError("Agent has no Operating Bible version yet.")
    return WorkflowRun.objects.create(
        rollout_history=rollout_history,
        agent=agent,
        workflow=workflow,
        operating_bible_version=version,
        company=company,
        trigger=trigger,
        input=copy.deepcopy(input or {}),
    )


def finish_workflow_run(run, status="completed"):
    with transaction.atomic():
        run = WorkflowRun.objects.select_for_update().get(pk=run.pk)
        run.status = status
        run.ended_at = timezone.now()
        run.save(update_fields=["status", "ended_at"])
        history = run.rollout_history
        if history.ended_at is None and not history.workflow_runs.filter(ended_at__isnull=True).exists():
            failed = history.workflow_runs.filter(status="failed").exists()
            finish_rollout_execution(
                history,
                "failed" if failed else "completed",
                log={"at": timezone.now().isoformat(), "event": "all workflow runs finished"},
            )
    return run


def trigger_inception(agent):
    """Trigger the agent type's initial inception set (Onboard).

    One RolloutHistory row records the inception execution; each inception
    workflow on the agent's type gets a run pinned to the agent's current
    Bible version. If the agent has no type, or that type has no inception
    workflow, nothing is created. Assigned workflows that are not on the type
    are not triggered.
    """
    workflows = type_inception_workflows(agent.agent_type if agent.agent_type_id else None)
    if not workflows:
        return None, []
    with transaction.atomic():
        history = start_rollout_execution(
            agent.rollout,
            logs=[{"at": timezone.now().isoformat(), "event": "inception", "agent_id": str(agent.pk)}],
        )
        runs = [
            start_workflow_run(
                history, agent, workflow,
                company=agent.home_company,
                trigger=WorkflowRun.TRIGGER_INCEPTION,
                input={"implementation_plan": agent.implementation_plan},
            )
            for workflow in workflows
        ]
    return history, runs


def trigger_workflow_by_webhook(agent, workflow, company=None, input=None):
    """Incoming webhook: only an agent with can_alter on the workflow may trigger it."""
    link = AgentWorkflow.objects.filter(agent=agent, workflow=workflow).first()
    if link is None:
        raise RunError("This workflow is not assigned to the agent.", 403)
    if not link.can_alter:
        raise RunError("The agent does not have permission to alter this workflow.", 403)
    if company is not None and not AgentCompany.objects.filter(agent=agent, company=company).exists():
        raise RunError("The company is not assigned to the agent.", 403)
    with transaction.atomic():
        history = start_rollout_execution(
            agent.rollout,
            logs=[{
                "at": timezone.now().isoformat(),
                "event": "incoming webhook",
                "agent_id": str(agent.pk),
                "workflow_id": str(workflow.pk),
            }],
        )
        run = start_workflow_run(
            history, agent, workflow, company=company,
            trigger=WorkflowRun.TRIGGER_WEBHOOK, input=input,
        )
    return run


# --------------------------------------------------------------- authorization

def _service_requirement(entry):
    judgment = entry.get("judgment") or {}
    requires = judgment.get("requires") if isinstance(judgment, dict) else None
    if not isinstance(requires, dict) or not requires.get("service"):
        return None
    return requires


def check_authorization(agent, run, entry):
    """Current authorization, checked before every dispatch."""
    if run.agent_id != agent.pk:
        raise RunError("This run belongs to another agent.", 403)
    if not AgentWorkflow.objects.filter(agent=agent, workflow_id=run.workflow_id).exists():
        raise RunError("The workflow is no longer assigned to the agent.", 403)
    if run.company_id and not AgentCompany.objects.filter(agent=agent, company_id=run.company_id).exists():
        raise RunError("The run's company is no longer assigned to the agent.", 403)
    requires = _service_requirement(entry)
    if requires:
        grants = AgentServiceAccess.objects.filter(agent=agent, service__name=requires["service"])
        if run.company_id:
            grants = grants.filter(Q(company_id=run.company_id) | Q(company__isnull=True))
        operation = requires.get("operation")
        # Effective permissions = the agent type's base set (read live) + the agent's own grants.
        base = AgentTypeServiceAccess.objects.none()
        if agent.agent_type_id:
            base = AgentTypeServiceAccess.objects.filter(
                agent_type_id=agent.agent_type_id, service__name=requires["service"]
            )
        ok = any(
            operation is None or operation in (grant.allowed_operations or [])
            for grant in list(grants) + list(base)
        )
        if not ok:
            raise RunError("The agent does not have the service permission this action requires.", 403)


# -------------------------------------------------------------- input mapping

def _lookup(context, path):
    value = context
    for part in str(path).split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return copy.deepcopy(value)


def map_inputs(mapping, context):
    """connector_input_mapping: {"input_name": "dotted.path.in.context"}."""
    return {key: _lookup(context, path) for key, path in (mapping or {}).items()}


def _context(run, extra):
    context = copy.deepcopy(extra or {})
    context.setdefault("workflow", {})
    if isinstance(context["workflow"], dict):
        context["workflow"].setdefault("input", copy.deepcopy(run.input or {}))
        context["workflow"].setdefault("id", str(run.workflow_id))
    if run.company_id:
        context.setdefault("company", {"id": str(run.company_id), "brand_name": run.company.brand_name})
    context.setdefault("agent", {"id": str(run.agent_id)})
    return context


def _scrub(message, secret):
    message = str(message)
    if secret:
        message = message.replace(str(secret), "[redacted]")
    return message[:500]


def service_credential(handler, agent, inputs):
    """Resolve the calling agent's service-access credential for a handler that needs one.

    Returns (credential, grant); (None, None) when the handler needs no service
    login. Raises RunError (selection problems) or VaultError.
    """
    select = getattr(handler, "select_service_access", None)
    if select is None:
        return None, None
    if agent is None:
        raise RunError("This connector needs the calling agent's service access.", 400)
    grant = select(agent, inputs)
    if not grant.credential_ref:
        raise RunError("The selected service access has no credential reference.", 409)
    return resolve(grant.credential_ref), grant


def run_connector(connector, inputs, idempotency_key, agent=None):
    """Call the handler. Returns (status, result, error).

    The connector has no credential of its own: when the handler needs a
    service login it is the authenticated agent's AgentServiceAccess credential,
    resolved server-side from the vault.
    """
    credential = None
    try:
        handler = get_handler(connector)
        credential, grant = service_credential(handler, agent, inputs)
        result = handler(
            connector=connector, credential=credential, inputs=inputs, idempotency_key=idempotency_key
        )
        if grant is not None and isinstance(result, dict):
            result["service"] = grant.service.name
            result["service_access_id"] = str(grant.pk)
        return "succeeded", result, None
    except (ConnectorUnavailable, VaultError, RunError) as exc:
        return "failed", None, str(exc)
    except Exception as exc:
        return "failed", None, f"{type(exc).__name__}: {_scrub(exc, credential)}"


# ------------------------------------------------------------------ dispatch

def dispatch_action(agent, run, action_id, *, idempotency_key=None, decision=None, result=None,
                    status=None, context=None, connector_id=None):
    """Dispatch one action of a run for the authenticated agent.

    Idempotent per key: a repeated key returns the existing action run.
    """
    run = WorkflowRun.objects.select_related("operating_bible_version", "company").get(pk=run.pk)
    if run.status in FINISHED or run.ended_at is not None:
        raise RunError("This run has finished.", 409)
    entry = run.operating_bible_version.action_entry(run.workflow_id, action_id)
    if entry is None:
        raise RunError("The action is not in the Operating Bible version pinned to this run.", 404)
    check_authorization(agent, run, entry)

    if idempotency_key:
        existing = ActionRun.objects.filter(idempotency_key=str(idempotency_key)).first()
        if existing is not None:
            if existing.workflow_run_id != run.pk or str(existing.action_id) != str(action_id):
                raise RunError("This idempotency key was used for a different action run.", 409)
            return existing, False

    action = WorkflowAction.objects.filter(pk=action_id, workflow_id=run.workflow_id).first()
    if action is None:
        raise RunError("The action no longer exists in this workflow.", 404)

    fields = {"workflow_run": run, "action": action, "decision": decision}
    if idempotency_key:
        fields["idempotency_key"] = str(idempotency_key)

    if not entry.get("connector_enabled"):
        # The agent does the action itself and reports the outcome.
        action_run = ActionRun.objects.create(
            status=status or "succeeded", result=result, **fields
        )
        return action_run, True

    pinned = [c for c in entry.get("connectors", []) if isinstance(c, dict) and c.get("id")]
    if connector_id:
        pinned = [c for c in pinned if c["id"] == str(connector_id)]
    if not pinned:
        raise RunError("No connector is enabled for this action in the pinned Operating Bible.", 409)
    if len(pinned) > 1:
        raise RunError("Several connectors are enabled for this action; pass connector_id.", 400)
    connector = Connector.objects.filter(pk=pinned[0]["id"]).first()
    if connector is None:
        raise RunError("The pinned connector no longer exists.", 409)

    action_run = ActionRun.objects.create(status="running", connector=connector, **fields)
    inputs = map_inputs(entry.get("connector_input_mapping"), _context(run, context))
    outcome, value, error = run_connector(connector, inputs, action_run.idempotency_key, agent=agent)
    action_run.status = outcome
    action_run.result = value
    if error:
        action_run.errors = list(action_run.errors or []) + [{"at": timezone.now().isoformat(), "message": error}]
    action_run.save(update_fields=["status", "result", "errors"])
    return action_run, True


def connector_allowed_for(agent, connector):
    """An agent may trigger a connector if it is enabled on an action of a workflow assigned to it."""
    return WorkflowAction.objects.filter(
        connector_enabled=True,
        connector_links__connector=connector,
        workflow__agent_links__agent=agent,
    ).exists()


def trigger_connector_by_webhook(agent, connector, inputs, idempotency_key=None):
    """A connector triggered directly by an agent through a webhook, if needed."""
    if not connector_allowed_for(agent, connector):
        raise RunError("The connector is not enabled on any action assigned to this agent.", 403)
    inputs = copy.deepcopy(inputs or {})
    try:
        handler = get_handler(connector)
    except ConnectorUnavailable:
        return run_connector(connector, inputs, idempotency_key, agent=agent)
    # Fail with a clear HTTP status (404/409) before anything runs if the service access is missing or ambiguous.
    service_credential_check = getattr(handler, "select_service_access", None)
    if service_credential_check is not None:
        grant = service_credential_check(agent, inputs)
        if not grant.credential_ref:
            raise RunError("The selected service access has no credential reference.", 409)
    return run_connector(connector, inputs, idempotency_key, agent=agent)
