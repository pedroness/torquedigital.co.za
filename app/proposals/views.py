import base64
import logging

from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_http_methods

from .models import SignedProposal
from .signing import SignError, johannesburg_today, signature_png

logger = logging.getLogger(__name__)
SESSION_KEY = "colleen_signed_id"


def _clean(value, limit):
    return " ".join((value or "").split())[:limit]


def _posted(data):
    return {
        "legal_name": _clean(data.get("legal_name"), 200),
        "registration_number": _clean(data.get("registration_number"), 100),
        "billing_email": _clean(data.get("billing_email"), 254),
        "signed_place": _clean(data.get("signed_place"), 200),
    }


def _page(request, *, error="", status=200, **extra):
    context = {
        "signed": False,
        "error": error,
        "legal_name": "",
        "registration_number": "",
        "billing_email": "",
        "signed_place": "",
        "signed_on": "",
        "signature_uri": "",
    }
    context.update(extra)
    return render(request, "proposals/colleen.html", context, status=status)


def _document_html(proposal, signature):
    signature_uri = "data:image/png;base64," + base64.b64encode(signature).decode("ascii")
    return render_to_string(
        "proposals/colleen.html",
        {
            "signed": True,
            "error": "",
            "legal_name": proposal.legal_name,
            "registration_number": proposal.registration_number,
            "billing_email": proposal.billing_email,
            "signed_place": proposal.signed_place,
            "signed_on": proposal.signed_on.strftime("%-d %B %Y"),
            "signature_uri": signature_uri,
        },
    )


def _notify(proposal):
    recipients = []
    notify = (getattr(settings, "APPLICATION_NOTIFY_EMAIL", "") or "").strip()
    if notify:
        recipients.append(notify)
    if proposal.billing_email and proposal.billing_email not in recipients:
        recipients.append(proposal.billing_email)
    if not recipients:
        return
    message = EmailMessage(
        subject=f"Signed proposal: {proposal.legal_name}",
        body=(
            f"{proposal.legal_name} signed the AI Business Operations proposal "
            f"on {proposal.signed_on:%d %B %Y}"
            + (f" at {proposal.signed_place}." if proposal.signed_place else ".")
            + "\n\nThe signed proposal is attached. Open it in a browser and print it to save a PDF."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=recipients,
    )
    filename = "Colleen-Alves-signed-proposal.html"
    message.attach(filename, proposal.document_html, "text/html")
    message.send()


@require_http_methods(["GET", "POST"])
def colleen(request):
    if request.method == "GET":
        return _page(request)
    posted = _posted(request.POST)
    try:
        validate_email(posted["billing_email"])
    except ValidationError:
        return _page(request, error="Enter a valid billing email.", status=400, **posted)
    if not posted["legal_name"]:
        return _page(request, error="Enter the contracting entity or full legal name.", status=400, **posted)
    try:
        signature = signature_png(request.POST.get("signature", ""))
    except SignError as exc:
        return _page(request, error=exc.message, status=400, **posted)

    proposal = SignedProposal(
        legal_name=posted["legal_name"],
        registration_number=posted["registration_number"],
        billing_email=posted["billing_email"],
        signed_place=posted["signed_place"],
        signed_on=johannesburg_today(),
        signature_png=signature,
        document_html="",
    )
    proposal.document_html = _document_html(proposal, signature)
    proposal.save()
    try:
        _notify(proposal)
    except Exception:
        logger.exception("Could not email the signed proposal %s", proposal.pk)
    request.session[SESSION_KEY] = proposal.pk
    return redirect("colleen_signed")


def _signed(request):
    proposal_id = request.session.get(SESSION_KEY)
    if not proposal_id:
        return None
    return SignedProposal.objects.filter(pk=proposal_id).first()


@require_http_methods(["GET"])
def colleen_signed(request):
    proposal = _signed(request)
    if proposal is None:
        return redirect("colleen")
    if request.GET.get("download") == "1":
        response = HttpResponse(proposal.document_html, content_type="text/html; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="Colleen-Alves-signed-proposal.html"'
        return response
    return render(
        request,
        "proposals/signed.html",
        {"download_name": "Colleen-Alves-signed-proposal.html"},
    )
