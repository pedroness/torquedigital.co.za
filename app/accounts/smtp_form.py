"""Browser form for saving the SMTP settings, gated by an admin username and password.

Same effect as POST /api/config/smtp/ (same validation, same encrypted storage),
but as an HTML form so a browser password manager / vault can fill the admin
login and the SMTP password into the page. The admin username and password are
posted in the form body (never the URL) and checked with Django's authenticate.
Only an administrator account is accepted. The JSON webhook keeps its own bearer
token. Neither the admin password nor the SMTP password is rendered back or logged.
"""
import logging

from django.contrib.auth import authenticate
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import SmtpConfig
from .permissions import is_admin_user
from .smtp_crypto import EncryptionUnavailable, encrypt_password
from .smtp_webhook import _apply, _smtp_test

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


def _admin_ok(request):
    username = (request.POST.get("admin_username") or "").strip()
    password = request.POST.get("admin_password") or ""
    if not username or not password:
        return False
    user = authenticate(request, username=username, password=password)
    return user is not None and is_admin_user(user)


def _page(request, status, values, **context):
    context["values"] = values
    context["nav_section"] = ""
    response = render(request, "smtp_config.html", context, status=status)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
@require_http_methods(["GET", "HEAD", "POST"])
def smtp_config_form(request):
    # The page is reachable, but saved settings are not shown until a save succeeds.
    if request.method != "POST":
        return _page(request, 200, dict(DEFAULTS))

    values = {k: request.POST.get(k, "").strip() for k in TEXT_FIELDS}
    values["use_ssl"] = request.POST.get("use_ssl") == "on"
    values["use_tls"] = request.POST.get("use_tls") == "on"
    values["test"] = request.POST.get("test") == "on"

    if not _admin_ok(request):
        return _page(request, 401, values, auth_error=True)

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
    return _page(request, 200, dict(values, test=False), **context)
