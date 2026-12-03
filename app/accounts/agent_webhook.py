"""Fire an outbound webhook so an agent knows to check the enquiries email."""
import json
import logging
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from django.utils import timezone

from .models import AgentWebhook
from .smtp_crypto import decrypt_password

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 5
EVENT = "enquiries.check"


def _allowed_url(url):
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _payload(application, test=False):
    body = {
        "event": EVENT,
        "message": "A new quote application was submitted. Check the enquiries email.",
        "test": test,
    }
    if application is not None:
        body["application_id"] = application.pk
        body["company"] = application.company
        body["applicant_email"] = application.email
    return body


def _record(result):
    AgentWebhook.objects.filter(pk=1).update(
        last_fired_at=timezone.now(),
        last_result=result[:200],
    )


def _post(url, secret, body):
    data = json.dumps(body).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "TorqueDigital-AgentWebhook/1",
    }
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    request = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            status = getattr(response, "status", None) or response.getcode()
        result = f"HTTP {status}"
    except HTTPError as exc:
        result = f"HTTP {exc.code}"
    except URLError as exc:
        reason = exc.reason
        if isinstance(reason, BaseException):
            reason = reason.__class__.__name__
        result = f"failed: {reason or 'URLError'}"
    except Exception as exc:
        result = f"failed: {exc.__class__.__name__}"
    logger.info("Agent webhook result: %s", result)
    try:
        _record(result)
    except Exception:
        logger.exception("Could not record agent webhook result")
    return result


def fire_agent_webhook(application=None, test=False):
    """POST to the configured agent webhook. Never raises to the caller."""
    try:
        config = AgentWebhook.load()
        if config is None or not config.enabled or not config.url:
            return None
        if not _allowed_url(config.url):
            logger.warning("Agent webhook URL is not http or https")
            _record("failed: URL must be http or https")
            return None
        secret = decrypt_password(config.secret_encrypted)
        body = _payload(application, test=test)
        return _post(config.url, secret, body)
    except Exception:
        logger.exception("Failed to start agent webhook")
        return None
