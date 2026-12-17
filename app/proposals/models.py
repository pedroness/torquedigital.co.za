from django.db import models


class SignedProposal(models.Model):
    """A copy of the Colleen proposal after the client has signed it."""

    created_at = models.DateTimeField(auto_now_add=True)
    legal_name = models.CharField(max_length=200)
    registration_number = models.CharField(max_length=100, blank=True)
    billing_email = models.EmailField()
    signed_place = models.CharField(max_length=200, blank=True)
    signed_on = models.DateField()
    signature_png = models.BinaryField()
    document_html = models.TextField()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "signed proposal"
        verbose_name_plural = "signed proposals"

    def __str__(self):
        return f"{self.legal_name} · {self.signed_on:%d %b %Y}"
