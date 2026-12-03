from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.generic import TemplateView

from accounts.captcha import issue_captcha, refresh_captcha_on_form
from accounts.agent_webhook import fire_agent_webhook
from accounts.emails import send_application_emails
from accounts.forms import ProjectApplicationForm


BOARD_PAGES = {
    "rollouts": {
        "page_title": "Rollouts",
        "columns": [
            {
                "title": "To do",
                "cards": [
                    {"title": "Google account setup", "tag": "#61bd4f"},
                    {"title": "Agent profile", "tag": "#f2d600"},
                ],
            },
            {
                "title": "In progress",
                "cards": [
                    {"title": "Company details (2 of 3)", "tag": "#ff9f1a"},
                ],
            },
            {
                "title": "Done",
                "cards": [
                    {"title": "Rollout created · RO-2026-001", "tag": "#c377e0"},
                ],
            },
        ],
    },
    "agents": {
        "page_title": "Agents",
        "columns": [
            {
                "title": "To do",
                "cards": [
                    {"title": "Invite Maya Naidoo", "tag": "#61bd4f"},
                    {"title": "Set working hours", "tag": "#f2d600"},
                ],
            },
            {
                "title": "In progress",
                "cards": [
                    {"title": "Connect GitHub account", "tag": "#ff9f1a"},
                ],
            },
            {
                "title": "Done",
                "cards": [
                    {"title": "Agent workspace created", "tag": "#c377e0"},
                ],
            },
        ],
    },
    "companies": {
        "page_title": "Companies",
        "columns": [
            {
                "title": "To do",
                "cards": [
                    {"title": "Add Urban Legend Makers", "tag": "#61bd4f"},
                ],
            },
            {
                "title": "In progress",
                "cards": [
                    {"title": "Torque Digital company profile", "tag": "#ff9f1a"},
                ],
            },
            {
                "title": "Done",
                "cards": [
                    {"title": "Holding company record created", "tag": "#c377e0"},
                ],
            },
        ],
    },
}


def home(request):
    if request.user.is_authenticated:
        return redirect("rollouts")
    thanks = request.session.pop("application_thanks", False)
    if request.method == "POST":
        form = ProjectApplicationForm(request.POST, request=request)
        if form.is_valid():
            application = form.save()
            send_application_emails(application)
            fire_agent_webhook(application)
            request.session["application_thanks"] = True
            return redirect("/#apply")
        refresh_captcha_on_form(form, request)
    else:
        issue_captcha(request)
        form = ProjectApplicationForm(request=request)
    return render(
        request,
        "home.html",
        {
            "nav_section": "home",
            "form": form,
            "application_thanks": thanks,
        },
    )


@login_required
def board_page(request, section):
    page = BOARD_PAGES[section]
    return render(
        request,
        "board.html",
        {
            "page_title": page["page_title"],
            "columns": page["columns"],
            "nav_section": section,
        },
    )


class PublicPageView(TemplateView):
    extra_context = {"public_page": True}
