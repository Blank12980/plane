# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from importlib import import_module
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection

from plane.db.models import DraftIssue, Issue, IssueActivity, Project, State
from plane.db.models.state import DEFAULT_STATES, StateGroup
from plane.utils.status_model import STATUS_MODEL_MIGRATION_MARKER


@pytest.mark.unit
class TestDefaultStates:
    def test_visible_default_task_states(self):
        visible = [state for state in DEFAULT_STATES if state["group"] != StateGroup.TRIAGE.value]

        assert [state["name"] for state in visible] == [
            "Бэклог",
            "Дизайн",
            "Разработка",
            "Тестирование",
            "Ревью",
            "Уточнения",
            "Готово",
        ]

        default_states = [state for state in visible if state.get("default")]
        assert len(default_states) == 1
        assert default_states[0]["name"] == "Бэклог"
        assert default_states[0]["group"] == StateGroup.BACKLOG.value

        groups_by_name = {state["name"]: state["group"] for state in visible}
        assert groups_by_name["Бэклог"] == StateGroup.BACKLOG.value
        assert groups_by_name["Дизайн"] == StateGroup.STARTED.value
        assert groups_by_name["Разработка"] == StateGroup.STARTED.value
        assert groups_by_name["Тестирование"] == StateGroup.STARTED.value
        assert groups_by_name["Ревью"] == StateGroup.STARTED.value
        assert groups_by_name["Уточнения"] == StateGroup.STARTED.value
        assert groups_by_name["Готово"] == StateGroup.COMPLETED.value

        sequences = [state["sequence"] for state in visible]
        assert sequences == sorted(sequences)

    @pytest.mark.django_db
    def test_0146_migration_renames_adds_moves_in_progress_and_is_idempotent(self, workspace, create_user):
        project = Project.objects.create(name="Legacy project", identifier="LEG", workspace=workspace)
        backlog = State.objects.create(
            name="Бэклог",
            color="#60646C",
            sequence=15000,
            group=StateGroup.BACKLOG.value,
            default=True,
            project=project,
            workspace=workspace,
        )
        clarify = State.objects.create(
            name="На уточнении",
            color="#3F76FF",
            sequence=25000,
            group=StateGroup.UNSTARTED.value,
            project=project,
            workspace=workspace,
        )
        in_progress = State.objects.create(
            name="В работе",
            color="#F59E0B",
            sequence=35000,
            group=StateGroup.STARTED.value,
            project=project,
            workspace=workspace,
        )
        review = State.objects.create(
            name="На ревью",
            color="#8B5CF6",
            sequence=40000,
            group=StateGroup.STARTED.value,
            project=project,
            workspace=workspace,
        )
        done = State.objects.create(
            name="Готово",
            color="#46A758",
            sequence=45000,
            group=StateGroup.COMPLETED.value,
            project=project,
            workspace=workspace,
        )
        project.default_state = in_progress
        project.save(update_fields=["default_state"])

        issue = Issue.objects.create(
            name="Task in progress",
            project=project,
            workspace=workspace,
            state=in_progress,
            created_by=create_user,
        )
        draft = DraftIssue.objects.create(
            name="Draft in progress",
            project=project,
            workspace=workspace,
            state=in_progress,
            created_by=create_user,
        )

        migration = import_module("plane.db.migrations.0146_workspace_slug_aliases_and_status_model")
        schema_editor = SimpleNamespace(connection=connection)
        migration.apply_new_status_model(apps, schema_editor)
        migration.apply_new_status_model(apps, schema_editor)

        states = list(State.objects.filter(project=project).order_by("sequence"))
        assert [s.name for s in states] == [
            "Бэклог",
            "Дизайн",
            "Разработка",
            "Тестирование",
            "Ревью",
            "Уточнения",
            "Готово",
        ]

        clarify.refresh_from_db()
        review.refresh_from_db()
        done.refresh_from_db()
        backlog.refresh_from_db()
        assert clarify.name == "Уточнения"
        assert clarify.group == StateGroup.STARTED.value
        assert review.name == "Ревью"
        assert backlog.default is True
        assert done.group == StateGroup.COMPLETED.value

        # Old "В работе" must be soft-deleted
        assert not State.objects.filter(pk=in_progress.id).exists()
        dev_state = State.objects.get(project=project, name="Разработка")

        issue.refresh_from_db()
        draft.refresh_from_db()
        project.refresh_from_db()
        assert issue.state_id == dev_state.id
        assert draft.state_id == dev_state.id
        assert project.default_state_id == dev_state.id

        activities = IssueActivity.objects.filter(
            issue_id=issue.id,
            comment=STATUS_MODEL_MIGRATION_MARKER,
        )
        assert activities.count() == 1
        assert activities.first().old_value == "В работе"
        assert activities.first().new_value == "Разработка"

    @pytest.mark.django_db
    def test_0146_migration_works_with_historical_issue_without_objects_manager(self, workspace, create_user):
        """Regression: migration 0082 replaced Issue's historical manager with issue_objects (no .objects)."""
        project = Project.objects.create(name="Historical mgr project", identifier="HMP", workspace=workspace)
        in_progress = State.objects.create(
            name="В работе",
            color="#F59E0B",
            sequence=35000,
            group=StateGroup.STARTED.value,
            project=project,
            workspace=workspace,
        )
        issue = Issue.objects.create(
            name="Historical task",
            project=project,
            workspace=workspace,
            state=in_progress,
            created_by=create_user,
        )

        class _HistoricalIssueProxy:
            _default_manager = Issue.issue_objects

        class _HistoricalAppsProxy:
            def get_model(self, app_label, model_name):
                if app_label == "db" and model_name == "Issue":
                    return _HistoricalIssueProxy
                return apps.get_model(app_label, model_name)

        migration = import_module("plane.db.migrations.0146_workspace_slug_aliases_and_status_model")
        schema_editor = SimpleNamespace(connection=connection)
        assert not hasattr(_HistoricalIssueProxy, "objects")

        migration.apply_new_status_model(_HistoricalAppsProxy(), schema_editor)

        dev_state = State.objects.get(project=project, name="Разработка")
        issue.refresh_from_db()
        assert issue.state_id == dev_state.id
        assert not State.objects.filter(pk=in_progress.id).exists()
