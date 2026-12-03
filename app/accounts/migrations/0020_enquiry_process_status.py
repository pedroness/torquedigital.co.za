from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0019_rollout_templates"),
    ]

    operations = [
        migrations.AddField(
            model_name="projectapplication",
            name="process_status",
            field=models.CharField(
                choices=[
                    ("enquiry", "Enquiry"),
                    ("assessment", "Assessment"),
                    ("tailored_quote", "Tailored quote"),
                    ("rolled_out", "Rolled out"),
                ],
                default="enquiry",
                max_length=32,
            ),
        ),
    ]
