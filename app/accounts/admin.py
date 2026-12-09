from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.contrib.auth.models import User

from .models import AgentWebhook, ClientCompany, ClientProfile, ProjectApplication, SmtpConfig
from .permissions import is_admin_user, is_agent_user, is_rollout_user, set_administrator, set_rollout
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


class ClientCompanyInline(admin.TabularInline):
    model = ClientCompany
    extra = 0


@admin.register(ClientProfile)
class ClientProfileAdmin(admin.ModelAdmin):
    inlines = (ClientCompanyInline,)
    list_display = ("name", "user", "company", "phone", "created")
    search_fields = ("name", "company", "phone", "user__username")
    list_filter = ("created",)
    raw_id_fields = ("user",)
    readonly_fields = ("created",)


@admin.register(ProjectApplication)
class ProjectApplicationAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "company", "company_size", "turnover_display", "created_at")
    search_fields = ("name", "email", "company", "type_of_work", "what_to_automate")
    list_filter = ("company_size", "created_at")
    readonly_fields = ("created_at",)

    @admin.display(description="Company turnover", ordering="company_turnover")
    def turnover_display(self, obj):
        return obj.get_company_turnover_display() or "—"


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

class RoleAssignmentMixin:
    """Administrator and Rollout checkboxes for the Django admin user forms."""

    is_administrator = forms.BooleanField(
        required=False,
        label="Administrator",
        help_text="Administrators can manage users and change SMTP settings.",
    )
    is_rollout = forms.BooleanField(
        required=False,
        label="Rollout",
        help_text="Users with the rollout role are listed under Clients.",
    )

    def __init__(self, *args, **kwargs):
        self.actor = kwargs.pop("actor", None)
        super().__init__(*args, **kwargs)
        if self.instance is not None and self.instance.pk:
            self.fields["is_administrator"].initial = is_admin_user(self.instance)
            self.fields["is_rollout"].initial = is_rollout_user(self.instance)
        if self._editing_self():
            self.fields["is_administrator"].disabled = True
            self.fields["is_administrator"].help_text = (
                "You cannot remove your own administrator access."
            )

    def _editing_self(self):
        return (
            self.actor is not None
            and self.instance is not None
            and self.instance.pk is not None
            and self.actor.pk == self.instance.pk
        )

    def clean(self):
        cleaned = super().clean()
        if self._editing_self() and not cleaned.get("is_administrator", True):
            self.add_error(
                "is_administrator",
                "You cannot remove your own administrator access.",
            )
        return cleaned


class RoleUserChangeForm(RoleAssignmentMixin, UserChangeForm):
    is_administrator = forms.BooleanField(
        required=False,
        label="Administrator",
        help_text="Administrators can manage users and change SMTP settings.",
    )
    is_rollout = forms.BooleanField(
        required=False,
        label="Rollout",
        help_text="Users with the rollout role are listed under Clients.",
    )


class RoleUserCreationForm(RoleAssignmentMixin, UserCreationForm):
    is_administrator = forms.BooleanField(
        required=False,
        label="Administrator",
        help_text="Administrators can manage users and change SMTP settings.",
    )
    is_rollout = forms.BooleanField(
        required=False,
        label="Rollout",
        help_text="Users with the rollout role are listed under Clients.",
    )


class RoleUserAdmin(DjangoUserAdmin):
    """Django admin user page, with Administrator and Rollout role checkboxes."""

    form = RoleUserChangeForm
    add_form = RoleUserCreationForm
    list_display = ("username", "email", "first_name", "last_name", "roles")
    readonly_fields = ("is_staff", "is_superuser")
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "email")}),
        ("Roles", {"fields": ("is_administrator", "is_rollout")}),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "user_permissions",
                ),
                "description": (
                    "Staff and superuser are set by the Administrator role above."
                ),
            },
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "password1",
                    "password2",
                    "is_administrator",
                    "is_rollout",
                ),
            },
        ),
    )

    @admin.display(description="Roles")
    def roles(self, obj):
        labels = []
        if is_admin_user(obj):
            labels.append("Administrator")
        if is_rollout_user(obj):
            labels.append("Rollout")
        if is_agent_user(obj):
            labels.append("Agent")
        return ", ".join(labels) or "User"

    def get_form(self, request, obj=None, change=False, **kwargs):
        form_class = super().get_form(request, obj, change=change, **kwargs)

        class FormWithActor(form_class):
            def __init__(self, *args, **kw):
                kw["actor"] = request.user
                super().__init__(*args, **kw)

        return FormWithActor

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        user = form.instance
        editing_self = request.user.pk == user.pk
        if not editing_self and "is_administrator" in form.fields:
            set_administrator(user, form.cleaned_data.get("is_administrator", False))
        if "is_rollout" in form.fields:
            set_rollout(user, form.cleaned_data.get("is_rollout", False))


admin.site.unregister(User)
admin.site.register(User, RoleUserAdmin)


# ---------------------------------------------------------------------------
# Agent operating console models. Saves here publish Operating Bible versions
# for every affected agent, the same way the console tabs do.
# ---------------------------------------------------------------------------
from .bible import (  # noqa: E402
    agents_for_agent_type,
    agents_for_connector,
    agents_for_workflow,
    record_admin_change,
    seed_implementation_plan,
)
from .models import (  # noqa: E402
    ActionRun,
    AdminChange,
    Agent,
    AgentApiCredential,
    AgentType,
    AgentTypeServiceAccess,
    AgentTypeInceptionWorkflow,
    AgentCompany,
    AgentServiceAccess,
    AgentWorkflow,
    Company,
    Connector,
    OperatingBibleVersion,
    Rollout,
    RolloutHistory,
    Service,
    Workflow,
    WorkflowAction,
    WorkflowActionConnector,
    WorkflowRun,
)


class BibleVersioningAdmin(admin.ModelAdmin):
    """Publish a full Bible for every affected agent (before and after the edit)."""

    change_model = "record"

    def affected_agents(self, obj):
        return []

    def before_publish(self, request, obj, change):
        pass

    def after_publish(self, request, obj, change):
        pass

    def save_model(self, request, obj, form, change):
        request._bible_before = self.affected_agents(obj) if change else []
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        obj = form.instance
        self.before_publish(request, obj, change)
        fields = set(form.changed_data)
        for formset in formsets:
            if formset.has_changed():
                fields.add(formset.model._meta.model_name)
        agents = {a.pk: a for a in getattr(request, "_bible_before", []) + self.affected_agents(obj)}
        entry = {
            "model": self.change_model,
            "id": str(obj.pk),
            "label": str(obj),
            "action": "update" if change else "create",
            "source": "django_admin",
        }
        if fields:
            entry["fields"] = {name: {"changed": True} for name in sorted(fields)}
        _, versions = record_admin_change(request.user, [entry], list(agents.values()))
        self.after_publish(request, obj, change)
        if versions:
            self.message_user(
                request,
                "New Operating Bible versions: "
                + ", ".join(f"{v.agent.name} → v{v.version}" for v in versions),
            )

    def delete_model(self, request, obj):
        agents = self.affected_agents(obj)
        entry = {"model": self.change_model, "id": str(obj.pk), "label": str(obj), "action": "delete",
                 "source": "django_admin"}
        super().delete_model(request, obj)
        record_admin_change(request.user, [entry], agents)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self.delete_model(request, obj)


class AgentCompanyInline(admin.TabularInline):
    model = AgentCompany
    extra = 0


class AgentWorkflowInline(admin.TabularInline):
    model = AgentWorkflow
    extra = 0
    fields = ("workflow", "can_alter")


class AgentServiceAccessInline(admin.TabularInline):
    model = AgentServiceAccess
    extra = 0


class AgentApiCredentialInline(admin.TabularInline):
    model = AgentApiCredential
    extra = 0
    can_delete = False
    fields = ("label", "token_id", "created_at", "expires_at", "revoked_at")
    readonly_fields = ("label", "token_id", "created_at")

    def has_add_permission(self, request, obj=None):
        return False  # issue tokens from the agent page so the secret is shown once


class WorkflowActionInline(admin.TabularInline):
    model = WorkflowAction
    extra = 0
    ordering = ("position",)
    fields = ("position", "name", "instruction", "judgment", "connector_enabled", "connector_input_mapping")


class WorkflowActionConnectorInline(admin.TabularInline):
    model = WorkflowActionConnector
    extra = 0


@admin.register(Rollout)
class RolloutAdmin(BibleVersioningAdmin):
    change_model = "rollout"
    list_display = ("name", "date", "id")
    search_fields = ("name",)

    def affected_agents(self, obj):
        return list(obj.agents.all()) if obj.pk else []


@admin.register(RolloutHistory)
class RolloutHistoryAdmin(admin.ModelAdmin):
    list_display = ("rollout", "started_at", "ended_at", "status")
    list_filter = ("status",)


@admin.register(Agent)
class AgentAdmin(BibleVersioningAdmin):
    change_model = "agent"
    list_display = ("name", "title", "role", "agent_type", "user", "rollout", "current_operating_bible_version")
    search_fields = ("name", "title", "role", "agent_type__name", "user__username")
    list_filter = ("rollout",)
    inlines = (AgentCompanyInline, AgentWorkflowInline, AgentServiceAccessInline, AgentApiCredentialInline)
    readonly_fields = ("user", "current_operating_bible_version")
    fields = (
        "user", "rollout", "name", "title", "role", "agent_type", "job_specification",
        "picture", "birthday", "phone_number", "voice", "implementation_plan",
        "webhook_url", "webhook_secret_ref", "current_operating_bible_version",
    )

    def affected_agents(self, obj):
        return [obj] if obj.pk else []

    def before_publish(self, request, obj, change):
        if not change:
            seed_implementation_plan(obj)

    def after_publish(self, request, obj, change):
        if not change:
            self.message_user(request, f"Django user {obj.user.get_username()} was created in the agent role.")


class AgentTypeInceptionInline(admin.TabularInline):
    model = AgentTypeInceptionWorkflow
    extra = 0
    verbose_name = "initial inception workflow"
    verbose_name_plural = "initial inception set"

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "workflow":
            kwargs["queryset"] = Workflow.objects.filter(workflow_type=Workflow.TYPE_INCEPTION)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class AgentTypeServiceAccessInline(admin.TabularInline):
    model = AgentTypeServiceAccess
    extra = 0
    verbose_name = "base service permission"
    verbose_name_plural = "base service permissions"


@admin.register(AgentType)
class AgentTypeAdmin(BibleVersioningAdmin):
    change_model = "agent_type"
    list_display = ("name", "description")
    search_fields = ("name", "description")
    inlines = (AgentTypeInceptionInline, AgentTypeServiceAccessInline)
    fields = ("name", "description")

    def affected_agents(self, obj):
        return agents_for_agent_type(obj) if obj.pk else []


@admin.register(Company)
class CompanyAdmin(BibleVersioningAdmin):
    change_model = "company"
    list_display = ("brand_name", "legal_name")
    search_fields = ("brand_name", "legal_name")

    def affected_agents(self, obj):
        return list(obj.agents.all()) if obj.pk else []


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = ("name",)


@admin.register(AgentServiceAccess)
class AgentServiceAccessAdmin(BibleVersioningAdmin):
    change_model = "agent_service_access"
    list_display = ("agent", "service", "company", "allowed_operations", "credential_ref")

    def affected_agents(self, obj):
        return [obj.agent] if obj.agent_id else []


@admin.register(Workflow)
class WorkflowAdmin(BibleVersioningAdmin):
    change_model = "workflow"
    list_display = ("name", "workflow_type", "description")
    list_filter = ("workflow_type",)
    inlines = (WorkflowActionInline,)

    def affected_agents(self, obj):
        return agents_for_workflow(obj) if obj.pk else []


@admin.register(WorkflowAction)
class WorkflowActionAdmin(BibleVersioningAdmin):
    change_model = "workflow_action"
    list_display = ("workflow", "position", "name", "connector_enabled")
    list_filter = ("workflow", "connector_enabled")
    inlines = (WorkflowActionConnectorInline,)

    def affected_agents(self, obj):
        return agents_for_workflow(obj.workflow) if obj.workflow_id else []


@admin.register(Connector)
class ConnectorAdmin(BibleVersioningAdmin):
    change_model = "connector"
    list_display = ("name",)
    search_fields = ("name",)

    def affected_agents(self, obj):
        return agents_for_connector(obj) if obj.pk else []


@admin.register(AgentApiCredential)
class AgentApiCredentialAdmin(admin.ModelAdmin):
    list_display = ("agent", "label", "token_id", "created_at", "expires_at", "revoked_at")
    list_filter = ("agent",)
    fields = ("agent", "label", "token_id", "created_at", "expires_at", "revoked_at")
    readonly_fields = ("agent", "label", "token_id", "created_at")

    def has_add_permission(self, request):
        return False  # issue tokens from the agent page so the secret is shown once


@admin.register(AdminChange)
class AdminChangeAdmin(admin.ModelAdmin):
    list_display = ("saved_at", "saved_by")
    readonly_fields = ("admin", "admin_username", "saved_at", "changes")


@admin.register(OperatingBibleVersion)
class OperatingBibleVersionAdmin(admin.ModelAdmin):
    list_display = ("agent", "version", "created_at", "admin_change")
    list_filter = ("agent",)
    readonly_fields = ("agent", "version", "previous_version", "admin_change", "created_at", "document")


@admin.register(WorkflowRun)
class WorkflowRunAdmin(admin.ModelAdmin):
    list_display = ("workflow", "agent", "operating_bible_version", "trigger", "status", "started_at", "ended_at")
    list_filter = ("status", "trigger")


@admin.register(ActionRun)
class ActionRunAdmin(admin.ModelAdmin):
    list_display = ("workflow_run", "action", "connector", "status", "created_at")
    list_filter = ("status",)
    readonly_fields = ("idempotency_key",)
