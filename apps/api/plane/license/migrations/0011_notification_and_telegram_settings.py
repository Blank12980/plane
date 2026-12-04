# Generated manually to match plane.license.models.telegram and plane.license.models.email_notification

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0010_oauth_server"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="EmailNotificationSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("enabled", models.BooleanField(default=True)),
                ("default_user_enabled", models.BooleanField(default=True)),
                ("allow_immediate_delivery", models.BooleanField(default=True)),
                ("batch_interval_minutes", models.PositiveSmallIntegerField(default=5)),
                ("include_comment_body", models.BooleanField(default=True)),
                ("rate_limit_per_user_per_hour", models.PositiveIntegerField(default=60)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Email notification settings",
                "verbose_name_plural": "Email notification settings",
                "db_table": "email_notification_settings",
            },
        ),
        migrations.CreateModel(
            name="TelegramSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("enabled", models.BooleanField(default=False)),
                ("bot_token_encrypted", models.TextField(blank=True, default="")),
                ("bot_username", models.CharField(blank=True, default="", max_length=128)),
                ("bot_display_name", models.CharField(blank=True, default="", max_length=255)),
                (
                    "delivery_mode",
                    models.CharField(
                        choices=[("webhook", "Webhook"), ("polling", "Long polling")],
                        default="webhook",
                        max_length=16,
                    ),
                ),
                ("webhook_secret_encrypted", models.TextField(blank=True, default="")),
                ("webhook_url", models.CharField(blank=True, default="", max_length=500)),
                ("webhook_registered_at", models.DateTimeField(blank=True, null=True)),
                ("default_user_enabled", models.BooleanField(default=False)),
                ("allow_user_linking", models.BooleanField(default=True)),
                ("allow_immediate_delivery", models.BooleanField(default=True)),
                ("include_comment_body_allowed", models.BooleanField(default=True)),
                ("rate_limit_per_user_per_minute", models.PositiveIntegerField(default=20)),
                ("last_polling_offset", models.BigIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Telegram settings",
                "verbose_name_plural": "Telegram settings",
                "db_table": "telegram_settings",
            },
        ),
    ]
