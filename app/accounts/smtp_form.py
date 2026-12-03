"""Browser form for saving the SMTP settings, protected by the webhook token.

Same effect as POST /api/config/smtp/ (same validation, same encrypted storage),
but as an HTML form so a browser password manager / vault can fill the SMTP
password into it. Access control is the shared SMTP_CONFIG_WEBHOOK_TOKEN, sent
in the POST body (never the URL) and checked in constant time. Neither the
token nor the SMTP password is ever rendered back or logged.
"""
import hmac
import logging
import os

from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import SmtpConfig
from .smtp_crypto import EncryptionUnavailable, encrypt_password
from .smtp_webhook import TOKEN_ENV, _apply, _smtp_test

logger = logging.getLogger(__name__)

SOURCE = "web form"

DEFAULTS = {
    "host": "smtp.torquedigital.co.za",
    "port": "465",
    "username": "enquiries@torquedigital.co.za",
    "use_ssl": True,
    "use_tls": False,
    "from_email": "Torque Digital <enquiries@torquedigital.co.za>",
    "notify_email": "enquiries@torquedigital.co.za",
    "timeout": "10",
}
TEXT_FIELDS = ("host", "port", "username", "from_email", "notify_email", "timeout")


def _token_ok(supplied):
    expected = os.environ.get(TOKEN_ENV, "")
    supplied = (supplied or "").strip()
    if not expected or not supplied:
        return False
    return hmac.compare_digest(supplied.encode(), expected.encode())


def _page(request, status, values, **context):
    context.setdefault("enabled", bool(os.environ.get(TOKEN_ENV, "")))
    context["values"] = values
    context["nav_section"] = ""
    response = render(request, "smtp_config.html", context, status=status)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def smtp_config_form(request):
    # Only generic defaults are shown: saved settings are never revealed without the token.
    if request.method != "POST":
        return _page(request, 200, dict(DEFAULTS))

    values = {k: request.POST.get(k, "").strip() for k in TEXT_FIELDS}
    values["use_ssl"] = request.POST.get("use_ssl") == "on"
    values["use_tls"] = request.POST.get("use_tls") == "on"
    values["test"] = request.POST.get("test") == "on"

    if not os.environ.get(TOKEN_ENV, ""):
        return _page(request, 503, values)
    if not _token_ok(request.POST.get("webhook_token")):
        return _page(request, 401, values, token_error=True)

    payload = {k: values[k] for k in TEXT_FIELDS}
    payload["use_ssl"] = values["use_ssl"]
    payload["use_tls"] = values["use_tls"]
    password = request.POST.get("password", "")
    if password:
        payload["password"] = password

    config = SmtpConfig.load()
    working = config or SmtpConfig()
    errors, updates = _apply(payload, working)
    if errors:
        return _page(request, 400, values, errors=errors)

    for key, value in updates.items():
        setattr(working, key, value)
    if password:
        try:
            working.password_encrypted = encrypt_password(password)
        except EncryptionUnavailable as exc:
            return _page(request, 503, values, general_error=str(exc))
    working.updated_by_source = SOURCE
    working.save()
    logger.info("SMTP configuration updated via web form (password %s)", "changed" if password else "unchanged")

    context = {"saved": True, "password_set": working.password_set}
    if values["test"]:
        context["smtp_test"] = _smtp_test(working)
        context["smtp_test_ok"] = context["smtp_test"] == "ok"
    # Fresh blank form after saving; the password and token are not carried over.
    return _page(request, 200, dict(values, test=False), **context)
