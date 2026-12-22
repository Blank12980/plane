# Generated manually to match plane.db.models.workspace.WorkspaceSlugAlias and new default status model

import time
import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
from django.db.models.functions import Lower
from django.template.defaultfilters import slugify
from django.utils import timezone

from plane.db.models.workspace import slug_validator

STATUS_MODEL_MIGRATION_MARKER = "status_model_migration:in_progress_to_development"

VISIBLE_DEFAULT_STATES = [
    {
        "name": "Бэклог",
        "color": "#60646C",
        "sequence": 15000,
        "group": "backlog",
        "default": True,
    },
    {
        "name": "Дизайн",
        "color": "#EC4899",
        "sequence": 20000,
        "group": "started",
        "default": False,
    },
    {
        "name": "Разработка",
        "color": "#F59E0B",
        "sequence": 30000,
        "group": "started",
        "default": False,
    },
    {
        "name": "Тестирование",
        "color": "#06B6D4",
        "sequence": 40000,
        "group": "started",
        "default": False,
    },
    {
        "name": "Ревью",
        "color": "#8B5CF6",
        "sequence": 50000,
        "group": "started",
        "default": False,
    },
    {
        "name": "Уточнения",
        "color": "#3F76FF",
        "sequence": 60000,
        "group": "started",
        "default": False,
    },
    {
        "name": "Готово",
        "color": "#46A758",
        "sequence": 70000,
        "group": "completed",
        "default": False,
    },
]

LEGACY_STATE_RENAMES = (
    ("На ревью", "Ревью", None),
    ("На уточнении", "Уточнения", "started"),
)


def _merge_state_into(
    Issue,
    DraftIssue,
    Project,
    IssueActivity,
    db_alias,
    source_state,
    target_state,
    *,
    record_migration_activity=False,
):
    now = timezone.now()
    issues_to_move = list(
        Issue._default_manager.using(db_alias)
        .filter(state_id=source_state.id, deleted_at__isnull=True)
        .only("id", "project_id", "workspace_id", "state_id")
    )

    if record_migration_activity and issues_to_move:
        existing_issue_ids = set(
            IssueActivity._default_manager.using(db_alias)
            .filter(
                comment=STATUS_MODEL_MIGRATION_MARKER,
                old_identifier=source_state.id,
                issue_id__in=[issue.id for issue in issues_to_move],
            )
            .values_list("issue_id", flat=True)
        )
        now_epoch = time.time()
        activities = [
            IssueActivity(
                issue_id=issue.id,
                actor=None,
                verb="updated",
                field="state",
                old_value=source_state.name,
                new_value=target_state.name,
                old_identifier=source_state.id,
                new_identifier=target_state.id,
                comment=STATUS_MODEL_MIGRATION_MARKER,
                project_id=issue.project_id,
                workspace_id=issue.workspace_id,
                epoch=now_epoch,
            )
            for issue in issues_to_move
            if issue.id not in existing_issue_ids
        ]
        if activities:
            IssueActivity._default_manager.using(db_alias).bulk_create(activities, batch_size=500)

    if issues_to_move:
        Issue._default_manager.using(db_alias).filter(state_id=source_state.id, deleted_at__isnull=True).update(
            state_id=target_state.id
        )

    DraftIssue._default_manager.using(db_alias).filter(state_id=source_state.id, deleted_at__isnull=True).update(
        state_id=target_state.id
    )
    Project._default_manager.using(db_alias).filter(pk=source_state.project_id, default_state_id=source_state.id).update(
        default_state_id=target_state.id
    )

    source_state.default = False
    source_state.deleted_at = now
    source_state.save(using=db_alias, update_fields=["default", "deleted_at", "updated_at"])


def apply_new_status_model(apps, schema_editor):
    Project = apps.get_model("db", "Project")
    State = apps.get_model("db", "State")
    Issue = apps.get_model("db", "Issue")
    DraftIssue = apps.get_model("db", "DraftIssue")
    IssueActivity = apps.get_model("db", "IssueActivity")
    db_alias = schema_editor.connection.alias

    for project in Project._default_manager.using(db_alias).filter(deleted_at__isnull=True).iterator():
        states_by_name = {
            state.name: state
            for state in State._default_manager.using(db_alias).filter(
                project_id=project.id,
                deleted_at__isnull=True,
                is_triage=False,
            )
        }

        for old_name, new_name, new_group in LEGACY_STATE_RENAMES:
            old_state = states_by_name.get(old_name)
            if old_state is None:
                continue
            target_state = states_by_name.get(new_name)
            if target_state is not None:
                _merge_state_into(
                    Issue,
                    DraftIssue,
                    Project,
                    IssueActivity,
                    db_alias,
                    old_state,
                    target_state,
                    record_migration_activity=False,
                )
                states_by_name.pop(old_name, None)
            else:
                old_state.name = new_name
                old_state.slug = slugify(new_name)
                update_fields = ["name", "slug", "updated_at"]
                if new_group is not None and old_state.group != new_group:
                    old_state.group = new_group
                    update_fields.append("group")
                old_state.save(using=db_alias, update_fields=update_fields)
                states_by_name.pop(old_name, None)
                states_by_name[new_name] = old_state

        has_default = any(state.default for state in states_by_name.values())

        for spec in VISIBLE_DEFAULT_STATES:
            if spec["name"] in states_by_name:
                continue
            is_default = bool(spec["default"]) and not has_default
            new_state = State._default_manager.using(db_alias).create(
                name=spec["name"],
                slug=slugify(spec["name"]),
                color=spec["color"],
                sequence=spec["sequence"],
                group=spec["group"],
                default=is_default,
                is_triage=False,
                project_id=project.id,
                workspace_id=project.workspace_id,
            )
            states_by_name[spec["name"]] = new_state
            if is_default:
                has_default = True

        for spec in VISIBLE_DEFAULT_STATES:
            state = states_by_name.get(spec["name"])
            if state is None:
                continue
            update_fields = []
            if state.group != spec["group"]:
                state.group = spec["group"]
                update_fields.append("group")
            if state.sequence != spec["sequence"]:
                state.sequence = spec["sequence"]
                update_fields.append("sequence")
            if update_fields:
                update_fields.append("updated_at")
                state.save(using=db_alias, update_fields=update_fields)

        dev_state = states_by_name.get("Разработка")
        if dev_state is not None:
            in_progress_states = list(
                State._default_manager.using(db_alias)
                .filter(
                    project_id=project.id,
                    deleted_at__isnull=True,
                    is_triage=False,
                    name__iexact="В работе",
                )
                .exclude(pk=dev_state.id)
            )
            for old_state in in_progress_states:
                _merge_state_into(
                    Issue,
                    DraftIssue,
                    Project,
                    IssueActivity,
                    db_alias,
                    old_state,
                    dev_state,
                    record_migration_activity=True,
                )
                states_by_name.pop(old_state.name, None)

        if not any(state.default for state in states_by_name.values()):
            fallback = states_by_name.get("Бэклог") or next(iter(states_by_name.values()), None)
            if fallback is not None:
                fallback.default = True
                fallback.save(using=db_alias, update_fields=["default", "updated_at"])


class Migration(migrations.Migration):

    dependencies = [
        ("db", "0145_telegram_worker_outbox_and_idempotency"),
    ]

    operations = [
        migrations.CreateModel(
            name="WorkspaceSlugAlias",
            fields=[
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Created At")),
                ("updated_at", models.DateTimeField(auto_now=True, verbose_name="Last Modified At")),
                ("deleted_at", models.DateTimeField(blank=True, null=True, verbose_name="Deleted At")),
                (
                    "id",
                    models.UUIDField(
                        db_index=True,
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                        unique=True,
                    ),
                ),
                ("slug", models.SlugField(max_length=48, validators=[slug_validator])),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="%(class)s_created_by",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Created By",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="%(class)s_updated_by",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Last Modified By",
                    ),
                ),
                (
                    "workspace",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="slug_aliases",
                        to="db.workspace",
                    ),
                ),
            ],
            options={
                "verbose_name": "Workspace Slug Alias",
                "verbose_name_plural": "Workspace Slug Aliases",
                "db_table": "workspace_slug_aliases",
                "ordering": ("-created_at",),
            },
        ),
        migrations.AddConstraint(
            model_name="workspaceslugalias",
            constraint=models.UniqueConstraint(
                Lower("slug"),
                condition=models.Q(("deleted_at__isnull", True)),
                name="workspace_slug_alias_unique_lower_slug_active",
            ),
        ),
        migrations.RunPython(apply_new_status_model, migrations.RunPython.noop),
    ]
