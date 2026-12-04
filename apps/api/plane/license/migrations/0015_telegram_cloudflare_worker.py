# Generated manually to match plane.license.models.telegram

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0014_ai_proxy"),
    ]

    operations = [
        migrations.AlterField(
            model_name="telegramsettings",
            name="delivery_mode",
            field=models.CharField(
                choices=[
                    ("webhook", "Webhook"),
                    ("polling", "Long polling"),
                    ("cloudflare_worker", "Cloudflare Worker"),
                ],
                default="webhook",
                max_length=24,
            ),
        ),
        migrations.AddField(
            model_name="telegramsettings",
            name="worker_url",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddField(
            model_name="telegramsettings",
            name="worker_api_key_encrypted",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="telegramsettings",
            name="worker_hmac_secret_encrypted",
            field=models.TextField(blank=True, default=""),
        ),
    ]
