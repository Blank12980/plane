# Generated manually to match plane.db.models.notification and plane.db.models.telegram

import uuid
import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models
import plane.db.models.notification


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0142_oauth_server"),
    ]

    operations = [
        migrations.AddField(
            model_name="usernotificationpreference",
            name="email_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="usernotificationpreference",
            name="telegram_enabled",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="usernotificationpreference",
            name="email_preferences",
            field=models.JSONField(
                blank=True,
                default=plane.db.models.notification.default_email_preferences,
            ),
        ),
        migrations.AddField(
            model_name="usernotificationpreference",
            name="telegram_preferences",
            field=models.JSONField(
                blank=True,
                default=plane.db.models.notification.default_telegram_preferences,
            ),
        ),
        migrations.AlterField(
            model_name="emailnotificationlog",
            name="triggered_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="triggered_emails",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="emailnotificationlog",
            name="event_type",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="emailnotificationlog",
            name="delivery_mode",
            field=models.CharField(default="batched", max_length=16),
        ),
        migrations.AddField(
            model_name="emailnotificationlog",
            name="deliver_after",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="emailnotificationlog",
            name="error_message",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddConstraint(
            model_name="usernotificationpreference",
            constraint=models.UniqueConstraint(
                condition=models.Q(("deleted_at__isnull", True), ("project__isnull", True), ("workspace__isnull", True)),
                fields=("user",),
                name="uniq_global_user_notif_pref",
            ),
        ),
        migrations.AddIndex(
            model_name="emailnotificationlog",
            index=models.Index(fields=["processed_at", "deliver_after"], name="email_notif_proc_deliv_idx"),
        ),
        migrations.CreateModel(
            name="UserTelegramLink",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("telegram_user_id", models.BigIntegerField(db_index=True, unique=True)),
                ("telegram_chat_id", models.BigIntegerField(db_index=True)),
                ("telegram_username", models.CharField(blank=True, default="", max_length=255)),
                ("first_name", models.CharField(blank=True, default="", max_length=255)),
                ("last_name", models.CharField(blank=True, default="", max_length=255)),
                ("language_code", models.CharField(blank=True, default="", max_length=16)),
                ("is_active", models.BooleanField(default=True)),
                ("linked_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("last_notified_at", models.DateTimeField(blank=True, null=True)),
                ("last_error", models.CharField(blank=True, default="", max_length=500)),
                ("consecutive_failures", models.PositiveSmallIntegerField(default=0)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="telegram_link",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "User Telegram Link",
                "verbose_name_plural": "User Telegram Links",
                "db_table": "user_telegram_links",
                "ordering": ("-linked_at",),
            },
        ),
        migrations.CreateModel(
            name="TelegramLinkToken",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("token_hash", models.CharField(db_index=True, max_length=64, unique=True)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("used_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="telegram_link_tokens",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "Telegram Link Token",
                "verbose_name_plural": "Telegram Link Tokens",
                "db_table": "telegram_link_tokens",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="TelegramNotificationLog",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("entity_identifier", models.UUIDField(blank=True, null=True)),
                ("entity_name", models.CharField(default="issue", max_length=255)),
                ("event_type", models.CharField(blank=True, default="", max_length=64)),
                ("delivery_mode", models.CharField(default="immediate", max_length=16)),
                ("deliver_after", models.DateTimeField(blank=True, null=True)),
                ("data", models.JSONField(blank=True, null=True)),
                ("processed_at", models.DateTimeField(blank=True, null=True)),
                ("sent_at", models.DateTimeField(blank=True, null=True)),
                ("error_message", models.CharField(blank=True, default="", max_length=500)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "project",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="telegram_notifications",
                        to="db.project",
                    ),
                ),
                (
                    "receiver",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="telegram_notifications",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "triggered_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="triggered_telegram_notifications",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="telegram_notifications",
                        to="db.workspace",
                    ),
                ),
            ],
            options={
                "verbose_name": "Telegram Notification Log",
                "verbose_name_plural": "Telegram Notification Logs",
                "db_table": "telegram_notification_logs",
                "ordering": ("-created_at",),
                "indexes": [
                    models.Index(fields=["processed_at", "receiver"], name="tg_notif_proc_recv_idx"),
                    models.Index(fields=["deliver_after", "processed_at"], name="tg_notif_deliver_idx"),
                    models.Index(fields=["sent_at"], name="tg_notif_sent_at_idx"),
                    models.Index(fields=["created_at"], name="tg_notif_created_at_idx"),
                ],
            },
        ),
    ]
