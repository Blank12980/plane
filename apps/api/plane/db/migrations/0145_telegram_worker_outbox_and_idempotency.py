# Generated manually to match plane.db.models.telegram

import uuid
from django.db import migrations, models


def _backfill_outbox_fields(apps, schema_editor):
    TelegramNotificationLog = apps.get_model("db", "TelegramNotificationLog")
    batch = []
    for row in TelegramNotificationLog.objects.all().only("id", "sent_at").iterator(chunk_size=500):
        row.delivery_id = uuid.uuid4()
        row.state = "sent" if row.sent_at is not None else "pending"
        batch.append(row)
        if len(batch) >= 500:
            TelegramNotificationLog.objects.bulk_update(batch, ["delivery_id", "state"])
            batch.clear()
    if batch:
        TelegramNotificationLog.objects.bulk_update(batch, ["delivery_id", "state"])


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0144_api_activity_log_mcp_fields"),
    ]

    operations = [
        migrations.CreateModel(
            name="TelegramBotIdempotency",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("idempotency_key", models.CharField(db_index=True, max_length=128, unique=True)),
                ("request_hash", models.CharField(max_length=64)),
                ("result", models.JSONField(default=dict)),
                ("expires_at", models.DateTimeField(db_index=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "Telegram Bot Idempotency",
                "verbose_name_plural": "Telegram Bot Idempotency Records",
                "db_table": "bot_idempotency",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AddField(
            model_name="telegramnotificationlog",
            name="delivery_id",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="telegramnotificationlog",
            name="state",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("sent", "Sent"),
                    ("dead", "Dead"),
                    ("cancelled", "Cancelled"),
                ],
                db_index=True,
                default="pending",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="telegramnotificationlog",
            name="attempts",
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="telegramnotificationlog",
            name="next_attempt_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="telegramnotificationlog",
            name="lease_until",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.RunPython(_backfill_outbox_fields, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="telegramnotificationlog",
            name="delivery_id",
            field=models.UUIDField(db_index=True, default=uuid.uuid4, unique=True),
        ),
        migrations.AddIndex(
            model_name="telegramnotificationlog",
            index=models.Index(fields=["state", "next_attempt_at", "lease_until"], name="tg_notif_outbox_idx"),
        ),
    ]
