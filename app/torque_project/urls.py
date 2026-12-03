from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import path, reverse_lazy

from accounts import smtp_form, smtp_webhook
from accounts import views as accounts_views

from . import views

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/config/smtp/", smtp_webhook.smtp_config, name="smtp_config_webhook"),
    path("config/smtp/", smtp_form.smtp_config_form, name="smtp_config_form"),
    path("", views.home, name="home"),
    path("privacy/", views.PublicPageView.as_view(template_name="privacy.html"), name="privacy"),
    path("terms/", views.PublicPageView.as_view(template_name="terms.html"), name="terms"),
    path("contact/", views.PublicPageView.as_view(template_name="contact.html"), name="contact"),
    path("rollouts/", views.board_page, {"section": "rollouts"}, name="rollouts"),
    path("agents/", views.board_page, {"section": "agents"}, name="agents"),
    path("companies/", views.board_page, {"section": "companies"}, name="companies"),
    path("profile/", accounts_views.profile, name="profile"),
    path("clients/", accounts_views.clients_list, name="clients_list"),
    path("clients/<int:pk>/", accounts_views.clients_detail, name="clients_detail"),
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
