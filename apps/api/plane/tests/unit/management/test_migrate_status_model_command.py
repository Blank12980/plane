# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from io import StringIO

import pytest
from django.core.management import call_command

from plane.db.models import Issue, IssueActivity, Project, State, WorkspaceSlugAlias
from plane.db.models.state import StateGroup
from plane.utils.status_model import STATUS_MODEL_MIGRATION_MARKER


@pytest.mark.unit
@pytest.mark.django_db
class TestMigrateStatusModelCommand:
    def test_dry_run_apply_and_post_migration_export(self, workspace, create_user, tmp_path):
        WorkspaceSlugAlias.objects.create(workspace=workspace, slug="pm-bogatyreva", is_active=True)
        project = Project.objects.create(name="Tracker", identifier="TRACKER", workspace=workspace)
        in_progress = State.objects.create(
            name="В работе",
            color="#F59E0B",
            sequence=35000,
            group=StateGroup.STARTED.value,
            project=project,
            workspace=workspace,
        )
        issue = Issue.objects.create(
            name="Migrate task",
            project=project,
            workspace=workspace,
            state=in_progress,
            sequence_id=7,
            created_by=create_user,
        )

        # Dry run outputs links without modifying DB
        dry_out = StringIO()
        call_command(
            "migrate_status_model",
            workspace="pm-bogatyreva",
            base_url="https://plane.gizmostudio.ru",
            workspace_slug_override="gizmo",
            dry_run=True,
            stdout=dry_out,
        )
        assert dry_out.getvalue().strip() == "https://plane.gizmostudio.ru/gizmo/browse/TRACKER-7/"
        assert State.objects.filter(pk=in_progress.id).exists()

        # Live apply migrates state and writes output file
        out_file = tmp_path / "alice-links.txt"
        apply_out = StringIO()
        call_command(
            "migrate_status_model",
            workspace=workspace.slug,
            base_url="https://plane.gizmostudio.ru",
            workspace_slug_override="gizmo",
            output=str(out_file),
            stdout=apply_out,
        )
        assert out_file.read_text(encoding="utf-8").strip() == "https://plane.gizmostudio.ru/gizmo/browse/TRACKER-7/"
        assert not State.objects.filter(pk=in_progress.id).exists()
        assert IssueActivity.objects.filter(issue_id=issue.id, comment=STATUS_MODEL_MIGRATION_MARKER).exists()

        # Export-only still recovers exact list from IssueActivity marker in markdown format
        export_out = StringIO()
        call_command(
            "migrate_status_model",
            workspace=workspace.slug,
            base_url="https://plane.gizmostudio.ru",
            workspace_slug_override="gizmo",
            export_only=True,
            format="markdown",
            stdout=export_out,
        )
        assert (
            export_out.getvalue().strip()
            == "- [TRACKER-7 Migrate task](https://plane.gizmostudio.ru/gizmo/browse/TRACKER-7/)"
        )
