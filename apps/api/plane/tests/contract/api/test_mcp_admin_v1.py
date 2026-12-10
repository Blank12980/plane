# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework.test import APIClient

from plane.db.models import APIToken, User, Workspace, WorkspaceMember
from plane.license.models import Instance, InstanceAdmin


def _client_for(user, *, scopes, workspace=None, source="mcp"):
    token = APIToken.objects.create(
        user=user,
        label="test-token",
        workspace=workspace,
        scopes=scopes,
        source=source,
    )
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)
    return client


@pytest.mark.contract
@pytest.mark.django_db
def test_v1_mcp_three_tier_authorization_matrix():
    instance = Instance.objects.create(instance_name="Gizmo Test", instance_id="inst-mcp-1", current_version="1.2.3")
    super_admin = User.objects.create(email="super@gizmo.so", username="super_u", display_name="Super")
    inst_admin = User.objects.create(email="admin15@gizmo.so", username="admin15_u", display_name="Admin15")
    ws_admin = User.objects.create(email="wsadmin@gizmo.so", username="wsadmin_u", display_name="WsAdmin")
    member = User.objects.create(email="member@gizmo.so", username="member_u", display_name="Member")

    InstanceAdmin.objects.create(instance=instance, user=super_admin, role=20)
    InstanceAdmin.objects.create(instance=instance, user=inst_admin, role=15)

    ws = Workspace.objects.create(name="Acme", slug="acme", owner=ws_admin)
    WorkspaceMember.objects.create(workspace=ws, member=ws_admin, role=20, is_active=True)
    member_row = WorkspaceMember.objects.create(workspace=ws, member=member, role=15, is_active=True)

    # --- Tier 1: Regular member can manage own settings/notifications, blocked from workspace/instance admin ---
    member_client = _client_for(member, scopes=["read", "user:settings", "workspace:admin", "instance:admin"])
    me_res = member_client.get("/api/v1/users/me/")
    assert me_res.status_code == 200
    assert me_res.json()["username"] == "member_u"
    assert me_res.json()["token_scopes"] == ["read", "user:settings", "workspace:admin", "instance:admin"]

    token_res = member_client.get("/api/v1/users/me/token/", HTTP_X_MCP_TOOL="token_inspect")
    assert token_res.status_code == 200
    assert token_res.json()["is_instance_super_admin"] is False
    assert token_res.json()["admin_workspaces"] == []
    assert "user:settings" in token_res.json()["policy_allowed_scopes"]

    assert member_client.get("/api/v1/users/me/settings/").status_code == 200
    assert (
        member_client.patch("/api/v1/users/me/settings/", {"user_timezone": "Europe/Moscow"}, format="json").status_code
        == 200
    )
    assert (
        member_client.patch("/api/v1/users/me/settings/", {"display_name": "   "}, format="json").status_code == 400
    )
    assert (
        member_client.patch("/api/v1/users/me/settings/", {"user_timezone": "Mars/Olympus"}, format="json").status_code
        == 400
    )
    assert (
        member_client.patch(
            "/api/v1/users/me/notification-preferences/", {"email_enabled": False}, format="json"
        ).status_code
        == 200
    )
    # Member cannot modify workspace settings even if token has workspace:admin scope
    assert (
        member_client.patch(f"/api/v1/workspaces/{ws.slug}/settings/", {"name": "Hacked"}, format="json").status_code
        == 403
    )
    # Member cannot access instance admin endpoints even if token has instance:admin scope
    assert member_client.get("/api/v1/instance/").status_code == 403
    assert member_client.get("/api/v1/instance/smtp/").status_code == 403

    # --- Tier 2: Workspace Admin (role 20) can manage workspace settings & members, blocked from instance admin ---
    ws_admin_client = _client_for(ws_admin, scopes=["read", "workspace:admin"], workspace=ws)
    ws_patch = ws_admin_client.patch(
        f"/api/v1/workspaces/{ws.slug}/settings/", {"name": "Acme Updated", "timezone": "UTC"}, format="json"
    )
    assert ws_patch.status_code == 200
    assert ws_patch.json()["name"] == "Acme Updated"

    role_patch = ws_admin_client.patch(
        f"/api/v1/workspaces/{ws.slug}/members/{member_row.id}/", {"role": 5}, format="json"
    )
    assert role_patch.status_code == 200
    assert role_patch.json()["role"] == 5

    # Workspace admin cannot touch instance settings
    assert ws_admin_client.get("/api/v1/instance/").status_code == 403

    # --- Tier 3: Instance Admin (role 15) is NOT Super Admin (role 20) -> 403 on /api/v1/instance/* ---
    admin15_client = _client_for(inst_admin, scopes=["read", "instance:admin"])
    assert admin15_client.get("/api/v1/instance/").status_code == 403

    # --- Tier 3 guards for Super Admin (role 20) ---
    # 1. Legacy unscoped token (scopes=[]) MUST be rejected from instance:admin endpoints!
    unscoped_super = _client_for(super_admin, scopes=[], source="api")
    assert unscoped_super.get("/api/v1/instance/").status_code == 403

    # 2. Workspace-bound token MUST be rejected from instance:admin endpoints!
    bound_super = _client_for(super_admin, scopes=["read", "instance:admin"], workspace=ws)
    assert bound_super.get("/api/v1/instance/").status_code == 403

    # 3. Unbound Super Admin token with explicit instance:admin scope SUCCEEDS and never leaks secrets!
    super_client = _client_for(super_admin, scopes=["read", "instance:admin"])
    inst_res = super_client.get("/api/v1/instance/")
    assert inst_res.status_code == 200
    assert inst_res["Cache-Control"] == "no-store"

    smtp_patch = super_client.patch(
        "/api/v1/instance/smtp/",
        {
            "enable_smtp": True,
            "email_host": "smtp.example.com",
            "email_port": 587,
            "email_host_password": "top-secret-password",
            "enabled": True,
            "default_user_enabled": True,
        },
        format="json",
    )
    assert smtp_patch.status_code == 200
    assert smtp_patch.json()["smtp"]["has_password"] is True
    assert "top-secret-password" not in smtp_patch.content.decode()

    # Super admin cannot deactivate self via MCP
    self_ban = super_client.patch(f"/api/v1/instance/users/{super_admin.id}/", {"is_active": False}, format="json")
    assert self_ban.status_code == 400
