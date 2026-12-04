# Generated manually to match plane.db.models.api.APIActivityLog

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0143_notification_channels_and_telegram"),
    ]

    operations = [
        migrations.AddField(
            model_name="apiactivitylog",
            name="mcp_tool",
            field=models.CharField(blank=True, db_index=True, max_length=128, null=True),
        ),
        migrations.AddField(
            model_name="apiactivitylog",
            name="token_source",
            field=models.CharField(blank=True, db_index=True, max_length=16, null=True),
        ),
        migrations.AddField(
            model_name="apiactivitylog",
            name="duration_ms",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddIndex(
            model_name="apiactivitylog",
            index=models.Index(fields=["-created_at"], name="api_activity_created_idx"),
        ),
        migrations.AddIndex(
            model_name="apiactivitylog",
            index=models.Index(fields=["mcp_tool", "-created_at"], name="api_activity_mcp_tool_idx"),
        ),
    ]
