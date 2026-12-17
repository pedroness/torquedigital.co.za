from django.contrib import admin

from .models import SignedProposal


@admin.register(SignedProposal)
class SignedProposalAdmin(admin.ModelAdmin):
    list_display = ("legal_name", "billing_email", "signed_place", "signed_on", "created_at")
    search_fields = ("legal_name", "billing_email", "registration_number")
    readonly_fields = (
        "created_at",
        "legal_name",
        "registration_number",
        "billing_email",
        "signed_place",
        "signed_on",
        "signature_png",
        "document_html",
    )
