# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import timedelta
from importlib import import_module
from unittest.mock import patch

import pytest
from django.apps import apps as django_apps
from django.db import connection
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from plane.db.models import (
    APIToken,
    Cycle,
    CycleIssue,
    Issue,
    IssueAssignee,
    IssueTag,
    Label,
    Module,
    ModuleIssue,
    Project,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
    WorkspaceTag,
)
from plane.license.models import McpSettings

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture(autouse=True)
def no_bg_tasks():
    with (
        patch("plane.api.views.issue.issue_activity.delay"),
        patch("plane.api.views.issue.model_activity.delay"),
        patch("plane.api.views.module.issue_activity.delay"),
        patch("plane.api.views.cycle.issue_activity.delay"),
    ):
        yield


def _client(user, workspace, scopes, source="mcp"):
    token = APIToken.objects.create(user=user, label="test", workspace=workspace, scopes=scopes, source=source)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    return client


@pytest.fixture
def setup_project(db, create_user, workspace):
    assignee = User.objects.create(
        email="igor@example.com",
        username="igor.nikolaev",
        first_name="Игорь",
        last_name="Николаев",
        display_name="Игорь Николаев",
    )
    WorkspaceMember.objects.create(workspace=workspace, member=assignee, role=15, is_active=True)

    project = Project.objects.create(name="Portal", identifier="PRT", workspace=workspace, created_by=create_user)
    ProjectMember.objects.create(project=project, member=create_user, role=20, is_active=True)
    ProjectMember.objects.create(project=project, member=assignee, role=15, is_active=True)

    s_todo = State.objects.create(project=project, workspace=workspace, name="Backlog", group="backlog", default=True)
    s_clarify = State.objects.create(project=project, workspace=workspace, name="На уточнении", group="started")
    s_done = State.objects.create(project=project, workspace=workspace, name="Done", group="completed")

    mod_admin = Module.objects.create(project=project, workspace=workspace, name="Административная панель")
    mod_other = Module.objects.create(project=project, workspace=workspace, name="Публичная часть")
    cycle = Cycle.objects.create(
        project=project,
        workspace=workspace,
        name="Sprint 1",
        owned_by=create_user,
        start_date=timezone.now() - timedelta(days=1),
        end_date=timezone.now() + timedelta(days=7),
    )
    label = Label.objects.create(project=project, workspace=workspace, name="Backend")
    tag = WorkspaceTag.objects.create(workspace=workspace, name="UrgentTag")

    i1 = Issue.objects.create(project=project, workspace=workspace, name="Admin 1", state=s_todo, priority="medium")
    i2 = Issue.objects.create(project=project, workspace=workspace, name="Admin 2", state=s_todo, priority="high")
    i3 = Issue.objects.create(project=project, workspace=workspace, name="Other 1", state=s_todo, priority="low")

    ModuleIssue.objects.create(module=mod_admin, issue=i1, project=project, workspace=workspace)
    ModuleIssue.objects.create(module=mod_admin, issue=i2, project=project, workspace=workspace)
    ModuleIssue.objects.create(module=mod_other, issue=i3, project=project, workspace=workspace)
    CycleIssue.objects.create(cycle=cycle, issue=i3, project=project, workspace=workspace)
    IssueAssignee.objects.create(issue=i3, assignee=create_user, project=project, workspace=workspace)
    IssueTag.objects.create(issue=i1, tag=tag, project=project, workspace=workspace)

    return {
        "user": create_user,
        "assignee": assignee,
        "workspace": workspace,
        "project": project,
        "states": {"todo": s_todo, "clarify": s_clarify, "done": s_done},
        "modules": {"admin": mod_admin, "other": mod_other},
        "cycle": cycle,
        "label": label,
        "tag": tag,
        "issues": [i1, i2, i3],
    }


def test_migration_0016_backfills_user_settings_and_workspace_admin():
    mod = import_module("plane.license.migrations.0016_mcpsettings_backfill_default_scopes")
    row = McpSettings.objects.create(allowed_scopes=["read", "issues:write"])
    mod.backfill_default_mcp_scopes(django_apps, connection.schema_editor())
    row.refresh_from_db()
    assert "user:settings" in row.allowed_scopes
    assert "workspace:admin" in row.allowed_scopes
    assert "issues:delete" not in row.allowed_scopes
    assert "instance:admin" not in row.allowed_scopes


def test_work_items_filters_and_module_cycle_endpoints(setup_project):
    d = setup_project
    ws, proj = d["workspace"], d["project"]
    client = _client(d["user"], ws, ["read", "modules:write", "cycles:write"])

    # Filter list_work_items by module, cycle, tag, assignee=none
    res = client.get(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/work-items/",
        {"module": str(d["modules"]["admin"].id), "assignee": "none"},
    )
    assert res.status_code == status.HTTP_200_OK
    ids = {item["id"] for item in res.json()["results"]}
    assert ids == {str(d["issues"][0].id), str(d["issues"][1].id)}
    assert str(d["modules"]["admin"].id) in res.json()["results"][0]["module_ids"]

    # ModuleIssueListCreateAPIEndpoint GET 404 on unknown module, filter support
    missing = client.get(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/modules/00000000-0000-4000-8000-000000000000/module-issues/"
    )
    assert missing.status_code == status.HTTP_404_NOT_FOUND

    mod_res = client.get(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/modules/{d['modules']['admin'].id}/module-issues/",
        {"tag": str(d["tag"].id)},
    )
    assert mod_res.status_code == status.HTTP_200_OK
    assert [item["id"] for item in mod_res.json()["results"]] == [str(d["issues"][0].id)]

    # Adding issue i3 to mod_admin preserves its membership in mod_other
    add_res = client.post(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/modules/{d['modules']['admin'].id}/module-issues/",
        {"issues": [str(d["issues"][2].id)]},
        format="json",
    )
    assert add_res.status_code == status.HTTP_200_OK
    assert ModuleIssue.objects.filter(issue=d["issues"][2], module=d["modules"]["other"]).exists()
    assert ModuleIssue.objects.filter(issue=d["issues"][2], module=d["modules"]["admin"]).exists()

    # Bulk remove from module
    rem_mod = client.post(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/modules/{d['modules']['admin'].id}/module-issues/bulk-remove/",
        {"issues": [str(d["issues"][2].id)]},
        format="json",
    )
    assert rem_mod.status_code == status.HTTP_200_OK
    assert rem_mod.json()["removed_count"] == 1
    assert not ModuleIssue.objects.filter(issue=d["issues"][2], module=d["modules"]["admin"]).exists()

    # Cycle list + bulk remove
    cyc_res = client.get(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/cycles/{d['cycle'].id}/cycle-issues/",
    )
    assert cyc_res.status_code == status.HTTP_200_OK
    assert [item["id"] for item in cyc_res.json()["results"]] == [str(d["issues"][2].id)]

    rem_cyc = client.post(
        f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/cycles/{d['cycle'].id}/cycle-issues/bulk-remove/",
        {"issues": [str(d["issues"][2].id)]},
        format="json",
    )
    assert rem_cyc.status_code == status.HTTP_200_OK
    assert rem_cyc.json()["removed_count"] == 1


def test_bulk_update_work_items_filters_guards_and_scopes(setup_project):
    d = setup_project
    ws, proj = d["workspace"], d["project"]
    url = f"/api/v1/workspaces/{ws.slug}/projects/{proj.id}/work-items/bulk-update/"

    write_only = _client(d["user"], ws, ["read", "issues:write"])
    full_client = _client(d["user"], ws, ["read", "issues:write", "tags:write", "modules:write", "cycles:write"])

    # Dry run by module filter
    dry = write_only.post(
        url,
        {
            "filter": {"module": str(d["modules"]["admin"].id)},
            "updates": {"state": str(d["states"]["clarify"].id), "assignees": [str(d["assignee"].id)]},
            "dry_run": True,
        },
        format="json",
    )
    assert dry.status_code == status.HTTP_200_OK
    assert dry.json()["matched_count"] == 2
    assert d["issues"][0].state_id == d["states"]["todo"].id

    # expected_count mismatch -> 409 Conflict
    mismatch = write_only.post(
        url,
        {
            "filter": {"module": str(d["modules"]["admin"].id)},
            "updates": {"state": str(d["states"]["clarify"].id)},
            "expected_count": 99,
        },
        format="json",
    )
    assert mismatch.status_code == status.HTTP_409_CONFLICT

    # Invalid assignee fails with 400 (not silently dropped)
    stranger = User.objects.create(email="stranger@example.com", username="stranger_x")
    bad_assignee = write_only.post(
        url,
        {
            "issue_ids": [str(d["issues"][0].id)],
            "updates": {"assignees": [str(stranger.id)]},
        },
        format="json",
    )
    assert bad_assignee.status_code == status.HTTP_400_BAD_REQUEST

    # Secondary scope checks for tags/modules/cycles
    assert (
        write_only.post(
            url,
            {"issue_ids": [str(d["issues"][0].id)], "updates": {"add_tag_ids": [str(d["tag"].id)]}},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )
    assert (
        write_only.post(
            url,
            {"issue_ids": [str(d["issues"][0].id)], "updates": {"add_module_ids": [str(d["modules"]["other"].id)]}},
            format="json",
        ).status_code
        == status.HTTP_403_FORBIDDEN
    )

    # Apply real update to module tasks only (does not touch i3)
    applied = write_only.post(
        url,
        {
            "filter": {"module": str(d["modules"]["admin"].id)},
            "updates": {
                "state": str(d["states"]["clarify"].id),
                "assignees": [str(d["assignee"].id)],
            },
            "expected_count": 2,
        },
        format="json",
    )
    assert applied.status_code == status.HTTP_200_OK
    assert applied.json()["updated_count"] == 2
    for idx in (0, 1):
        d["issues"][idx].refresh_from_db()
        assert d["issues"][idx].state_id == d["states"]["clarify"].id
        assert list(
            IssueAssignee.objects.filter(issue=d["issues"][idx]).values_list("assignee_id", flat=True)
        ) == [d["assignee"].id]
    d["issues"][2].refresh_from_db()
    assert d["issues"][2].state_id == d["states"]["todo"].id

    # Completed state sets completed_at; incremental labels + tags + cycle work with full scopes
    completed = full_client.post(
        url,
        {
            "issue_ids": [str(d["issues"][0].id)],
            "updates": {
                "state": str(d["states"]["done"].id),
                "add_labels": [str(d["label"].id)],
                "add_tag_ids": [str(d["tag"].id)],
                "cycle_id": str(d["cycle"].id),
            },
        },
        format="json",
    )
    assert completed.status_code == status.HTTP_200_OK
    d["issues"][0].refresh_from_db()
    assert d["issues"][0].completed_at is not None
    assert CycleIssue.objects.filter(issue=d["issues"][0], cycle=d["cycle"]).exists()
