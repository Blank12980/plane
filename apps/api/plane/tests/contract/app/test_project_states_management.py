# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework import status

from plane.db.models import DraftIssue, Issue, Project, ProjectMember, State, User, WorkspaceMember
from plane.db.models.state import StateGroup


@pytest.mark.contract
@pytest.mark.django_db
class TestProjectStatesManagement:
    def _create_project_with_states(self, workspace, admin_user, identifier="PRJ", name="Project"):
        project = Project.objects.create(name=name, identifier=identifier, workspace=workspace, created_by=admin_user)
        ProjectMember.objects.create(project=project, member=admin_user, role=20)
        return project

    def _base_url(self, workspace_slug, project_id):
        return f"/api/workspaces/{workspace_slug}/projects/{project_id}/states/"

    def test_member_cannot_patch_state_but_admin_can_change_group(self, session_client, workspace, create_user):
        project = self._create_project_with_states(workspace, create_user)
        state = State.objects.create(
            name="Идея",
            color="#3F76FF",
            sequence=15000,
            group=StateGroup.UNSTARTED.value,
            default=True,
            project=project,
            workspace=workspace,
        )

        member = User.objects.create_user(email="member@example.com", username="member_state")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15)
        ProjectMember.objects.create(project=project, member=member, role=15)

        url = f"{self._base_url(workspace.slug, project.id)}{state.id}/"

        session_client.force_authenticate(user=member)
        forbidden = session_client.patch(url, {"group": "started"}, format="json")
        assert forbidden.status_code == status.HTTP_403_FORBIDDEN

        session_client.force_authenticate(user=create_user)
        ok = session_client.patch(url, {"group": "started", "name": "В анализе"}, format="json")
        assert ok.status_code == status.HTTP_200_OK
        assert ok.data["group"] == "started"
        assert ok.data["name"] == "В анализе"

    def test_delete_last_state_in_group_and_reassign_issues(self, session_client, workspace, create_user):
        project = self._create_project_with_states(workspace, create_user)
        default_state = State.objects.create(
            name="Бэклог",
            color="#60646C",
            sequence=15000,
            group=StateGroup.BACKLOG.value,
            default=True,
            project=project,
            workspace=workspace,
        )
        custom_state = State.objects.create(
            name="Единственный в группе",
            color="#EC4899",
            sequence=20000,
            group=StateGroup.CANCELLED.value,
            project=project,
            workspace=workspace,
        )
        issue = Issue.objects.create(name="Move me", project=project, workspace=workspace, state=custom_state)
        draft = DraftIssue.objects.create(
            name="Draft move me", project=project, workspace=workspace, state=custom_state
        )
        project.default_state = custom_state
        project.save(update_fields=["default_state"])

        url = f"{self._base_url(workspace.slug, project.id)}{custom_state.id}/"

        # Without replacement -> 400 with issue_count
        no_replacement = session_client.delete(url)
        assert no_replacement.status_code == status.HTTP_400_BAD_REQUEST
        assert no_replacement.data["issue_count"] == 1

        # Cannot delete default state
        default_resp = session_client.delete(f"{self._base_url(workspace.slug, project.id)}{default_state.id}/")
        assert default_resp.status_code == status.HTTP_400_BAD_REQUEST

        # Delete with replacement_state_id moves issue, draft, and project.default_state
        ok = session_client.delete(f"{url}?replacement_state_id={default_state.id}")
        assert ok.status_code == status.HTTP_200_OK
        assert ok.data["moved_issues_count"] == 1

        issue.refresh_from_db()
        draft.refresh_from_db()
        project.refresh_from_db()
        assert issue.state_id == default_state.id
        assert draft.state_id == default_state.id
        assert project.default_state_id == default_state.id
        assert not State.objects.filter(pk=custom_state.id).exists()

    def test_cannot_delete_last_remaining_state_in_project(self, session_client, workspace, create_user):
        project = self._create_project_with_states(workspace, create_user)
        only_state = State.objects.create(
            name="Only",
            color="#60646C",
            sequence=15000,
            group=StateGroup.BACKLOG.value,
            default=False,
            project=project,
            workspace=workspace,
        )
        resp = session_client.delete(f"{self._base_url(workspace.slug, project.id)}{only_state.id}/")
        assert resp.status_code == status.HTTP_400_BAD_REQUEST

    def test_apply_default_model_and_copy_from_project(self, session_client, workspace, create_user):
        source = self._create_project_with_states(workspace, create_user, identifier="SRC", name="Source")
        target = self._create_project_with_states(workspace, create_user, identifier="TGT", name="Target")

        in_progress = State.objects.create(
            name="В работе",
            color="#F59E0B",
            sequence=35000,
            group=StateGroup.STARTED.value,
            project=target,
            workspace=workspace,
        )
        issue = Issue.objects.create(name="Active task", project=target, workspace=workspace, state=in_progress)

        apply_resp = session_client.post(
            f"{self._base_url(workspace.slug, target.id)}apply-default/",
            {"migrate_in_progress": True},
            format="json",
        )
        assert apply_resp.status_code == status.HTTP_200_OK
        names = [item["name"] for item in apply_resp.data]
        assert names == ["Бэклог", "Дизайн", "Разработка", "Тестирование", "Ревью", "Уточнения", "Готово"]
        dev_state = State.objects.get(project=target, name="Разработка")
        issue.refresh_from_db()
        assert issue.state_id == dev_state.id

        # Add a custom state in source and copy into target
        State.objects.create(
            name="Кастомный",
            color="#112233",
            sequence=90000,
            group=StateGroup.STARTED.value,
            project=source,
            workspace=workspace,
        )
        copy_resp = session_client.post(
            f"{self._base_url(workspace.slug, target.id)}copy-from/",
            {"source_project_id": str(source.id)},
            format="json",
        )
        assert copy_resp.status_code == status.HTTP_200_OK
        assert any(item["name"] == "Кастомный" for item in copy_resp.data)
