from django import forms
from django.contrib import admin

from .models import AgentWebhook, ClientProfile, ProjectApplication, SmtpConfig
from .smtp_crypto import EncryptionUnavailable, encrypt_password
from .agent_webhook import fire_agent_webhook
from .smtp_webhook import _apply


class SmtpConfigAdminForm(forms.ModelForm):
    password = forms.CharField(
        label="SMTP password",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Leave blank to keep the password already saved.",
    )

    class Meta:
        model = SmtpConfig
        fields = (
            "host",
            "port",
            "username",
            "use_ssl",
            "use_tls",
            "from_email",
            "notify_email",
            "timeout",
        )

    def clean(self):
        cleaned = super().clean()
        payload = {
            key: cleaned[key]
            for key in (
                "host",
                "port",
                "username",
                "use_ssl",
                "use_tls",
                "from_email",
                "notify_email",
                "timeout",
            )
            if key in cleaned
        }
        errors, _updates = _apply(payload, self.instance)
        for field, message in errors.items():
            if field in self.fields:
                self.add_error(field, message)
            else:
                self.add_error(None, message)
        if cleaned.get("password"):
            try:
                encrypt_password(cleaned["password"])
            except EncryptionUnavailable as exc:
                self.add_error("password", str(exc))
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        password = self.cleaned_data.get("password") or ""
        if password:
            obj.password_encrypted = encrypt_password(password)
        obj.updated_by_source = "django admin"
        if commit:
            obj.save()
        return obj


@admin.register(ClientProfile)
class ClientProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "company", "phone", "created")
    search_fields = ("name", "company", "phone", "user__username")
    list_filter = ("created",)
    raw_id_fields = ("user",)
    readonly_fields = ("created",)


@admin.register(ProjectApplication)
class ProjectApplicationAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "company", "company_size", "number_of_employees", "company_turnover", "created_at")
    search_fields = ("name", "email", "company", "type_of_work", "what_to_automate")
    list_filter = ("company_size", "created_at")
    readonly_fields = ("created_at",)


@admin.register(SmtpConfig)
class SmtpConfigAdmin(admin.ModelAdmin):
    """One SMTP configuration. Administrators can add it here, or on /config/smtp/."""

    form = SmtpConfigAdminForm
    fields = (
        "host",
        "port",
        "username",
        "password",
        "password_status",
        "use_ssl",
        "use_tls",
        "from_email",
        "notify_email",
        "timeout",
        "updated_at",
        "updated_by_source",
    )
    readonly_fields = ("password_status", "updated_at", "updated_by_source")
    list_display = ("host", "port", "username", "password_status", "updated_at")

    @admin.display(description="Password")
    def password_status(self, obj):
        return "set" if obj.password_set else "not set"

    def get_fields(self, request, obj=None):
        fields = list(super().get_fields(request, obj))
        if obj is None:
            fields = [name for name in fields if name != "password_status"]
        return fields

    def has_add_permission(self, request):
        if not super().has_add_permission(request):
            return False
        return not SmtpConfig.objects.exists()


class AgentWebhookAdminForm(forms.ModelForm):
    secret = forms.CharField(
        label="Webhook secret",
        required=False,
        widget=forms.PasswordInput(render_value=False),
        help_text="Optional. Sent as Authorization: Bearer. Leave blank to keep the secret already saved.",
    )
    send_test = forms.BooleanField(
        label="Send a test webhook after saving",
        required=False,
        help_text="Posts a test event to the URL so you can confirm the agent receives it.",
    )

    class Meta:
        model = AgentWebhook
        fields = ("url", "enabled")

    def clean_url(self):
        url = (self.cleaned_data.get("url") or "").strip()
        if url and not url.lower().startswith(("http://", "https://")):
            raise forms.ValidationError("Enter an http or https URL.")
        return url

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("secret"):
            try:
                encrypt_password(cleaned["secret"])
            except EncryptionUnavailable as exc:
                self.add_error("secret", str(exc))
        return cleaned

    def save(self, commit=True):
        obj = super().save(commit=False)
        secret = self.cleaned_data.get("secret") or ""
        if secret:
            obj.secret_encrypted = encrypt_password(secret)
        if commit:
            obj.save()
        return obj


@admin.register(AgentWebhook)
class AgentWebhookAdmin(admin.ModelAdmin):
    """One outbound webhook. Fired when a quote application is submitted."""

    form = AgentWebhookAdminForm
    fields = (
        "url",
        "secret",
        "secret_status",
        "enabled",
        "send_test",
        "last_fired_at",
        "last_result",
        "updated_at",
    )
    readonly_fields = ("secret_status", "last_fired_at", "last_result", "updated_at")
    list_display = ("url", "enabled", "secret_status", "last_fired_at", "last_result")

    @admin.display(description="Secret")
    def secret_status(self, obj):
        return "set" if obj.secret_set else "not set"

    def get_fields(self, request, obj=None):
        fields = list(super().get_fields(request, obj))
        if obj is None:
            fields = [name for name in fields if name != "secret_status"]
        return fields

    def has_add_permission(self, request):
        if not super().has_add_permission(request):
            return False
        return not AgentWebhook.objects.exists()

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.cleaned_data.get("send_test"):
            fire_agent_webhook(test=True)
            self.message_user(request, "Test webhook sent.")
