# Data migration for the spec:
# - create the "agent" Django role (auth Group), like the "rollout" group;
# - give every existing agent its own Django user in that group, with a
#   unique username derived from the agent name (never "admin") and an
#   unusable password;
# - link AdminChange.admin to the user whose username was recorded, keeping
#   the username snapshot (records whose user no longer exists keep only it);
# - give existing action runs an idempotency key.

import uuid

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations
from django.utils.text import slugify

AGENT_GROUP_NAME = "agent"
RESERVED = {"admin"}


def _username(User, name):
    base = slugify(name or "").replace("-", ".") or "agent"
    if base in RESERVED:
        base = f"{base}.agent"
    base = base[:140]
    candidate, n = base, 1
    while candidate in RESERVED or User.objects.filter(username__iexact=candidate).exists():
        n += 1
        candidate = f"{base}.{n}"
    return candidate


def forwards(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    Agent = apps.get_model("accounts", "Agent")
    AdminChange = apps.get_model("accounts", "AdminChange")
    ActionRun = apps.get_model("accounts", "ActionRun")
    ClientProfile = apps.get_model("accounts", "ClientProfile")

    group, _ = Group.objects.get_or_create(name=AGENT_GROUP_NAME)
    linked = 0
    for agent in Agent.objects.filter(user__isnull=True).order_by("name", "id"):
        parts = (agent.name or "").split()
        user = User.objects.create(
            username=_username(User, agent.name),
            first_name=(parts[0] if parts else "")[:150],
            last_name=" ".join(parts[1:])[:150],
            password=make_password(None),  # unusable
            is_active=True,
        )
        user.groups.add(group)
        ClientProfile.objects.get_or_create(user=user, defaults={"name": agent.name})
        agent.user = user
        agent.save(update_fields=["user"])
        linked += 1
    if linked:
        print(f"\n  Linked {linked} existing agent(s) to new Django users in the '{AGENT_GROUP_NAME}' role.")

    for change in AdminChange.objects.filter(admin__isnull=True).exclude(admin_username=""):
        user = User.objects.filter(username=change.admin_username).first()
        if user is not None:
            change.admin = user
            change.save(update_fields=["admin"])

    for run in ActionRun.objects.filter(idempotency_key__isnull=True):
        run.idempotency_key = str(uuid.uuid4())
        run.save(update_fields=["idempotency_key"])


def backwards(apps, schema_editor):
    # Users are left in place on reverse; only the links are dropped by 0010's reverse.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0010_spec_models"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
