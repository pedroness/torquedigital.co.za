import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounts", "0011_agent_users_and_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="agent",
            name="user",
            field=models.OneToOneField(
                editable=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="agent",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AlterField(
            model_name="actionrun",
            name="idempotency_key",
            field=models.CharField(
                default=uuid.uuid4,
                help_text="Propagated to operations with side effects (e.g. invoice creation).",
                max_length=200,
                unique=True,
            ),
        ),
    ]
