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
    address = models.TextField(blank=True)
    google_maps_url = models.URLField("Google share link", max_length=2048, blank=True)
    # Companies this client is linked to; see ClientCompany for the owner flag.
    companies = models.ManyToManyField(
        "Company", through="ClientCompany", related_name="clients", blank=True
    )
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
        (SIZE_1_10, "Micro: 1–10 employees"),
        (SIZE_11_50, "Small: 11–50 employees"),
        (SIZE_51_200, "Medium: 51–250 employees"),
        (SIZE_200_PLUS, "Large: 251+ employees"),
    ]
    TURNOVER_UNDER_1M = "under-1m"
    TURNOVER_1M_5M = "1m-5m"
    TURNOVER_5M_10M = "5m-10m"
    TURNOVER_10M_20M = "10m-20m"
    TURNOVER_20M_50M = "20m-50m"
    TURNOVER_50M_PLUS = "50m-plus"
    COMPANY_TURNOVER_CHOICES = [
        (TURNOVER_UNDER_1M, "Under R1 million"),
        (TURNOVER_1M_5M, "R1 million – R5 million"),
        (TURNOVER_5M_10M, "R5 million – R10 million"),
        (TURNOVER_10M_20M, "R10 million – R20 million"),
        (TURNOVER_20M_50M, "R20 million – R50 million"),
        (TURNOVER_50M_PLUS, "R50 million plus"),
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
    # Process starts as Enquiry. Later stages follow the confirmation email, plus Rolled out.
    STATUS_ENQUIRY = "enquiry"
    STATUS_APPLICATION_REVIEW = "application_review"
    STATUS_DISCOVERY_CALL = "discovery_call"
    STATUS_ROADMAP = "implementation_roadmap"
    STATUS_QUOTE = "quote"
    STATUS_ROLLED_OUT = "rolled_out"
    PROCESS_STATUS_CHOICES = [
        (STATUS_ENQUIRY, "Enquiry"),
        (STATUS_APPLICATION_REVIEW, "Application Review"),
        (STATUS_DISCOVERY_CALL, "15min Discovery Call"),
        (STATUS_ROADMAP, "Define Implementation Road Map"),
        (STATUS_QUOTE, "Quote"),
        (STATUS_ROLLED_OUT, "Rolled out"),
    ]

    name = models.CharField(max_length=200)
    email = models.EmailField()
    company = models.CharField(max_length=200)
    company_size = models.CharField(
        "Company size (number of employees)",
        max_length=16,
        choices=COMPANY_SIZE_CHOICES,
    )
    company_turnover = models.CharField(
        max_length=100,
        blank=True,
        choices=COMPANY_TURNOVER_CHOICES,
    )
    type_of_work = models.TextField(blank=True)
    modules = models.JSONField(default=list)
    what_to_automate = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    # The public form asks for one "Company website or Google share link".
    # A Google Maps link is stored in google_maps_url, anything else in website.
    website = models.URLField(max_length=500, blank=True)
    google_maps_url = models.URLField("Google share link", max_length=2048, blank=True)
    MAPS_SOURCE_CHOICES = [
        ("submitted", "Submitted on the form"),
        ("website", "Found on the website"),
    ]
    google_maps_source = models.CharField(max_length=16, blank=True, choices=MAPS_SOURCE_CHOICES)
    # Lookup results (accounts/enquiry_lookup.py). Filled after the enquiry is saved.
    logo = models.FileField(upload_to="enquiry_logos/", blank=True)
    logo_source_url = models.URLField(max_length=2048, blank=True)
    registration_number = models.CharField(max_length=100, blank=True)
    address = models.TextField(blank=True)
    location = models.CharField(max_length=255, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    LOOKUP_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("done", "Done"),
        ("partial", "Partial"),
        ("failed", "Failed"),
    ]
    lookup_status = models.CharField(max_length=16, blank=True, choices=LOOKUP_STATUS_CHOICES)
    lookup_note = models.TextField(blank=True)
    looked_up_at = models.DateTimeField(null=True, blank=True)
    # Set when an administrator presses "Roll out" on the Enquiries tab. A set
    # rollout means the enquiry has been rolled out; it is never rolled out twice.
    rollout = models.ForeignKey(
        "Rollout",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="enquiries",
    )
    rolled_out_at = models.DateTimeField(null=True, blank=True)
    process_status = models.CharField(
        max_length=32,
        choices=PROCESS_STATUS_CHOICES,
        default=STATUS_ENQUIRY,
    )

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


# ---------------------------------------------------------------------------
# Agent operating console: rollouts, agents, companies, workflows, connectors
# and the versioned Operating Bible (see the Agent Operating Bible and
# Workflow Execution Specification).
#
# Django 4.2 cannot declare composite foreign keys, so the "same agent" rules
# are enforced in clean() and save() here instead.
#
# Historical records (rollout history, Bible versions, workflow and action
# runs, admin changes) are protected from cascading deletes.
# ---------------------------------------------------------------------------
import uuid

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone


class ConsoleRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    class Meta:
        abstract = True


class Rollout(ConsoleRecord):
    name = models.CharField(max_length=200)
    date = models.DateField()
    # The rollout's own home company. Agents also carry AgentCompany.is_home_company;
    # this one exists so a rollout can have a home company before it has any agents.
    home_company = models.ForeignKey(
        "Company",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="home_rollouts",
    )

    class Meta:
        ordering = ["-date", "name"]

    def __str__(self):
        return f"{self.name} ({self.date:%Y-%m-%d})"


class RolloutHistory(ConsoleRecord):
    """One record per rollout execution. Execution data, not configuration."""

    rollout = models.ForeignKey(Rollout, on_delete=models.PROTECT, related_name="history")
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=50, default="running")
    logs = models.JSONField(default=list, blank=True)
    errors = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-started_at"]
        verbose_name_plural = "rollout history"

    def __str__(self):
        return f"{self.rollout.name} · {self.started_at:%Y-%m-%d %H:%M} · {self.status}"


class Company(ConsoleRecord):
    legal_name = models.CharField(max_length=255)
    brand_name = models.CharField(max_length=255)
    settings = models.JSONField(default=dict, blank=True)
    # Contact and profile details. Filled from an enquiry when it is rolled out.
    contact_name = models.CharField(max_length=200, blank=True)
    contact_email = models.EmailField(blank=True)
    company_size = models.CharField(
        "Company size (number of employees)",
        max_length=16,
        blank=True,
        choices=ProjectApplication.COMPANY_SIZE_CHOICES,
    )
    company_turnover = models.CharField(
        max_length=100,
        blank=True,
        choices=ProjectApplication.COMPANY_TURNOVER_CHOICES,
    )
    type_of_work = models.TextField(blank=True)
    modules = models.JSONField(default=list, blank=True)
    what_to_automate = models.TextField(blank=True)
    website = models.URLField(max_length=500, blank=True)
    google_maps_url = models.URLField("Google share link", max_length=2048, blank=True)
    logo = models.FileField(upload_to="company_logos/", blank=True)
    logo_source_url = models.URLField(max_length=2048, blank=True)
    registration_number = models.CharField(max_length=100, blank=True)
    address = models.TextField(blank=True)
    location = models.CharField(max_length=255, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)

    class Meta:
        ordering = ["brand_name"]
        verbose_name_plural = "companies"

    def __str__(self):
        return self.brand_name or self.legal_name


class ClientCompany(models.Model):
    """Links a client to a company. A client can be linked to many companies and
    be an owner of any of them; a company can have several owners."""

    client = models.ForeignKey(ClientProfile, on_delete=models.CASCADE, related_name="company_links")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="client_links")
    is_owner = models.BooleanField(default=False)

    class Meta:
        verbose_name = "client company link"
        constraints = [
            models.UniqueConstraint(fields=["client", "company"], name="uq_client_company"),
        ]

    def __str__(self):
        owner = " (owner)" if self.is_owner else ""
        return f"{self.client} → {self.company}{owner}"


class Service(ConsoleRecord):
    name = models.CharField(max_length=200, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Workflow(ConsoleRecord):
    TYPE_STANDARD = "standard"
    TYPE_INCEPTION = "inception"
    TYPE_CHOICES = [
        (TYPE_STANDARD, "Standard"),
        (TYPE_INCEPTION, "Inception (triggered on inception)"),
    ]

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    workflow_type = models.CharField(
        max_length=30,
        choices=TYPE_CHOICES,
        default=TYPE_STANDARD,
        help_text=(
            "Inception workflows form an agent type's initial inception set. They are "
            "triggered when an administrator presses Onboard for an agent of that type."
        ),
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def is_inception(self):
        return self.workflow_type == self.TYPE_INCEPTION


class AgentType(ConsoleRecord):
    """An agent type, with a name and description.

    A type holds the initial inception workflow set shared by every agent of
    that type. Onboard triggers that set. An agent's implementation plan is
    sourced from it, then updated individually for that agent.
    """

    name = models.CharField(max_length=200, unique=True)
    description = models.TextField(blank=True)
    inception_workflows = models.ManyToManyField(
        Workflow,
        through="AgentTypeInceptionWorkflow",
        related_name="agent_types",
        blank=True,
        help_text="The initial inception set triggered when an agent of this type is onboarded.",
    )

    class Meta:
        ordering = ["name"]
        verbose_name = "agent type"

    def __str__(self):
        return self.name


class AgentTypeInceptionWorkflow(models.Model):
    agent_type = models.ForeignKey(AgentType, on_delete=models.CASCADE, related_name="inception_links")
    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="agent_type_links")

    class Meta:
        verbose_name = "agent type inception workflow"
        constraints = [
            models.UniqueConstraint(
                fields=["agent_type", "workflow"], name="uq_agent_type_inception_workflow"
            ),
        ]

    def __str__(self):
        return f"{self.agent_type} → {self.workflow}"

    def _check_type(self):
        if self.workflow_id and self.workflow.workflow_type != Workflow.TYPE_INCEPTION:
            raise ValidationError(
                {"workflow": "Only inception workflows can be in an agent type's initial inception set."}
            )

    def clean(self):
        self._check_type()

    def save(self, *args, **kwargs):
        self._check_type()
        super().save(*args, **kwargs)


class AgentTypeServiceAccess(ConsoleRecord):
    """Base service permissions every agent of a type has, read live at authorization time.

    Added to the agent's own AgentServiceAccess rows (never copied into them).
    Holds no credential: credential references stay on the agent's own grants.
    """

    agent_type = models.ForeignKey(AgentType, on_delete=models.CASCADE, related_name="service_permissions")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="type_grants")
    allowed_operations = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["service__name"]
        verbose_name = "agent type service permission"
        constraints = [
            models.UniqueConstraint(fields=["agent_type", "service"], name="uq_agent_type_service"),
        ]

    def __str__(self):
        return f"{self.agent_type} · {self.service}"


class Connector(ConsoleRecord):
    """A proprietary tool we enable (e.g. OCR or a video flow). No revisions.

    A connector has no credential of its own. A bot authenticates with its
    generic API key (AgentApiCredential); service logins a connector needs come
    from the calling agent's AgentServiceAccess.credential_ref. A connector can
    also be triggered by an agent through a webhook (see accounts/agent_api.py).
    """

    name = models.CharField(max_length=200, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class WorkflowAction(ConsoleRecord):
    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="actions")
    position = models.PositiveIntegerField()
    name = models.CharField(max_length=200)
    instruction = models.TextField(blank=True)
    judgment = models.JSONField(default=dict, blank=True)
    connector_enabled = models.BooleanField(
        default=False,
        help_text="On: the agent is asked to use our tool (connector). Off: the agent does the action itself.",
    )
    connector_input_mapping = models.JSONField(default=dict, blank=True)
    connectors = models.ManyToManyField(
        Connector, through="WorkflowActionConnector", related_name="actions", blank=True
    )

    class Meta:
        ordering = ["workflow", "position"]
        constraints = [
            models.UniqueConstraint(
                fields=["workflow", "position"], name="uq_workflow_action_position"
            ),
        ]

    def __str__(self):
        return f"{self.workflow.name} · {self.position}. {self.name}"


class WorkflowActionConnector(models.Model):
    """Links an action to a connector. Used only when action.connector_enabled is true."""

    action = models.ForeignKey(WorkflowAction, on_delete=models.CASCADE, related_name="connector_links")
    connector = models.ForeignKey(Connector, on_delete=models.CASCADE, related_name="action_links")

    class Meta:
        verbose_name = "workflow action connector"
        constraints = [
            models.UniqueConstraint(fields=["action", "connector"], name="uq_action_connector"),
        ]

    def __str__(self):
        return f"{self.action} → {self.connector}"


class Agent(ConsoleRecord):
    # Each agent has its own Django user account in the "agent" group (Django role).
    # Created automatically on first save (see accounts/agent_users.py).
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="agent",
        editable=False,
    )
    rollout = models.ForeignKey(Rollout, on_delete=models.PROTECT, related_name="agents")
    name = models.CharField(max_length=200)
    title = models.CharField(max_length=200)
    job_specification = models.TextField(blank=True)
    role = models.CharField(
        max_length=200,
        help_text="Job role (e.g. Operations). This is not the Django agent group, and not the agent type.",
    )
    agent_type = models.ForeignKey(
        AgentType,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="agents",
        help_text="The agent type whose initial inception set Onboard triggers.",
    )
    picture = models.URLField(max_length=500, blank=True, help_text="Profile picture URL.")
    birthday = models.DateField(null=True, blank=True)
    phone_number = models.CharField(max_length=50, blank=True)
    voice = models.CharField(max_length=200, blank=True, help_text="Voice the agent speaks with.")
    implementation_plan = models.TextField(
        blank=True,
        help_text=(
            "The inception instructions. Originally sourced from the agent type's initial "
            "inception set, then updated individually for this agent."
        ),
    )
    webhook_url = models.URLField(max_length=500, blank=True)
    webhook_secret_ref = models.CharField(
        max_length=255,
        blank=True,
        help_text="Vault reference only (e.g. vault://agents/maya/webhook). Never the secret value.",
    )
    current_operating_bible_version = models.ForeignKey(
        "OperatingBibleVersion",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    companies = models.ManyToManyField(Company, through="AgentCompany", related_name="agents")
    workflows = models.ManyToManyField(Workflow, through="AgentWorkflow", related_name="agents")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        version = self.current_operating_bible_version
        if version is not None and version.agent_id != self.pk:
            raise ValidationError(
                {"current_operating_bible_version": "Must be an Operating Bible version of this agent."}
            )

    def save(self, *args, **kwargs):
        version = self.current_operating_bible_version
        if version is not None and version.agent_id != self.pk:
            raise ValidationError("Agent.current_operating_bible_version must belong to the same agent.")
        if self.user_id is None:
            from .agent_users import create_agent_user

            self.user = create_agent_user(self.name)
        super().save(*args, **kwargs)

    @property
    def home_company(self):
        link = self.company_links.filter(is_home_company=True).select_related("company").first()
        return link.company if link else None


class AgentCompany(models.Model):
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="company_links")
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="agent_links")
    is_home_company = models.BooleanField(default=False)

    class Meta:
        verbose_name = "agent company assignment"
        constraints = [
            models.UniqueConstraint(fields=["agent", "company"], name="uq_agent_company"),
            models.UniqueConstraint(
                fields=["agent"],
                condition=Q(is_home_company=True),
                name="uq_agent_home_company",
            ),
        ]

    def __str__(self):
        home = " (home)" if self.is_home_company else ""
        return f"{self.agent} → {self.company}{home}"


class AgentWorkflow(models.Model):
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="workflow_links")
    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="agent_links")
    can_alter = models.BooleanField(
        default=False,
        help_text="This agent may alter the workflow, and trigger it through an incoming webhook.",
    )

    class Meta:
        verbose_name = "agent workflow assignment"
        constraints = [
            models.UniqueConstraint(fields=["agent", "workflow"], name="uq_agent_workflow"),
        ]

    def __str__(self):
        return f"{self.agent} → {self.workflow}"


class AgentServiceAccess(ConsoleRecord):
    """Which operations an agent may perform on a service, and for which company.

    company=None gives the grant shared scope across the agent's assigned companies.
    Credentials stay in the vault: credential_ref is a reference, never a secret.
    """

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="service_access")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="grants")
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, null=True, blank=True, related_name="service_grants"
    )
    allowed_operations = models.JSONField(default=list, blank=True)
    credential_ref = models.CharField(max_length=255, null=True, blank=True)

    class Meta:
        ordering = ["service__name"]
        verbose_name_plural = "agent service access"

    def __str__(self):
        scope = self.company or "shared"
        return f"{self.agent} · {self.service} · {scope}"

    def _check_company(self):
        if self.company_id is None:
            return
        if not AgentCompany.objects.filter(agent_id=self.agent_id, company_id=self.company_id).exists():
            raise ValidationError(
                {"company": "The company must be assigned to this agent (or leave blank for shared scope)."}
            )

    def clean(self):
        if self.agent_id:
            self._check_company()

    def save(self, *args, **kwargs):
        self._check_company()
        super().save(*args, **kwargs)


class AgentApiCredential(ConsoleRecord):
    """Bot API token: Authorization: Bearer <token_id>.<secret>. Only the hash is stored."""

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name="api_credentials")
    label = models.CharField(max_length=200)
    token_id = models.CharField(max_length=64, unique=True, editable=False)
    secret_hash = models.CharField(max_length=255, editable=False)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "agent API credential"

    def __str__(self):
        return f"{self.agent} · {self.label} ({self.token_id})"

    @property
    def is_active(self):
        now = timezone.now()
        if self.revoked_at is not None:
            return False
        return self.expires_at is None or self.expires_at > now


class AdminChange(ConsoleRecord):
    admin = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="console_changes",
        help_text="The administrator who saved. Kept as a username snapshot if the user is deleted.",
    )
    admin_username = models.CharField(
        max_length=150, blank=True, help_text="Username snapshot of the administrator who saved."
    )
    saved_at = models.DateTimeField(default=timezone.now)
    changes = models.JSONField(default=list)

    class Meta:
        ordering = ["-saved_at"]

    def __str__(self):
        return f"{self.saved_by} · {self.saved_at:%Y-%m-%d %H:%M}"

    @property
    def saved_by(self):
        if self.admin_id is not None and self.admin is not None:
            return self.admin.get_username()
        return self.admin_username or "system"


class OperatingBibleVersion(ConsoleRecord):
    agent = models.ForeignKey(Agent, on_delete=models.PROTECT, related_name="bible_versions")
    version = models.PositiveIntegerField()
    previous_version = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    admin_change = models.ForeignKey(
        AdminChange, on_delete=models.PROTECT, null=True, blank=True, related_name="bible_versions"
    )
    created_at = models.DateTimeField(default=timezone.now)
    document = models.JSONField()

    class Meta:
        ordering = ["agent", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["agent", "version"], name="uq_bible_agent_version"),
        ]

    def __str__(self):
        return f"{self.agent} · v{self.version}"

    def _check_previous(self):
        prev = self.previous_version
        if prev is not None and prev.agent_id != self.agent_id:
            raise ValidationError({"previous_version": "Must be a version of the same agent."})

    def clean(self):
        self._check_previous()

    def save(self, *args, **kwargs):
        self._check_previous()
        super().save(*args, **kwargs)

    def workflow_entry(self, workflow_id):
        doc = self.document or {}
        pools = list(doc.get("workflows") or [])
        agent_type = doc.get("agent_type") if isinstance(doc.get("agent_type"), dict) else {}
        pools.extend(agent_type.get("inception_workflows") or [])
        for entry in pools:
            if isinstance(entry, dict) and entry.get("id") == str(workflow_id):
                return entry
        return None

    def action_entry(self, workflow_id, action_id):
        workflow = self.workflow_entry(workflow_id)
        for entry in (workflow or {}).get("actions", []) or []:
            if isinstance(entry, dict) and entry.get("id") == str(action_id):
                return entry
        return None


class WorkflowRun(ConsoleRecord):
    TRIGGER_MANUAL = "manual"
    TRIGGER_INCEPTION = "inception"
    TRIGGER_WEBHOOK = "webhook"
    TRIGGER_CHOICES = [
        (TRIGGER_MANUAL, "Manual"),
        (TRIGGER_INCEPTION, "Inception"),
        (TRIGGER_WEBHOOK, "Incoming webhook"),
    ]

    rollout_history = models.ForeignKey(
        RolloutHistory, on_delete=models.PROTECT, related_name="workflow_runs"
    )
    agent = models.ForeignKey(Agent, on_delete=models.PROTECT, related_name="workflow_runs")
    workflow = models.ForeignKey(Workflow, on_delete=models.PROTECT, related_name="runs")
    operating_bible_version = models.ForeignKey(
        OperatingBibleVersion,
        on_delete=models.PROTECT,
        related_name="workflow_runs",
        help_text="The exact Operating Bible version this run started with. Never changes.",
    )
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, null=True, blank=True, related_name="workflow_runs"
    )
    status = models.CharField(max_length=50, default="running")
    trigger = models.CharField(max_length=30, choices=TRIGGER_CHOICES, default=TRIGGER_MANUAL)
    input = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.workflow} · {self.agent} · v{self.operating_bible_version.version}"

    def _check(self):
        if self.operating_bible_version.agent_id != self.agent_id:
            raise ValidationError(
                {"operating_bible_version": "Must be an Operating Bible version of this run's agent."}
            )
        if self._state.adding:
            if self.rollout_history.rollout_id != self.agent.rollout_id:
                raise ValidationError({"agent": "The run's agent must belong to the rollout being executed."})
            if self.operating_bible_version.workflow_entry(self.workflow_id) is None:
                raise ValidationError(
                    {"workflow": "The pinned Operating Bible version does not include this workflow."}
                )
            return
        stored = (
            WorkflowRun.objects.filter(pk=self.pk)
            .values_list("operating_bible_version_id", flat=True)
            .first()
        )
        if stored is not None and stored != self.operating_bible_version_id:
            raise ValidationError(
                "A workflow run keeps the Operating Bible version it started with."
            )

    def clean(self):
        if self.agent_id and self.operating_bible_version_id and self.rollout_history_id and self.workflow_id:
            self._check()

    def save(self, *args, **kwargs):
        self._check()
        super().save(*args, **kwargs)


class ActionRun(ConsoleRecord):
    workflow_run = models.ForeignKey(WorkflowRun, on_delete=models.PROTECT, related_name="action_runs")
    action = models.ForeignKey(WorkflowAction, on_delete=models.PROTECT, related_name="runs")
    connector = models.ForeignKey(
        Connector, on_delete=models.PROTECT, null=True, blank=True, related_name="action_runs"
    )
    idempotency_key = models.CharField(
        max_length=200,
        unique=True,
        default=uuid.uuid4,
        help_text="Propagated to operations with side effects (e.g. invoice creation).",
    )
    status = models.CharField(max_length=50, default="running")
    decision = models.JSONField(null=True, blank=True)
    approval = models.JSONField(null=True, blank=True)
    result = models.JSONField(null=True, blank=True)
    errors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.workflow_run} · {self.action.name} · {self.status}"

    def _check(self):
        run = self.workflow_run
        if self.action.workflow_id != run.workflow_id:
            raise ValidationError({"action": "The action must belong to the run's pinned workflow."})
        entry = run.operating_bible_version.action_entry(run.workflow_id, self.action_id)
        if self._state.adding and entry is None:
            raise ValidationError(
                {"action": "The action is not in the Operating Bible version pinned to this run."}
            )
        if self.connector_id is not None and entry is not None:
            pinned = {c.get("id") for c in entry.get("connectors", []) if isinstance(c, dict)}
            if not entry.get("connector_enabled") or str(self.connector_id) not in pinned:
                raise ValidationError(
                    {"connector": "The connector is not enabled for this action in the pinned Operating Bible."}
                )

    def clean(self):
        if self.workflow_run_id and self.action_id:
            self._check()

    def save(self, *args, **kwargs):
        self._check()
        super().save(*args, **kwargs)


# ---------------------------------------------------------------------------
# Rollout templates (see accounts/rollout_templates.py).
#
# A white-labelled snapshot of a rollout's setup: its companies, its agents
# with their agent types, and the company, workflow and service-access links
# between them. Names are kept as labels that are replaced when a new rollout
# is created from the template. The shared catalog (AgentType, Workflow,
# Service, Connector) is referenced, never copied. No credentials, client
# links, contact details or execution history are stored here.
# ---------------------------------------------------------------------------


class RolloutTemplate(ConsoleRecord):
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    rollout_label = models.CharField(
        max_length=200, blank=True, help_text="The source rollout's name, replaced when the template is used."
    )
    source_rollout = models.ForeignKey(
        Rollout, null=True, blank=True, on_delete=models.SET_NULL, related_name="templates"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="rollout_templates",
    )
    created = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name", "-created"]

    def __str__(self):
        return self.name


class RolloutTemplateCompany(ConsoleRecord):
    template = models.ForeignKey(RolloutTemplate, on_delete=models.CASCADE, related_name="company_slots")
    position = models.PositiveIntegerField(default=0)
    label = models.CharField(max_length=255, help_text="The original brand name; replaced when the template is used.")
    legal_name_label = models.CharField(max_length=255, blank=True)
    settings = models.JSONField(default=dict, blank=True)
    is_home = models.BooleanField(default=False, help_text="The rollout's home company.")

    class Meta:
        ordering = ["template", "position"]
        verbose_name = "rollout template company"

    def __str__(self):
        return f"{self.template} · {self.label}"


class RolloutTemplateAgent(ConsoleRecord):
    template = models.ForeignKey(RolloutTemplate, on_delete=models.CASCADE, related_name="agent_slots")
    position = models.PositiveIntegerField(default=0)
    label = models.CharField(max_length=200, help_text="The original agent name; replaced when the template is used.")
    title = models.CharField(max_length=200)
    role = models.CharField(max_length=200)
    job_specification = models.TextField(blank=True)
    implementation_plan = models.TextField(blank=True)
    voice = models.CharField(max_length=200, blank=True)
    agent_type = models.ForeignKey(
        AgentType, on_delete=models.PROTECT, null=True, blank=True, related_name="template_slots"
    )

    class Meta:
        ordering = ["template", "position"]
        verbose_name = "rollout template agent"

    def __str__(self):
        return f"{self.template} · {self.label}"


class RolloutTemplateAgentCompany(models.Model):
    agent_slot = models.ForeignKey(RolloutTemplateAgent, on_delete=models.CASCADE, related_name="company_links")
    company_slot = models.ForeignKey(RolloutTemplateCompany, on_delete=models.CASCADE, related_name="agent_links")
    is_home_company = models.BooleanField(default=False)

    class Meta:
        verbose_name = "rollout template agent company"
        constraints = [
            models.UniqueConstraint(fields=["agent_slot", "company_slot"], name="uq_tpl_agent_company"),
            models.UniqueConstraint(
                fields=["agent_slot"], condition=Q(is_home_company=True), name="uq_tpl_agent_home_company"
            ),
        ]

    def __str__(self):
        return f"{self.agent_slot.label} → {self.company_slot.label}"


class RolloutTemplateAgentWorkflow(models.Model):
    agent_slot = models.ForeignKey(RolloutTemplateAgent, on_delete=models.CASCADE, related_name="workflow_links")
    workflow = models.ForeignKey(Workflow, on_delete=models.CASCADE, related_name="template_links")
    can_alter = models.BooleanField(default=False)

    class Meta:
        verbose_name = "rollout template agent workflow"
        constraints = [
            models.UniqueConstraint(fields=["agent_slot", "workflow"], name="uq_tpl_agent_workflow"),
        ]

    def __str__(self):
        return f"{self.agent_slot.label} → {self.workflow}"


class RolloutTemplateServiceAccess(ConsoleRecord):
    """The shape of an agent's service access. Never holds a credential reference."""

    agent_slot = models.ForeignKey(RolloutTemplateAgent, on_delete=models.CASCADE, related_name="service_access")
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="template_grants")
    company_slot = models.ForeignKey(
        RolloutTemplateCompany, on_delete=models.CASCADE, null=True, blank=True, related_name="service_grants"
    )
    allowed_operations = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["service__name"]
        verbose_name_plural = "rollout template service access"

    def __str__(self):
        scope = self.company_slot.label if self.company_slot_id else "shared"
        return f"{self.agent_slot.label} · {self.service} · {scope}"
