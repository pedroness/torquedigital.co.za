from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("proposals", "0001_initial"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="signedproposal",
            name="document_html",
        ),
        migrations.AddField(
            model_name="signedproposal",
            name="pdf",
            field=models.BinaryField(default=b""),
            preserve_default=False,
        ),
    ]
