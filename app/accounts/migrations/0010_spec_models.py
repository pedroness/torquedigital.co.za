# Agent Operating Bible and Workflow Execution Specification: schema changes.
# Hand-written so existing data is kept: AdminChange.admin_id (a username) is
# renamed to admin_username before the admin FK is added, and fields that
# become required/unique are added nullable here and tightened in 0012.

import uuid

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounts", "0009_operating_console"),
    ]

    operations = [
        # AdminChange: admin FK to the configured user model, username snapshot kept.
        migrations.RenameField("adminchange", "admin_id", "admin_username"),
        migrations.AlterField(
            model_name="adminchange",
            name="admin_username",
            field=models.CharField(
                blank=True, help_text="Username snapshot of the administrator who saved.", max_length=150
            ),
        ),
        migrations.AddField(
            model_name="adminchange",
            name="admin",
            field=models.ForeignKey(
                blank=True,
                help_text="The administrator who saved. Kept as a username snapshot if the user is deleted.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="console_changes",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        # Agent: own Django user, profile fields, implementation plan.
        migrations.AddField(
            model_name="agent",
            name="user",
            field=models.OneToOneField(
                editable=False,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="agent",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="agent",
            name="picture",
            field=models.URLField(blank=True, help_text="Profile picture URL.", max_length=500),
        ),
        migrations.AddField(
            model_name="agent", name="birthday", field=models.DateField(blank=True, null=True)
        ),
        migrations.AddField(
            model_name="agent", name="phone_number", field=models.CharField(blank=True, max_length=50)
        ),
        migrations.AddField(
            model_name="agent",
            name="voice",
            field=models.CharField(blank=True, help_text="Voice the agent speaks with.", max_length=200),
        ),
        migrations.AddField(
            model_name="agent",
            name="implementation_plan",
            field=models.TextField(
                blank=True,
                help_text=(
                    "The inception instructions. Originally sourced from the role's inception "
                    "workflow, then updated individually for this agent."
                ),
            ),
        ),
        migrations.AlterField(
            model_name="agent",
            name="role",
            field=models.CharField(
                help_text="Job role. The inception instructions are sourced from it.", max_length=200
            ),
        ),
        # Workflow type and per-agent alter permission.
        migrations.AddField(
            model_name="workflow",
            name="workflow_type",
            field=models.CharField(
                choices=[("standard", "Standard"), ("inception", "Inception (triggered on inception)")],
                default="standard",
                help_text=(
                    "Inception workflows are triggered on inception (when an agent is added) "
                    "and hold the agent's inception instructions."
                ),
                max_length=30,
            ),
        ),
        migrations.AddField(
            model_name="agentworkflow",
            name="can_alter",
            field=models.BooleanField(
                default=False,
                help_text="This agent may alter the workflow, and trigger it through an incoming webhook.",
            ),
        ),
        # Connectors (no revisions) and their many-to-many link to actions.
        migrations.CreateModel(
            name="Connector",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=200, unique=True)),
                (
                    "credential_ref",
                    models.CharField(
                        blank=True,
                        help_text="Vault reference only (e.g. vault://connectors/ocr). Never the secret value.",
                        max_length=255,
                    ),
                ),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.AddField(
            model_name="workflowaction",
            name="connector_enabled",
            field=models.BooleanField(
                default=False,
                help_text="On: the agent is asked to use our tool (connector). Off: the agent does the action itself.",
            ),
        ),
        migrations.AddField(
            model_name="workflowaction",
            name="connector_input_mapping",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.CreateModel(
            name="WorkflowActionConnector",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "action",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="connector_links",
                        to="accounts.workflowaction",
                    ),
                ),
                (
                    "connector",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="action_links",
                        to="accounts.connector",
                    ),
                ),
            ],
            options={"verbose_name": "workflow action connector"},
        ),
        migrations.AddConstraint(
            model_name="workflowactionconnector",
            constraint=models.UniqueConstraint(fields=("action", "connector"), name="uq_action_connector"),
        ),
        migrations.AddField(
            model_name="workflowaction",
            name="connectors",
            field=models.ManyToManyField(
                blank=True,
                related_name="actions",
                through="accounts.WorkflowActionConnector",
                to="accounts.connector",
            ),
        ),
        # Bot API credentials.
        migrations.CreateModel(
            name="AgentApiCredential",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("label", models.CharField(max_length=200)),
                ("token_id", models.CharField(editable=False, max_length=64, unique=True)),
                ("secret_hash", models.CharField(editable=False, max_length=255)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now, editable=False)),
                ("expires_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                (
                    "agent",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="api_credentials",
                        to="accounts.agent",
                    ),
                ),
            ],
            options={"verbose_name": "agent API credential", "ordering": ["-created_at"]},
        ),
        # Runs: trigger, input, end time, connector used, idempotency key.
        migrations.AddField(
            model_name="workflowrun",
            name="trigger",
            field=models.CharField(
                choices=[("manual", "Manual"), ("inception", "Inception"), ("webhook", "Incoming webhook")],
                default="manual",
                max_length=30,
            ),
        ),
        migrations.AddField(
            model_name="workflowrun", name="input", field=models.JSONField(blank=True, default=dict)
        ),
        migrations.AddField(
            model_name="workflowrun", name="ended_at", field=models.DateTimeField(blank=True, null=True)
        ),
        migrations.AddField(
            model_name="actionrun",
            name="connector",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="action_runs",
                to="accounts.connector",
            ),
        ),
        migrations.AddField(
            model_name="actionrun",
            name="idempotency_key",
            field=models.CharField(max_length=200, null=True),
        ),
        migrations.AddField(
            model_name="actionrun",
            name="created_at",
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AlterModelOptions(name="actionrun", options={"ordering": ["-created_at"]}),
        # Protect historical records from cascading deletes.
        migrations.AlterField(
            model_name="rollouthistory",
            name="rollout",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="history", to="accounts.rollout"
            ),
        ),
        migrations.AlterField(
            model_name="operatingbibleversion",
            name="agent",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="bible_versions", to="accounts.agent"
            ),
        ),
        migrations.AlterField(
            model_name="workflowrun",
            name="rollout_history",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="workflow_runs",
                to="accounts.rollouthistory",
            ),
        ),
        migrations.AlterField(
            model_name="actionrun",
            name="workflow_run",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT, related_name="action_runs", to="accounts.workflowrun"
            ),
        ),
    ]
