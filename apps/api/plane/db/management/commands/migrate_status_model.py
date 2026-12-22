# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from pathlib import Path

# Django imports
from django.conf import settings
from django.core.cache import cache
from django.core.management import BaseCommand, CommandError
from django.db import transaction

# Module imports
from plane.db.models import Project, Workspace, WorkspaceSlugAlias
from plane.utils.status_model import (
    collect_in_progress_migration_issues,
    format_issue_link,
    migrate_project_to_default_status_model,
)
from plane.utils.workspace_slug import normalize_workspace_slug


class Command(BaseCommand):
    help = (
        "Migrate active projects to the 7-state default status model "
        "('Бэклог', 'Дизайн', 'Разработка', 'Тестирование', 'Ревью', 'Уточнения', 'Готово'), "
        "move tasks from 'В работе' to 'Разработка', and export the list of links."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--workspace",
            type=str,
            default=None,
            help="Scope migration/export to a workspace slug or active alias.",
        )
        parser.add_argument(
            "--base-url",
            type=str,
            default=None,
            help="Base URL for exported task links (defaults to settings.WEB_URL or https://plane.gizmostudio.ru).",
        )
        parser.add_argument(
            "--workspace-slug-override",
            type=str,
            default=None,
            help="Override workspace slug in exported links (e.g. gizmo).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview changes and exported links without modifying the database.",
        )
        parser.add_argument(
            "--export-only",
            action="store_true",
            help="Export task links without running status model migration.",
        )
        parser.add_argument(
            "--output",
            type=str,
            default=None,
            help="Write exported links (UTF-8) to the specified file path.",
        )
        parser.add_argument(
            "--format",
            dest="output_format",
            choices=["links", "markdown"],
            default="links",
            help="Output format for exported tasks: 'links' or 'markdown'.",
        )

    def _resolve_workspace(self, raw_slug: str) -> Workspace:
        slug = normalize_workspace_slug(raw_slug)
        workspace = Workspace.objects.filter(slug__iexact=slug).first()
        if workspace is not None:
            return workspace

        alias = (
            WorkspaceSlugAlias.objects.filter(
                slug__iexact=slug,
                is_active=True,
                deleted_at__isnull=True,
                workspace__deleted_at__isnull=True,
            )
            .select_related("workspace")
            .first()
        )
        if alias is not None:
            return alias.workspace

        raise CommandError(f"Workspace '{raw_slug}' not found (checked primary slugs and active aliases).")

    def handle(self, *args, **options):
        workspace_arg = options.get("workspace")
        base_url = (
            options.get("base_url") or getattr(settings, "WEB_URL", "") or "https://plane.gizmostudio.ru"
        ).strip()
        slug_override = options.get("workspace_slug_override")
        dry_run = bool(options.get("dry_run"))
        export_only = bool(options.get("export_only"))
        output_path = options.get("output")
        output_format = options.get("output_format") or "links"

        workspace = self._resolve_workspace(workspace_arg) if workspace_arg else None

        projects_qs = Project.objects.filter(deleted_at__isnull=True).select_related("workspace")
        if workspace is not None:
            projects_qs = projects_qs.filter(workspace_id=workspace.id)

        pre_issues = collect_in_progress_migration_issues(
            workspace=workspace,
            include_live=True,
            include_recorded=True,
        )

        moved_issue_ids: list[str] = []
        created_count = 0
        renamed_count = 0
        removed_count = 0
        touched_workspace_slugs: set[str] = set()

        if not dry_run and not export_only:
            with transaction.atomic():
                for project in projects_qs.iterator():
                    summary = migrate_project_to_default_status_model(
                        project,
                        migrate_in_progress=True,
                        rename_legacy=True,
                        align_sequences=True,
                    )
                    created_count += len(summary["created"])
                    renamed_count += len(summary["renamed"])
                    removed_count += len(summary["removed_states"])
                    moved_issue_ids.extend(summary["moved_issue_ids"])
                    touched_workspace_slugs.add(project.workspace.slug)

            if touched_workspace_slugs:
                try:
                    cache.delete_many([f"workspaces/{slug}/states/" for slug in touched_workspace_slugs])
                except Exception as exc:
                    self.stderr.write(f"[migrate_status_model] warning: failed to invalidate state cache: {exc}")

            issues = collect_in_progress_migration_issues(
                workspace=workspace,
                include_live=False,
                include_recorded=True,
                extra_issue_ids=moved_issue_ids,
            )
        else:
            issues = pre_issues

        lines: list[str] = []
        for issue in issues:
            url = format_issue_link(
                issue,
                base_url=base_url,
                workspace_slug_override=slug_override,
            )
            if output_format == "markdown":
                lines.append(f"- [{issue.project.identifier}-{issue.sequence_id} {issue.name}]({url})")
            else:
                lines.append(url)

        rendered = "\n".join(lines)
        if lines:
            self.stdout.write(rendered)

        if output_path:
            target = Path(output_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text((rendered + "\n") if lines else "", encoding="utf-8")

        mode = "dry-run" if dry_run else ("export-only" if export_only else "applied")
        self.stderr.write(
            f"[migrate_status_model] mode={mode} workspace={workspace.slug if workspace else 'ALL'} "
            f"projects={projects_qs.count()} created_states={created_count} renamed_states={renamed_count} "
            f"removed_states={removed_count} newly_moved={len(set(moved_issue_ids))} exported_links={len(lines)}"
        )
