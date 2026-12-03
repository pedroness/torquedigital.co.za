from django.contrib.auth.hashers import make_password
from django.db import migrations

ADMIN_GROUP_NAME = "Admin"


def create_smtp_admin(apps, schema_editor):
    User = apps.get_model("auth", "User")
    Group = apps.get_model("auth", "Group")
    user, _created = User.objects.get_or_create(
        username="smtp-admin",
        defaults={
            "is_staff": True,
            "is_superuser": True,
            "is_active": True,
        },
    )
    user.is_staff = True
    user.is_superuser = True
    user.is_active = True
    # The password lives in the Grok Bot vault (login id 7524327) and is not
    # available here, so this account is created without a usable password.
    # An administrator sets it later on the Users page.
    if not user.password:
        user.password = make_password(None)
    user.save()
    group, _ = Group.objects.get_or_create(name=ADMIN_GROUP_NAME)
    user.groups.add(group)


def remove_smtp_admin(apps, schema_editor):
    User = apps.get_model("auth", "User")
    User.objects.filter(username="smtp-admin").delete()


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0003_smtp_config"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(create_smtp_admin, remove_smtp_admin),
    ]
