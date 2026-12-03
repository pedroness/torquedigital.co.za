# Agent type: name, description, and a shared initial inception workflow set.
# Agent.agent_type links to it. Agent.role stays as a text field.

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0012_spec_constraints"),
    ]

    operations = [
        migrations.CreateModel(
            name="AgentType",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=200, unique=True)),
                ("description", models.TextField(blank=True)),
            ],
            options={"ordering": ["name"], "verbose_name": "agent type"},
        ),
        migrations.CreateModel(
            name="AgentTypeInceptionWorkflow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "agent_type",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="inception_links",
                        to="accounts.agenttype",
                    ),
                ),
                (
                    "workflow",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="agent_type_links",
                        to="accounts.workflow",
                    ),
                ),
            ],
            options={"verbose_name": "agent type inception workflow"},
        ),
        migrations.AddConstraint(
            model_name="agenttypeinceptionworkflow",
            constraint=models.UniqueConstraint(
                fields=("agent_type", "workflow"), name="uq_agent_type_inception_workflow"
            ),
        ),
        migrations.AddField(
            model_name="agenttype",
            name="inception_workflows",
            field=models.ManyToManyField(
                blank=True,
                help_text="The initial inception set triggered when an agent of this type is onboarded.",
                related_name="agent_types",
                through="accounts.AgentTypeInceptionWorkflow",
                to="accounts.workflow",
            ),
        ),
        migrations.AddField(
            model_name="agent",
            name="agent_type",
            field=models.ForeignKey(
                blank=True,
                help_text="The agent type whose initial inception set Onboard triggers.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="agents",
                to="accounts.agenttype",
            ),
        ),
        migrations.AlterField(
            model_name="agent",
            name="role",
            field=models.CharField(
                help_text="Job role (e.g. Operations). This is not the Django agent group, and not the agent type.",
                max_length=200,
            ),
        ),
        migrations.AlterField(
            model_name="agent",
            name="implementation_plan",
            field=models.TextField(
                blank=True,
                help_text=(
                    "The inception instructions. Originally sourced from the agent type's initial "
                    "inception set, then updated individually for this agent."
                ),
            ),
        ),
        migrations.AlterField(
            model_name="workflow",
            name="workflow_type",
            field=models.CharField(
                choices=[
                    ("standard", "Standard"),
                    ("inception", "Inception (triggered on inception)"),
                ],
                default="standard",
                help_text=(
                    "Inception workflows form an agent type's initial inception set. They are "
                    "triggered when an administrator presses Onboard for an agent of that type."
                ),
                max_length=30,
            ),
        ),
    ]
