import logging
from email.mime.image import MIMEImage
from pathlib import Path

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string

from .models import ProjectApplication, SmtpConfig

logger = logging.getLogger(__name__)

MODULE_LABELS = dict(ProjectApplication.MODULE_CHOICES)


def _module_labels(modules):
    return ", ".join(MODULE_LABELS.get(key, key) for key in (modules or []))


def _admin_url(application):
    return (
        settings.SITE_URL.rstrip("/")
        + f"/admin/accounts/projectapplication/{application.pk}/change/"
    )


def _notify_bodies(application):
    size_label = application.get_company_size_display()
    modules = _module_labels(application.modules)
    admin_url = _admin_url(application)
    text = (
        f"A new quote application has been submitted.\n\n"
        f"Name: {application.name}\n"
        f"Email: {application.email}\n"
        f"Company: {application.company}\n"
        f"Website: {application.website or ''}\n"
        f"Google share link: {application.google_maps_url or ''}\n"
        f"Company size: {size_label}\n"
        f"Number of employees: {application.number_of_employees or ''}\n"
        f"Company turnover: {application.company_turnover}\n"
        f"Modules of interest: {modules}\n"
        f"Type of work:\n{application.type_of_work}\n\n"
        f"What they want to automate:\n{application.what_to_automate}\n\n"
        f"View in admin:\n{admin_url}\n"
    )
    html = render_to_string(
        "emails/application_notification.html",
        {
            "subject": "New quote application",
            "name": application.name,
            "email": application.email,
            "company": application.company,
            "website": application.website,
            "google_maps_url": application.google_maps_url,
            "company_size": size_label,
            "number_of_employees": application.number_of_employees,
            "company_turnover": application.company_turnover,
            "modules": modules,
            "type_of_work": application.type_of_work,
            "what_to_automate": application.what_to_automate,
            "admin_url": admin_url,
        },
    )
    return text, html


def _confirmation_bodies(application):
    text = (
        f"Hi {application.name},\n\n"
        "Thanks, we received your application, we'll review and come back "
        "with a tailored quote.\n\n"
        "What happens next:\n"
        "1. Application (done)\n"
        "2. Application Review - One of us will reach out to you shortly.\n"
        "3. 15min Discovery Call - Remote Video meet and greet\n"
        "4. Define Implementation Road Map\n"
        "5. Quote - Tailored Implementation Plan built around your workflows "
        "and scale\n\n"
        "Kind regards,\n"
        "Torque Digital\n"
    )
    html = render_to_string(
        "emails/application_confirmation.html",
        {
            "subject": "Thanks, we received your application",
            "name": application.name,
        },
    )
    return text, html


def _from_email():
    config = SmtpConfig.active()
    return (config.from_email if config and config.from_email else settings.DEFAULT_FROM_EMAIL)


def _notify_email():
    config = SmtpConfig.active()
    return (config.notify_email if config and config.notify_email else settings.APPLICATION_NOTIFY_EMAIL)


LOGO_CID = "torque-logo"
LOGO_PATH = Path(settings.BASE_DIR) / "static" / "img" / "torque-digital-logo-nav-crop.png"


def _attach_logo(message):
    if not LOGO_PATH.is_file():
        logger.warning("Torque Digital email logo missing at %s", LOGO_PATH)
        return
    image = MIMEImage(LOGO_PATH.read_bytes(), _subtype="png")
    image.add_header("Content-ID", f"<{LOGO_CID}>")
    image.add_header("Content-Disposition", "inline", filename="torque-digital-logo.png")
    message.attach(image)
    message.mixed_subtype = "related"


def _send_message(subject, text, html, to, reply_to=None):
    message = EmailMultiAlternatives(
        subject=subject,
        body=text,
        from_email=_from_email(),
        to=to,
        reply_to=reply_to or None,
    )
    message.attach_alternative(html, "text/html")
    _attach_logo(message)
    message.send()


def send_application_emails(application):
    """Notify Torque and confirm to the applicant. Never raise to the caller."""
    notify_to = [_notify_email()]
    size_label = application.get_company_size_display()
    notify_subject = f"New quote application: {application.company} ({size_label})"
    try:
        text, html = _notify_bodies(application)
        _send_message(
            notify_subject,
            text,
            html,
            notify_to,
            reply_to=[application.email],
        )
    except Exception:
        logger.exception(
            "Failed to send application notification email for application %s",
            application.pk,
        )
    try:
        text, html = _confirmation_bodies(application)
        _send_message(
            "Thanks, we received your application",
            text,
            html,
            [application.email],
        )
    except Exception:
        logger.exception(
            "Failed to send application confirmation email for application %s",
            application.pk,
        )
