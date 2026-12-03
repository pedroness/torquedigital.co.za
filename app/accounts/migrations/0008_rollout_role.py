from django.db import migrations

ROLLOUT_GROUP_NAME = "rollout"
ADMIN_USERNAME = "admin"


def add_rollout_role(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("auth", "User")
    ClientProfile = apps.get_model("accounts", "ClientProfile")

    group, _ = Group.objects.get_or_create(name=ROLLOUT_GROUP_NAME)
    user = User.objects.filter(username=ADMIN_USERNAME).first()
    if user is None:
        return
    user.groups.add(group)
    ClientProfile.objects.get_or_create(
        user=user,
        defaults={"name": user.username},
    )


def remove_rollout_role(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model("auth", "User")
    group = Group.objects.filter(name=ROLLOUT_GROUP_NAME).first()
    if group is None:
        return
    user = User.objects.filter(username=ADMIN_USERNAME).first()
    if user is not None:
        user.groups.remove(group)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0007_enquiry_form_agent_webhook_label"),
    ]

    operations = [
        migrations.RunPython(add_rollout_role, remove_rollout_role),
    ]
