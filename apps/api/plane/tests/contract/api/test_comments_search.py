# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    APIToken,
    Issue,
    IssueAssignee,
    IssueComment,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture(autouse=True)
def reset_state():
    cache.clear()
    with patch("plane.db.mixins.soft_delete_related_objects.delay"):
        yield
    cache.clear()


def client_for(user, workspace, scopes=None):
    token = APIToken.objects.create(user=user, workspace=workspace, scopes=scopes or ["read"])
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    return client


def test_workspace_and_project_comments_search_filters_and_expands(workspace, create_user):
    project = Project.objects.create(name="Market", identifier="MM", workspace=workspace, created_by=create_user)
    other_project = Project.objects.create(
        name="Private", identifier="PRV", workspace=workspace, created_by=create_user
    )
    ProjectMember.objects.create(project=project, member=create_user, role=20, is_active=True)

    danila = User.objects.create(
        email="danila@gizmo.so", username="danila", first_name="Данила", last_name="Тест", display_name="Данила"
    )
    WorkspaceMember.objects.create(workspace=workspace, member=danila, role=15, is_active=True)
    ProjectMember.objects.create(project=project, member=danila, role=15, is_active=True)

    todo = State.objects.create(project=project, workspace=workspace, name="Todo", group="unstarted", default=True)
    started = State.objects.create(project=project, workspace=workspace, name="In Progress", group="started")

    first = Issue.objects.create(project=project, workspace=workspace, name="First", state=todo)
    second = Issue.objects.create(project=project, workspace=workspace, name="Second", state=started)
    private_issue = Issue.objects.create(project=other_project, workspace=workspace, name="Secret")
    draft_issue = Issue.objects.create(project=project, workspace=workspace, name="Draft", is_draft=True)
    IssueAssignee.objects.create(issue=second, assignee=danila, project=project, workspace=workspace)

    mention_html = (
        f'<p><mention-component id="danila" entity_identifier="{danila.id}" '
        f'entity_name="user_mention"></mention-component> готово</p>'
    )
    c1 = IssueComment.objects.create(
        issue=first, project=project, workspace=workspace, actor=danila, comment_html=mention_html
    )
    c2 = IssueComment.objects.create(
        issue=second, project=project, workspace=workspace, actor=create_user, comment_html="<p>Ок</p>"
    )
    IssueComment.objects.create(
        issue=private_issue, project=other_project, workspace=workspace, actor=danila, comment_html="<p>Hidden</p>"
    )
    IssueComment.objects.create(
        issue=draft_issue, project=project, workspace=workspace, actor=danila, comment_html="<p>Draft note</p>"
    )
    IssueComment.objects.filter(pk=c1.pk).update(created_at=timezone.now() - timedelta(days=5))

    danila_client = client_for(danila, workspace)
    # Danila only sees projects he belongs to (never private_issue or draft_issue)
    res = danila_client.get(f"/api/v1/workspaces/{workspace.slug}/comments/", {"author": "Данила"})
    assert res.status_code == status.HTTP_200_OK
    results = res.json()["results"]
    assert [row["id"] for row in results] == [str(c1.id)]
    assert results[0]["actor_detail"]["display_name"] == "Данила"
    assert results[0]["issue_detail"]["key"] == f"MM-{first.sequence_id}"
    assert str(danila.id) in results[0]["mentions"]

    # Batch by issue_ids + text search on project endpoint
    res2 = danila_client.get(
        f"/api/v1/workspaces/{workspace.slug}/projects/{project.id}/comments/",
        {"issue_ids": f"{first.id},{second.id}", "search": "Ок"},
    )
    assert res2.status_code == status.HTTP_200_OK
    assert [row["id"] for row in res2.json()["results"]] == [str(c2.id)]

    # Issue list reports comment_count and filters server-side
    issues_res = danila_client.get(
        f"/api/v1/workspaces/{workspace.slug}/projects/{project.id}/work-items/",
        {"state_group": "started", "assignee": str(danila.id), "has_comments": "true"},
    )
    assert issues_res.status_code == status.HTTP_200_OK
    issue_rows = issues_res.json()["results"]
    assert [row["id"] for row in issue_rows] == [str(second.id)]
    assert issue_rows[0]["comment_count"] == 1


def test_workspace_comments_rejects_client_role_and_non_members(workspace, create_user):
    project = Project.objects.create(name="Market", identifier="MM", workspace=workspace, created_by=create_user)
    issue = Issue.objects.create(project=project, workspace=workspace, name="Task")
    IssueComment.objects.create(
        issue=issue, project=project, workspace=workspace, actor=create_user, comment_html="<p>Hi</p>"
    )

    client_user = User.objects.create(email="client@gizmo.so", username="client")
    WorkspaceMember.objects.create(workspace=workspace, member=client_user, role=3, is_active=True)
    ProjectMember.objects.create(project=project, member=client_user, role=15, is_active=True)
    assert client_for(client_user, workspace).get(f"/api/v1/workspaces/{workspace.slug}/comments/").status_code == 403

    outsider = User.objects.create(email="outsider@gizmo.so", username="outsider")
    assert client_for(outsider, workspace).get(f"/api/v1/workspaces/{workspace.slug}/comments/").status_code == 403
