# Generated manually to match plane.license.models.ai

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0013_telegram_proxy"),
    ]

    operations = [
        migrations.AddField(
            model_name="aiprovider",
            name="proxy_url_encrypted",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="aimodel",
            name="proxy_mode",
            field=models.CharField(
                choices=[
                    ("inherit", "Inherit from provider"),
                    ("direct", "Direct (no proxy)"),
                    ("custom", "Custom proxy"),
                ],
                default="inherit",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="aimodel",
            name="proxy_url_encrypted",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="airequestlog",
            name="proxy_source",
            field=models.CharField(blank=True, default="direct", max_length=16),
        ),
        migrations.AddField(
            model_name="airequestlog",
            name="proxy_url_masked",
            field=models.CharField(blank=True, default="", max_length=512),
        ),
    ]
