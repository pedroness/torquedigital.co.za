from django.shortcuts import redirect, render
from django.views.generic import TemplateView

from accounts.captcha import issue_captcha, refresh_captcha_on_form
from accounts.agent_webhook import fire_agent_webhook
from accounts.emails import send_application_emails
from accounts.enquiry_lookup import start_lookup
from accounts.forms import ProjectApplicationForm
from accounts.permissions import signed_in_home


def home(request):
    if request.user.is_authenticated:
        return redirect(signed_in_home(request.user))
    thanks = request.session.pop("application_thanks", False)
    if request.method == "POST":
        form = ProjectApplicationForm(request.POST, request=request)
        if form.is_valid():
            application = form.save()
            # Website / Google share link lookup; background, never blocks or fails the enquiry.
            start_lookup(application)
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


class PublicPageView(TemplateView):
    extra_context = {"public_page": True}
