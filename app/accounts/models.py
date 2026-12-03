from django.conf import settings
from django.db import models


class ClientProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="client_profile",
    )
    name = models.CharField(max_length=200, blank=True)
    company = models.CharField(max_length=200, blank=True)
    phone = models.CharField(max_length=50, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created"]

    def __str__(self):
        return self.name or self.user.get_username()

    def initials(self):
        source = (self.name or self.user.get_username() or "").strip()
        parts = [part for part in source.split() if part]
        if not parts:
            return "?"
        if len(parts) == 1:
            return parts[0][:2].upper()
        return (parts[0][0] + parts[-1][0]).upper()


class ProjectApplication(models.Model):
    SIZE_1_10 = "1-10"
    SIZE_11_50 = "11-50"
    SIZE_51_200 = "51-200"
    SIZE_200_PLUS = "200+"
    COMPANY_SIZE_CHOICES = [
        (SIZE_1_10, "1–10"),
        (SIZE_11_50, "11–50"),
        (SIZE_51_200, "51–200"),
        (SIZE_200_PLUS, "200+"),
    ]
    MODULE_AI_TEAM = "ai_team"
    MODULE_CONNECTORS = "connectors"
    MODULE_CONTENT_SOCIAL = "content_social"
    MODULE_EMAIL_ADMIN = "email_admin"
    MODULE_ADD_ONS = "add_ons"
    MODULE_CHOICES = [
        (MODULE_AI_TEAM, "AI team setup"),
        (MODULE_CONNECTORS, "Connectors & automations"),
        (MODULE_CONTENT_SOCIAL, "Content & social workflows"),
        (MODULE_EMAIL_ADMIN, "Email & admin automation"),
        (MODULE_ADD_ONS, "Optional add-ons"),
    ]

    name = models.CharField(max_length=200)
    email = models.EmailField()
    company = models.CharField(max_length=200)
    company_size = models.CharField(max_length=16, choices=COMPANY_SIZE_CHOICES)
    number_of_employees = models.PositiveIntegerField(null=True, blank=True)
    company_turnover = models.CharField(max_length=100, blank=True)
    type_of_work = models.TextField(blank=True)
    modules = models.JSONField(default=list)
    what_to_automate = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} · {self.company}"


class SmtpConfig(models.Model):
    """Singleton (pk=1) holding SMTP settings pushed in through the webhook.

    The password is stored Fernet-encrypted; see accounts/smtp_crypto.py.
    """

    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(default=587)
    username = models.CharField(max_length=255, blank=True)
    password_encrypted = models.TextField(blank=True)
    use_tls = models.BooleanField(default=True)
    use_ssl = models.BooleanField(default=False)
    from_email = models.CharField(max_length=255, blank=True)
    notify_email = models.EmailField(blank=True)
    timeout = models.PositiveIntegerField(default=10)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by_source = models.CharField(max_length=100, blank=True)

    class Meta:
        verbose_name = "SMTP configuration"
        verbose_name_plural = "SMTP configuration"

    def __str__(self):
        return f"SMTP configuration ({self.host or 'not configured'})"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """Return the singleton row, or None if it was never created."""
        return cls.objects.filter(pk=1).first()

    @classmethod
    def active(cls):
        """Return the row only if it has a host, i.e. it should be used."""
        row = cls.load()
        return row if row and row.host else None

    @property
    def password_set(self):
        return bool(self.password_encrypted)

class AgentWebhook(models.Model):
    """Singleton (pk=1) for the outbound webhook that tells an agent to check enquiries.

    The optional secret is stored Fernet-encrypted with the same key as the SMTP password.
    """

    url = models.URLField(max_length=500, blank=True)
    secret_encrypted = models.TextField(blank=True)
    enabled = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_fired_at = models.DateTimeField(null=True, blank=True)
    last_result = models.CharField(max_length=200, blank=True)

    class Meta:
        verbose_name = "Enquiry Form Agent Webhook"
        verbose_name_plural = "Enquiry Form Agent Webhook"

    def __str__(self):
        return f"Enquiry Form Agent Webhook ({self.url or 'not set'})"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.filter(pk=1).first()

    @property
    def secret_set(self):
        return bool(self.secret_encrypted)
