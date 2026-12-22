# Generated manually to match plane.license.models.email_notification and plane.license.models.telegram

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0016_mcpsettings_backfill_default_scopes"),
    ]

    operations = [
        migrations.AddField(
            model_name="emailnotificationsettings",
            name="verbose_logging_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="telegramsettings",
            name="verbose_logging_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.CreateModel(
            name="SmtpDeliveryLog",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                (
                    "status",
                    models.CharField(
                        choices=[("sent", "Sent"), ("failed", "Failed")],
                        db_index=True,
                        default="sent",
                        max_length=16,
                    ),
                ),
                ("from_email", models.CharField(blank=True, default="", max_length=512)),
                ("to_emails", models.JSONField(blank=True, default=list)),
                ("cc_emails", models.JSONField(blank=True, default=list)),
                ("bcc_emails", models.JSONField(blank=True, default=list)),
                ("reply_to", models.JSONField(blank=True, default=list)),
                ("recipients_text", models.TextField(blank=True, default="")),
                ("subject", models.CharField(blank=True, default="", max_length=998)),
                ("body_text", models.TextField(blank=True, default="")),
                ("body_html", models.TextField(blank=True, default="")),
                ("body_truncated", models.BooleanField(default=False)),
                ("attachments", models.JSONField(blank=True, default=list)),
                ("smtp_host", models.CharField(blank=True, default="", max_length=255)),
                ("smtp_port", models.PositiveIntegerField(blank=True, null=True)),
                ("use_tls", models.BooleanField(default=False)),
                ("use_ssl", models.BooleanField(default=False)),
                ("source", models.CharField(blank=True, db_index=True, default="smtp", max_length=32)),
                ("error_message", models.TextField(blank=True, default="")),
                ("duration_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={
                "verbose_name": "SMTP delivery log",
                "verbose_name_plural": "SMTP delivery logs",
                "db_table": "smtp_delivery_logs",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="TelegramDeliveryLog",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("sent", "Sent"),
                            ("failed", "Failed"),
                            ("retry", "Retry"),
                            ("dead", "Dead"),
                            ("auth_error", "Auth error"),
                        ],
                        db_index=True,
                        default="sent",
                        max_length=16,
                    ),
                ),
                ("delivery_mode", models.CharField(blank=True, db_index=True, default="", max_length=24)),
                ("bot_username", models.CharField(blank=True, default="", max_length=128)),
                ("chat_id", models.BigIntegerField(db_index=True)),
                ("recipient_user_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("recipient_email", models.CharField(blank=True, default="", max_length=255)),
                ("recipient_username", models.CharField(blank=True, default="", max_length=255)),
                ("recipient_display", models.CharField(blank=True, default="", max_length=255)),
                ("event_type", models.CharField(blank=True, db_index=True, default="", max_length=64)),
                ("delivery_id", models.CharField(blank=True, default="", max_length=128)),
                ("parse_mode", models.CharField(blank=True, default="", max_length=32)),
                ("message_text", models.TextField(blank=True, default="")),
                ("payload", models.JSONField(blank=True, default=dict)),
                ("telegram_message_id", models.BigIntegerField(blank=True, null=True)),
                ("http_status", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("error_code", models.IntegerField(blank=True, null=True)),
                ("error_message", models.TextField(blank=True, default="")),
                ("proxy_used", models.BooleanField(default=False)),
                ("duration_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
            ],
            options={
                "verbose_name": "Telegram delivery log",
                "verbose_name_plural": "Telegram delivery logs",
                "db_table": "telegram_delivery_logs",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AddIndex(
            model_name="smtpdeliverylog",
            index=models.Index(fields=["status", "created_at"], name="smtp_delive_status_66f5a3_idx"),
        ),
        migrations.AddIndex(
            model_name="smtpdeliverylog",
            index=models.Index(fields=["source", "created_at"], name="smtp_delive_source_8e0f1c_idx"),
        ),
        migrations.AddIndex(
            model_name="telegramdeliverylog",
            index=models.Index(fields=["status", "created_at"], name="telegram_de_status_7b2d1a_idx"),
        ),
        migrations.AddIndex(
            model_name="telegramdeliverylog",
            index=models.Index(fields=["event_type", "created_at"], name="telegram_de_event_t_4c9e2b_idx"),
        ),
    ]
