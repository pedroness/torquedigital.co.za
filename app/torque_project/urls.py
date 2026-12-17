from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import path, reverse_lazy

from accounts import smtp_form, smtp_webhook
from accounts import agent_api, console_views
from accounts import views as accounts_views

from proposals import views as proposal_views

from . import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("proposals/colleen/", proposal_views.colleen, name="colleen"),
    path("proposals/colleen/signed/", proposal_views.colleen_signed, name="colleen_signed"),
    path("proposals/", proposal_views.proposals_list, name="proposals"),
    path("proposals/<int:pk>/pdf/", proposal_views.proposals_pdf, name="proposals_pdf"),
    path("api/config/smtp/", smtp_webhook.smtp_config, name="smtp_config_webhook"),
    path("config/smtp/", smtp_form.smtp_config_form, name="smtp_config_form"),
    path("", views.home, name="home"),
    path("privacy/", views.PublicPageView.as_view(template_name="privacy.html"), name="privacy"),
    path("terms/", views.PublicPageView.as_view(template_name="terms.html"), name="terms"),
    path("contact/", views.PublicPageView.as_view(template_name="contact.html"), name="contact"),
    path("rollouts/", console_views.rollouts_list, name="rollouts"),
    path("rollouts/new/", console_views.rollouts_create, name="rollouts_create"),
    path("rollouts/<uuid:pk>/", console_views.rollouts_detail, name="rollouts_detail"),
    path(
        "rollouts/<uuid:pk>/save-template/",
        console_views.rollouts_save_template,
        name="rollouts_save_template",
    ),
    path(
        "rollouts/templates/<uuid:pk>/",
        console_views.rollout_templates_detail,
        name="rollout_templates_detail",
    ),
    path(
        "rollouts/templates/<uuid:pk>/use/",
        console_views.rollout_templates_use,
        name="rollout_templates_use",
    ),
    path(
        "rollouts/templates/<uuid:pk>/delete/",
        console_views.rollout_templates_delete,
        name="rollout_templates_delete",
    ),
    path("agents/", console_views.agents_list, name="agents"),
    path("agents/new/", console_views.agents_create, name="agents_create"),
    path("agents/<uuid:pk>/", console_views.agents_detail, name="agents_detail"),
    path("agents/<uuid:pk>/edit/", console_views.agents_edit, name="agents_edit"),
    path("agents/<uuid:pk>/onboard/", console_views.agents_onboard, name="agents_onboard"),
    path("agents/<uuid:pk>/bible/<int:version>/", console_views.agents_bible, name="agents_bible"),
    path("agents/<uuid:pk>/access/new/", console_views.agents_access, name="agents_access_create"),
    path("agents/<uuid:pk>/access/<uuid:access_pk>/", console_views.agents_access, name="agents_access_edit"),
    path(
        "agents/<uuid:pk>/access/<uuid:access_pk>/delete/",
        console_views.agents_access_delete,
        name="agents_access_delete",
    ),
    path(
        "agents/<uuid:pk>/credentials/new/",
        console_views.agents_credential_create,
        name="agents_credential_create",
    ),
    path(
        "agents/<uuid:pk>/credentials/<uuid:credential_pk>/revoke/",
        console_views.agents_credential_revoke,
        name="agents_credential_revoke",
    ),
    path("agents/types/new/", console_views.agent_types_edit, name="agent_types_create"),
    path("agents/types/<uuid:pk>/", console_views.agent_types_edit, name="agent_types_edit"),
    path("agents/connectors/new/", console_views.connectors_edit, name="connectors_create"),
    path("agents/connectors/<uuid:pk>/", console_views.connectors_edit, name="connectors_edit"),
    path("api/agent/me/", agent_api.me, name="agent_api_me"),
    path("api/agent/bible/", agent_api.bible, name="agent_api_bible"),
    path("api/agent/runs/", agent_api.runs, name="agent_api_runs"),
    path(
        "api/agent/workflows/<uuid:workflow_id>/trigger/",
        agent_api.trigger_workflow,
        name="agent_api_trigger_workflow",
    ),
    path(
        "api/agent/runs/<uuid:run_id>/actions/<uuid:action_id>/",
        agent_api.dispatch,
        name="agent_api_dispatch",
    ),
    path("api/agent/runs/<uuid:run_id>/complete/", agent_api.complete_run, name="agent_api_complete_run"),
    path(
        "api/agent/connectors/email-blank-slate/",
        agent_api.email_blank_slate,
        name="agent_api_email_blank_slate",
    ),
    path(
        "api/agent/connectors/<uuid:connector_id>/trigger/",
        agent_api.trigger_connector,
        name="agent_api_trigger_connector",
    ),
    path("agents/workflows/new/", console_views.workflows_create, name="workflows_create"),
    path("agents/workflows/<uuid:pk>/", console_views.workflows_detail, name="workflows_detail"),
    path(
        "agents/workflows/<uuid:pk>/actions/new/",
        console_views.workflow_action_edit,
        name="workflow_action_create",
    ),
    path(
        "agents/workflows/<uuid:pk>/actions/<uuid:action_pk>/",
        console_views.workflow_action_edit,
        name="workflow_action_edit",
    ),
    path(
        "agents/workflows/<uuid:pk>/actions/<uuid:action_pk>/delete/",
        console_views.workflow_action_delete,
        name="workflow_action_delete",
    ),
    path("enquiries/", console_views.enquiries_list, name="enquiries"),
    path("enquiries/<int:pk>/lookup/", console_views.enquiries_lookup, name="enquiries_lookup"),
    path("enquiries/<int:pk>/roll-out/", console_views.enquiries_roll_out, name="enquiries_roll_out"),
    path("enquiries/<int:pk>/status/", console_views.enquiries_status, name="enquiries_status"),
    path("enquiries/<int:pk>/delete/", console_views.enquiries_delete, name="enquiries_delete"),
    path("companies/", console_views.companies_list, name="companies"),
    path("companies/new/", console_views.companies_create, name="companies_create"),
    path("companies/<uuid:pk>/", console_views.companies_detail, name="companies_detail"),
    path("profile/", accounts_views.profile, name="profile"),
    path("clients/", accounts_views.clients_list, name="clients_list"),
    path("clients/<int:pk>/", accounts_views.clients_detail, name="clients_detail"),
    path("clients/<int:pk>/companies/add/", accounts_views.clients_company_add, name="clients_company_add"),
    path("clients/<int:pk>/companies/owners/", accounts_views.clients_company_owners, name="clients_company_owners"),
    path(
        "clients/<int:pk>/companies/<int:link_pk>/remove/",
        accounts_views.clients_company_remove,
        name="clients_company_remove",
    ),
    path("users/", accounts_views.users_list, name="users_list"),
    path("users/new/", accounts_views.users_create, name="users_create"),
    path("users/<int:pk>/", accounts_views.users_edit, name="users_edit"),
    path("signup/", accounts_views.signup, name="signup"),
    path("login/", accounts_views.CaptchaLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path(
        "password-reset/",
        accounts_views.CaptchaPasswordResetView.as_view(),
        name="password_reset",
    ),
    path(
        "password-reset/done/",
        auth_views.PasswordResetDoneView.as_view(
            template_name="registration/password_reset_done.html",
            extra_context={"nav_section": "login"},
        ),
        name="password_reset_done",
    ),
    path(
        "password-reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(
            template_name="registration/password_reset_confirm.html",
            success_url=reverse_lazy("password_reset_complete"),
            extra_context={"nav_section": "login"},
        ),
        name="password_reset_confirm",
    ),
    path(
        "password-reset/complete/",
        auth_views.PasswordResetCompleteView.as_view(
            template_name="registration/password_reset_complete.html",
            extra_context={"nav_section": "login"},
        ),
        name="password_reset_complete",
    ),
    path(
        "password-change/",
        auth_views.PasswordChangeView.as_view(
            template_name="registration/password_change_form.html",
            success_url=reverse_lazy("password_change_done"),
            extra_context={"nav_section": "profile"},
        ),
        name="password_change",
    ),
    path(
        "password-change/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="registration/password_change_done.html",
            extra_context={"nav_section": "profile"},
        ),
        name="password_change_done",
    ),
]

if settings.DEBUG:
    urlpatterns += staticfiles_urlpatterns()
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
