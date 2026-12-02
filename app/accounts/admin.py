from django.contrib import admin

from .models import ClientProfile, ProjectApplication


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
