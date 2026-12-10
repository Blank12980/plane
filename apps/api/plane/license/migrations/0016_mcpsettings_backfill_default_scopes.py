# Generated manually to backfill user:settings and workspace:admin into existing McpSettings rows

from django.db import migrations

CANONICAL_SCOPE_ORDER = (
    "read",
    "issues:write",
    "issues:delete",
    "comments:write",
    "worklogs:write",
    "tags:write",
    "cycles:write",
    "modules:write",
    "intake:write",
    "user:settings",
    "workspace:admin",
    "instance:admin",
)


def backfill_default_mcp_scopes(apps, schema_editor):
    McpSettings = apps.get_model("license", "McpSettings")
    for row in McpSettings.objects.all():
        current = list(row.allowed_scopes or [])
        updated = set(current) | {"user:settings", "workspace:admin"}
        ordered = [scope for scope in CANONICAL_SCOPE_ORDER if scope in updated]
        extras = [scope for scope in current if scope not in CANONICAL_SCOPE_ORDER]
        next_scopes = [*ordered, *extras]
        if next_scopes != current:
            row.allowed_scopes = next_scopes
            row.save(update_fields=["allowed_scopes"])


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0015_telegram_cloudflare_worker"),
    ]

    operations = [
        migrations.RunPython(backfill_default_mcp_scopes, migrations.RunPython.noop),
    ]
