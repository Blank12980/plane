# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import time
from typing import Optional

# Django imports
from django.db.models import Q
from django.utils import timezone

# Module imports
from plane.db.models import DraftIssue, Issue, IssueActivity, Project, State
from plane.db.models.state import DEFAULT_STATES, StateGroup

STATUS_MODEL_MIGRATION_MARKER = "status_model_migration:in_progress_to_development"

VISIBLE_DEFAULT_STATES = [state for state in DEFAULT_STATES if state["group"] != StateGroup.TRIAGE.value]

LEGACY_STATE_RENAMES = (
    ("На ревью", "Ревью", None),
    ("На уточнении", "Уточнения", StateGroup.STARTED.value),
)


def _merge_state_into(
    source_state,
    target_state,
    *,
    using: Optional[str] = None,
    record_migration_activity: bool = False,
) -> list[str]:
    """Move all active issues, drafts, and default_state pointer from source_state into target_state."""
    issue_qs = Issue.objects.using(using) if using else Issue.objects
    draft_qs = DraftIssue.objects.using(using) if using else DraftIssue.objects
    project_qs = Project.objects.using(using) if using else Project.objects
    activity_qs = IssueActivity.objects.using(using) if using else IssueActivity.objects

    issues_to_move = list(
        issue_qs.filter(state_id=source_state.id, deleted_at__isnull=True).only(
            "id", "project_id", "workspace_id", "state_id"
        )
    )
    moved_issue_ids = [str(issue.id) for issue in issues_to_move]

    if record_migration_activity and issues_to_move:
        existing_issue_ids = set(
            activity_qs.filter(
                comment=STATUS_MODEL_MIGRATION_MARKER,
                old_identifier=source_state.id,
                issue_id__in=[issue.id for issue in issues_to_move],
            ).values_list("issue_id", flat=True)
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
            activity_qs.bulk_create(activities, batch_size=500)

    if issues_to_move:
        issue_qs.filter(state_id=source_state.id, deleted_at__isnull=True).update(state_id=target_state.id)

    draft_qs.filter(state_id=source_state.id, deleted_at__isnull=True).update(state_id=target_state.id)
    project_qs.filter(pk=source_state.project_id, default_state_id=source_state.id).update(
        default_state_id=target_state.id
    )

    source_state.default = False
    source_state.deleted_at = timezone.now()
    if using:
        source_state.save(using=using, update_fields=["default", "deleted_at", "updated_at"])
    else:
        source_state.save(update_fields=["default", "deleted_at", "updated_at"])

    return moved_issue_ids


def _get_active_states_by_name(project_id, *, using: Optional[str] = None) -> dict[str, State]:
    state_qs = State.objects.using(using) if using else State.objects
    return {
        state.name: state
        for state in state_qs.filter(project_id=project_id, deleted_at__isnull=True, is_triage=False)
    }


def migrate_project_to_default_status_model(
    project,
    *,
    migrate_in_progress: bool = True,
    rename_legacy: bool = True,
    align_sequences: bool = True,
    db_alias: Optional[str] = None,
) -> dict:
    """Idempotently align a project's states with the 7-state default status model."""
    state_qs = State.objects.using(db_alias) if db_alias else State.objects
    result = {
        "created": [],
        "renamed": [],
        "moved_issue_ids": [],
        "removed_states": [],
    }

    states_by_name = _get_active_states_by_name(project.id, using=db_alias)

    # 1. Rename legacy state names (or merge if target name already exists).
    if rename_legacy:
        for old_name, new_name, new_group in LEGACY_STATE_RENAMES:
            old_state = states_by_name.get(old_name)
            if old_state is None:
                continue
            target_state = states_by_name.get(new_name)
            if target_state is not None:
                moved = _merge_state_into(old_state, target_state, using=db_alias, record_migration_activity=False)
                result["removed_states"].append(old_name)
                result["moved_issue_ids"].extend(moved)
                states_by_name.pop(old_name, None)
            else:
                old_state.name = new_name
                update_fields = ["name", "slug", "updated_at"]
                if new_group is not None and old_state.group != new_group:
                    old_state.group = new_group
                    update_fields.append("group")
                if db_alias:
                    old_state.save(using=db_alias, update_fields=update_fields)
                else:
                    old_state.save(update_fields=update_fields)
                states_by_name.pop(old_name, None)
                states_by_name[new_name] = old_state
                result["renamed"].append(f"{old_name} -> {new_name}")

    has_default = any(state.default for state in states_by_name.values())

    # 2. Create any missing states from VISIBLE_DEFAULT_STATES.
    for spec in VISIBLE_DEFAULT_STATES:
        if spec["name"] in states_by_name:
            continue
        is_default = bool(spec.get("default", False)) and not has_default
        new_state = State(
            name=spec["name"],
            color=spec["color"],
            sequence=spec["sequence"],
            group=spec["group"],
            default=is_default,
            project_id=project.id,
            workspace_id=project.workspace_id,
        )
        if db_alias:
            new_state.save(using=db_alias)
        else:
            new_state.save()
        states_by_name[spec["name"]] = new_state
        result["created"].append(spec["name"])
        if is_default:
            has_default = True

    # 3. Align group & sequence for standard states (keep custom color/description).
    if align_sequences:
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
                if db_alias:
                    state.save(using=db_alias, update_fields=update_fields)
                else:
                    state.save(update_fields=update_fields)

    # 4. Move all issues/drafts/default_state from "В работе" (case-insensitive) into "Разработка".
    if migrate_in_progress:
        dev_state = states_by_name.get("Разработка")
        if dev_state is not None:
            in_progress_states = list(
                state_qs.filter(
                    project_id=project.id,
                    deleted_at__isnull=True,
                    is_triage=False,
                    name__iexact="В работе",
                ).exclude(pk=dev_state.id)
            )
            for old_state in in_progress_states:
                moved = _merge_state_into(
                    old_state,
                    dev_state,
                    using=db_alias,
                    record_migration_activity=True,
                )
                result["moved_issue_ids"].extend(moved)
                result["removed_states"].append(old_state.name)
                states_by_name.pop(old_state.name, None)

    # Ensure project still has at least one default state (fallback to Бэклог).
    if not any(state.default for state in states_by_name.values()):
        fallback = states_by_name.get("Бэклог") or next(iter(states_by_name.values()), None)
        if fallback is not None:
            fallback.default = True
            if db_alias:
                fallback.save(using=db_alias, update_fields=["default", "updated_at"])
            else:
                fallback.save(update_fields=["default", "updated_at"])

    return result


def copy_states_between_projects(source_project, target_project, *, actor=None) -> dict:
    """Copy active non-triage states from source_project into target_project without deleting existing states."""
    source_states = list(
        State.objects.filter(project_id=source_project.id, deleted_at__isnull=True, is_triage=False).order_by(
            "sequence"
        )
    )
    target_by_name = _get_active_states_by_name(target_project.id)
    has_default = any(state.default for state in target_by_name.values())

    created = []
    updated = []

    for src in source_states:
        existing = target_by_name.get(src.name)
        if existing is not None:
            changed = []
            for field in ("color", "group", "sequence", "description"):
                src_val = getattr(src, field)
                if getattr(existing, field) != src_val:
                    setattr(existing, field, src_val)
                    changed.append(field)
            if changed:
                changed.append("updated_at")
                existing.save(update_fields=changed)
                updated.append(existing.name)
        else:
            is_default = bool(src.default) and not has_default
            new_state = State(
                name=src.name,
                description=src.description,
                color=src.color,
                group=src.group,
                sequence=src.sequence,
                default=is_default,
                project_id=target_project.id,
                workspace_id=target_project.workspace_id,
                created_by=actor,
            )
            new_state.save()
            target_by_name[src.name] = new_state
            created.append(new_state.name)
            if is_default:
                has_default = True

    if not has_default and target_by_name:
        first_state = sorted(target_by_name.values(), key=lambda s: s.sequence)[0]
        first_state.default = True
        first_state.save(update_fields=["default", "updated_at"])

    return {"created": created, "updated": updated}


def collect_in_progress_migration_issues(
    *,
    workspace=None,
    include_live: bool = True,
    include_recorded: bool = True,
    extra_issue_ids: Optional[list[str]] = None,
) -> list[Issue]:
    """Return deduplicated active issues that are in 'В работе' or recorded as migrated from it."""
    if not include_live and not include_recorded and not extra_issue_ids:
        return []

    query = Q()
    if include_live:
        query |= Q(state__name__iexact="В работе", state__deleted_at__isnull=True, state__is_triage=False)
    if include_recorded:
        recorded_ids = IssueActivity.objects.filter(
            comment=STATUS_MODEL_MIGRATION_MARKER,
            issue__isnull=False,
        ).values_list("issue_id", flat=True)
        query |= Q(id__in=recorded_ids)
    if extra_issue_ids:
        query |= Q(id__in=extra_issue_ids)

    qs = (
        Issue.objects.filter(deleted_at__isnull=True)
        .filter(query)
        .select_related("project", "workspace", "state")
        .distinct()
        .order_by("workspace__slug", "project__identifier", "sequence_id")
    )
    if workspace is not None:
        qs = qs.filter(workspace_id=workspace.id)

    return list(qs)


def format_issue_link(
    issue: Issue,
    *,
    base_url: str,
    workspace_slug_override: Optional[str] = None,
) -> str:
    slug = (workspace_slug_override or issue.workspace.slug).strip().strip("/")
    base = base_url.rstrip("/")
    return f"{base}/{slug}/browse/{issue.project.identifier}-{issue.sequence_id}/"
