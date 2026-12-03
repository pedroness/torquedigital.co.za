import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.utils.html import escape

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
        f"Company size: {size_label}\n"
        f"Modules of interest: {modules}\n"
        f"What they want to automate:\n{application.what_to_automate}\n\n"
        f"View in admin:\n{admin_url}\n"
    )
    html = (
        "<p>A new quote application has been submitted.</p>"
        "<p>"
        f"<strong>Name:</strong> {escape(application.name)}<br>"
        f"<strong>Email:</strong> {escape(application.email)}<br>"
        f"<strong>Company:</strong> {escape(application.company)}<br>"
        f"<strong>Company size:</strong> {escape(size_label)}<br>"
        f"<strong>Modules of interest:</strong> {escape(modules)}"
        "</p>"
        "<p><strong>What they want to automate:</strong><br>"
        f"{escape(application.what_to_automate).replace(chr(10), '<br>')}</p>"
        f'<p><a href="{escape(admin_url)}">View in admin</a></p>'
    )
    return text, html


def _confirmation_bodies(application):
    text = (
        f"Hi {application.name},\n\n"
        "Thanks, we received your application, we'll review and come back "
        "with a tailored quote.\n\n"
        "Kind regards,\n"
        "Torque Digital\n"
    )
    html = (
        f"<p>Hi {escape(application.name)},</p>"
        "<p>Thanks, we received your application, we'll review and come back "
        "with a tailored quote.</p>"
        "<p>Kind regards,<br>Torque Digital</p>"
    )
    return text, html


def _from_email():
    config = SmtpConfig.active()
    return (config.from_email if config and config.from_email else settings.DEFAULT_FROM_EMAIL)


def _notify_email():
    config = SmtpConfig.active()
    return (config.notify_email if config and config.notify_email else settings.APPLICATION_NOTIFY_EMAIL)


def _send_message(subject, text, html, to, reply_to=None):
    message = EmailMultiAlternatives(
        subject=subject,
        body=text,
        from_email=_from_email(),
        to=to,
        reply_to=reply_to or None,
    )
    message.attach_alternative(html, "text/html")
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
