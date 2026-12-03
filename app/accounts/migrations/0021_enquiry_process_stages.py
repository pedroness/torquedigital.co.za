from django.db import migrations, models

FORWARD = {
    "assessment": "implementation_roadmap",
    "tailored_quote": "quote",
}
BACKWARD = {
    "application_review": "enquiry",
    "discovery_call": "enquiry",
    "implementation_roadmap": "assessment",
    "quote": "tailored_quote",
}


def _remap(mapping):
    def run(apps, schema_editor):
        ProjectApplication = apps.get_model("accounts", "ProjectApplication")
        for old, new in mapping.items():
            ProjectApplication.objects.filter(process_status=old).update(process_status=new)

    return run


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0020_enquiry_process_status"),
    ]

    operations = [
        migrations.AlterField(
            model_name="projectapplication",
            name="process_status",
            field=models.CharField(
                choices=[
                    ("enquiry", "Enquiry"),
                    ("application_review", "Application Review"),
                    ("discovery_call", "15min Discovery Call"),
                    ("implementation_roadmap", "Define Implementation Road Map"),
                    ("quote", "Quote"),
                    ("rolled_out", "Rolled out"),
                ],
                default="enquiry",
                max_length=32,
            ),
        ),
        migrations.RunPython(_remap(FORWARD), _remap(BACKWARD)),
    ]
