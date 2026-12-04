# Generated manually to match plane.license.models.telegram

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0012_ai_management_and_logs"),
    ]

    operations = [
        migrations.AddField(
            model_name="telegramsettings",
            name="proxy_url_encrypted",
            field=models.TextField(blank=True, default=""),
        ),
    ]
