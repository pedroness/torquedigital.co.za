"""Bot-facing API, authenticated with Authorization: Bearer <token_id>.<secret>.

A valid token only grants access to the authenticated agent's own authorized
actions. Requests and responses never include credentials, and the
Authorization header is never logged.

Optional webhook signing: when X-Torque-Signature: sha256=<hex> is sent, it
must be the HMAC-SHA256 of the raw body keyed with the agent's webhook secret
(resolved server-side from webhook_secret_ref). The webhook secret is a
separate credential from the API token.
"""

import hashlib
import hmac
import json
import logging
from functools import wraps

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .agent_auth import AgentAuthError, authenticate_agent
from .models import AgentCompany, Company, Connector, Workflow, WorkflowRun
from .runner import (
    RunError,
    dispatch_action,
    finish_workflow_run,
    trigger_connector_by_webhook,
    trigger_workflow_by_webhook,
)
from .vault import VaultError, resolve

logger = logging.getLogger(__name__)
SIGNATURE_HEADER = "HTTP_X_TORQUE_SIGNATURE"


def _error(message, status):
    return JsonResponse({"ok": False, "error": message}, status=status)


def _body(request):
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise RunError("Body must be a JSON object.", 400)
    if not isinstance(data, dict):
        raise RunError("Body must be a JSON object.", 400)
    return data


def _verify_signature(request, agent):
    supplied = request.META.get(SIGNATURE_HEADER, "")
    if not supplied:
        return
    try:
        secret = resolve(agent.webhook_secret_ref)
    except VaultError:
        raise RunError("The webhook signature could not be verified.", 401)
    expected = "sha256=" + hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied.strip()):
        raise RunError("Invalid webhook signature.", 401)


def agent_endpoint(view):
    @csrf_exempt
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            agent = authenticate_agent(request)
        except AgentAuthError as exc:
            return _error(str(exc), 401)
        try:
            _verify_signature(request, agent)
            return view(request, agent, *args, **kwargs)
        except RunError as exc:
            return _error(str(exc), exc.status)

    return wrapper


def _run_json(run):
    return {
        "id": str(run.pk),
        "workflow_id": str(run.workflow_id),
        "workflow": run.workflow.name,
        "operating_bible_version": run.operating_bible_version.version,
        "company_id": str(run.company_id) if run.company_id else None,
        "trigger": run.trigger,
        "status": run.status,
        "started_at": run.started_at.isoformat(),
        "ended_at": run.ended_at.isoformat() if run.ended_at else None,
    }


def _action_run_json(action_run):
    return {
        "id": str(action_run.pk),
        "action_id": str(action_run.action_id),
        "connector_id": str(action_run.connector_id) if action_run.connector_id else None,
        "idempotency_key": action_run.idempotency_key,
        "status": action_run.status,
        "decision": action_run.decision,
        "result": action_run.result,
        "errors": action_run.errors,
    }


def _own_run(agent, run_id):
    run = (
        WorkflowRun.objects.select_related("workflow", "operating_bible_version", "company")
        .filter(pk=run_id, agent=agent)
        .first()
    )
    if run is None:
        raise RunError("Run not found.", 404)
    return run


@require_GET
@agent_endpoint
def me(request, agent):
    version = agent.current_operating_bible_version
    return JsonResponse({
        "ok": True,
        "agent": {"id": str(agent.pk), "name": agent.name, "username": agent.user.get_username()},
        "operating_bible_version": version.version if version else None,
    })


@require_GET
@agent_endpoint
def bible(request, agent):
    version = agent.current_operating_bible_version
    if version is None:
        raise RunError("No Operating Bible version yet.", 404)
    return JsonResponse({"ok": True, "version": version.version, "document": version.document})


@require_GET
@agent_endpoint
def runs(request, agent):
    qs = agent.workflow_runs.select_related("workflow", "operating_bible_version").filter(ended_at__isnull=True)
    return JsonResponse({"ok": True, "runs": [_run_json(r) for r in qs[:100]]})


@require_POST
@agent_endpoint
def trigger_workflow(request, agent, workflow_id):
    workflow = Workflow.objects.filter(pk=workflow_id).first()
    if workflow is None:
        raise RunError("Workflow not found.", 404)
    data = _body(request)
    company = None
    if data.get("company_id"):
        company = Company.objects.filter(pk=data["company_id"]).first()
        if company is None or not AgentCompany.objects.filter(agent=agent, company=company).exists():
            raise RunError("The company is not assigned to the agent.", 403)
    workflow_input = data.get("input") or {}
    if not isinstance(workflow_input, dict):
        raise RunError("input must be a JSON object.", 400)
    run = trigger_workflow_by_webhook(agent, workflow, company=company, input=workflow_input)
    run = _own_run(agent, run.pk)
    return JsonResponse({"ok": True, "run": _run_json(run)}, status=201)


@require_POST
@agent_endpoint
def dispatch(request, agent, run_id, action_id):
    run = _own_run(agent, run_id)
    data = _body(request)
    key = request.META.get("HTTP_IDEMPOTENCY_KEY") or data.get("idempotency_key")
    action_run, created = dispatch_action(
        agent, run, action_id,
        idempotency_key=key,
        decision=data.get("decision"),
        result=data.get("result"),
        status=data.get("status"),
        context=data.get("context") if isinstance(data.get("context"), dict) else None,
        connector_id=data.get("connector_id"),
    )
    return JsonResponse({"ok": True, "action_run": _action_run_json(action_run)}, status=201 if created else 200)


@require_POST
@agent_endpoint
def complete_run(request, agent, run_id):
    run = _own_run(agent, run_id)
    status = _body(request).get("status") or "completed"
    if status not in ("completed", "failed", "cancelled"):
        raise RunError("status must be completed, failed or cancelled.", 400)
    run = finish_workflow_run(run, status)
    return JsonResponse({"ok": True, "run": _run_json(_own_run(agent, run.pk))})


@require_POST
@agent_endpoint
def trigger_connector(request, agent, connector_id):
    connector = Connector.objects.filter(pk=connector_id).first()
    if connector is None:
        raise RunError("Connector not found.", 404)
    data = _body(request)
    inputs = data.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise RunError("inputs must be a JSON object.", 400)
    key = request.META.get("HTTP_IDEMPOTENCY_KEY") or data.get("idempotency_key")
    status, result, error = trigger_connector_by_webhook(agent, connector, inputs, key)
    payload = {"ok": status == "succeeded", "status": status, "result": result}
    if error:
        payload["error"] = error
    return JsonResponse(payload, status=200 if status == "succeeded" else 502)


@require_POST
@agent_endpoint
def email_blank_slate(request, agent):
    """POST /api/agent/connectors/email-blank-slate/ : run the "Email Blank Slate" connector.

    Same bearer auth as the other agent endpoints, and the connector must be
    enabled on an action of a workflow assigned to the agent. The IMAP account
    comes from the agent's own service access (AgentServiceAccess.credential_ref,
    resolved from the vault); see email_blank_slate.select_grant.
    """
    from .email_blank_slate import CONNECTOR_NAME

    connector = Connector.objects.filter(name__iexact=CONNECTOR_NAME).first()
    if connector is None:
        raise RunError(f'No connector named "{CONNECTOR_NAME}" has been created.', 404)
    data = _body(request)
    inputs = data.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise RunError("inputs must be a JSON object.", 400)
    key = request.META.get("HTTP_IDEMPOTENCY_KEY") or data.get("idempotency_key")
    status, result, error = trigger_connector_by_webhook(agent, connector, inputs, key)
    payload = {"ok": status == "succeeded", "status": status, "result": result}
    if error:
        payload["error"] = error
    return JsonResponse(payload, status=200 if status == "succeeded" else 502)
