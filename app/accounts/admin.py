from django.contrib import admin

from .models import ClientProfile, ProjectApplication, SmtpConfig


@admin.register(ClientProfile)
class ClientProfileAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "company", "phone", "created")
    search_fields = ("name", "company", "phone", "user__username")
    list_filter = ("created",)
    raw_id_fields = ("user",)
    readonly_fields = ("created",)


@admin.register(ProjectApplication)
class ProjectApplicationAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "company", "company_size", "created_at")
    search_fields = ("name", "email", "company", "what_to_automate")
    list_filter = ("company_size", "created_at")
    readonly_fields = ("created_at",)


@admin.register(SmtpConfig)
class SmtpConfigAdmin(admin.ModelAdmin):
    """Read-only view. Settings are changed through the webhook, never here."""

    fields = (
        "host", "port", "username", "password_status", "use_tls", "use_ssl",
        "from_email", "notify_email", "timeout", "updated_at", "updated_by_source",
    )
    readonly_fields = fields
    list_display = ("host", "port", "username", "password_status", "updated_at")

    @admin.display(description="Password")
    def password_status(self, obj):
        return "set" if obj.password_set else "not set"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
