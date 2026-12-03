import hmac
import json
import logging
import os
from email.utils import parseaddr

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from .mail_backend import DbSmtpEmailBackend
from .models import SmtpConfig
from .smtp_crypto import EncryptionUnavailable, decrypt_password, encrypt_password

logger = logging.getLogger(__name__)

TOKEN_ENV = "SMTP_CONFIG_WEBHOOK_TOKEN"
SOURCE = "webhook"
ALLOWED_FIELDS = {
    "host", "port", "username", "password", "use_tls", "use_ssl",
    "from_email", "notify_email", "timeout", "test",
}


def _error(message, status, **extra):
    return JsonResponse({"ok": False, "error": message, **extra}, status=status)


def _authorized(request):
    expected = os.environ.get(TOKEN_ENV, "")
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, supplied = header.partition(" ")
    if scheme.lower() != "bearer" or not supplied.strip():
        return False
    return hmac.compare_digest(supplied.strip().encode(), expected.encode())


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "0", "false", "no"):
        return value.strip().lower() in ("1", "true", "yes")
    raise ValueError


def _as_int(value, low, high):
    if isinstance(value, bool):
        raise ValueError
    if isinstance(value, str):
        value = value.strip()
        if not value.lstrip("-").isdigit():
            raise ValueError
    number = int(value)
    if not low <= number <= high:
        raise ValueError
    return number


def _valid_address(value):
    """Accept 'a@b.com' or 'Name <a@b.com>'."""
    address = parseaddr(value)[1]
    if not address or "\n" in value or "\r" in value:
        return False
    try:
        validate_email(address)
    except ValidationError:
        return False
    return True


def _serialize(config):
    return {
        "host": config.host,
        "port": config.port,
        "username": config.username,
        "use_tls": config.use_tls,
        "use_ssl": config.use_ssl,
        "from_email": config.from_email,
        "notify_email": config.notify_email,
        "timeout": config.timeout,
        "password_set": config.password_set,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }


def _empty_state():
    return {
        "host": "", "port": 587, "username": "", "use_tls": True, "use_ssl": False,
        "from_email": "", "notify_email": "", "timeout": 10,
        "password_set": False, "updated_at": None,
    }


def _smtp_test(config):
    password = decrypt_password(config.password_encrypted)
    connection = DbSmtpEmailBackend(fail_silently=False)
    try:
        connection.open()
        return "ok"
    except Exception as exc:  # report class and message, never secrets
        message = str(exc)
        if password:
            message = message.replace(password, "***")
        return f"{exc.__class__.__name__}: {message[:200]}"
    finally:
        try:
            connection.close()
        except Exception:
            pass


def _apply(payload, config):
    """Validate payload; return (errors, updates). Never include input values in errors."""
    errors = {}
    updates = {}

    if "host" in payload:
        host = payload["host"]
        if not isinstance(host, str) or not host.strip() or len(host) > 255 or any(c.isspace() for c in host.strip()):
            errors["host"] = "must be a non-empty hostname"
        else:
            updates["host"] = host.strip()
    if "port" in payload:
        try:
            updates["port"] = _as_int(payload["port"], 1, 65535)
        except (ValueError, TypeError):
            errors["port"] = "must be an integer from 1 to 65535"
    if "timeout" in payload:
        try:
            updates["timeout"] = _as_int(payload["timeout"], 1, 120)
        except (ValueError, TypeError):
            errors["timeout"] = "must be an integer from 1 to 120"
    if "username" in payload:
        username = payload["username"]
        if not isinstance(username, str) or len(username) > 255:
            errors["username"] = "must be a string"
        else:
            updates["username"] = username.strip()
    for key in ("use_tls", "use_ssl"):
        if key in payload:
            try:
                updates[key] = _as_bool(payload[key])
            except (ValueError, TypeError):
                errors[key] = "must be true or false"
    if "from_email" in payload:
        value = payload["from_email"]
        if not isinstance(value, str) or (value.strip() and not _valid_address(value.strip())):
            errors["from_email"] = "must be an email address or 'Name <address>'"
        else:
            updates["from_email"] = value.strip()
    if "notify_email" in payload:
        value = payload["notify_email"]
        if not isinstance(value, str) or (value.strip() and (not _valid_address(value.strip()) or "<" in value)):
            errors["notify_email"] = "must be an email address"
        else:
            updates["notify_email"] = value.strip()
    if "password" in payload and payload["password"] is not None and not isinstance(payload["password"], str):
        errors["password"] = "must be a string"

    # Making SSL true without an explicit TLS value switches TLS off, and vice versa.
    if updates.get("use_ssl") and "use_tls" not in updates:
        updates["use_tls"] = False
    if updates.get("use_tls") and "use_ssl" not in updates:
        updates["use_ssl"] = False
    final_tls = updates.get("use_tls", config.use_tls)
    final_ssl = updates.get("use_ssl", config.use_ssl)
    if final_tls and final_ssl:
        errors["use_tls"] = "use_tls and use_ssl cannot both be true"
    if not updates.get("host", config.host):
        errors.setdefault("host", "required")
    return errors, updates


@csrf_exempt
def smtp_config(request):
    if not os.environ.get(TOKEN_ENV, ""):
        return _error("webhook disabled", 503)
    if not _authorized(request):
        response = _error("unauthorized", 401)
        response["WWW-Authenticate"] = "Bearer"
        return response
    if request.method not in ("GET", "POST"):
        response = _error("method not allowed", 405)
        response["Allow"] = "GET, POST"
        return response

    config = SmtpConfig.load()

    if request.method == "GET":
        body = _serialize(config) if config else _empty_state()
        return JsonResponse({"ok": True, "configured": bool(config and config.host), **body})

    try:
        payload = json.loads(request.body.decode("utf-8") or "null")
    except (ValueError, UnicodeDecodeError):
        return _error("body must be valid JSON", 400)
    if not isinstance(payload, dict):
        return _error("body must be a JSON object", 400)
    unknown = sorted(set(payload) - ALLOWED_FIELDS)
    if unknown:
        return _error("unknown fields", 400, fields=unknown)

    working = config or SmtpConfig()
    errors, updates = _apply(payload, working)
    if errors:
        return _error("validation failed", 400, errors=errors)

    for key, value in updates.items():
        setattr(working, key, value)
    password = payload.get("password")
    if password is not None:
        try:
            working.password_encrypted = encrypt_password(password)
        except EncryptionUnavailable as exc:
            return _error(str(exc), 503)
    working.updated_by_source = SOURCE
    working.save()
    logger.info("SMTP configuration updated via webhook (fields: %s)", ", ".join(sorted(k for k in payload if k != "test")))

    result = {"ok": True, **_serialize(working)}
    if payload.get("test") is True:
        result["smtp_test"] = _smtp_test(working)
    return JsonResponse(result)
