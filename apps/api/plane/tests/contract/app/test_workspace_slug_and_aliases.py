# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import pytest
from rest_framework import status

from plane.db.models import Project, ProjectMember, User, Workspace, WorkspaceMember, WorkspaceSlugAlias


@pytest.mark.contract
@pytest.mark.django_db
class TestWorkspaceSlugAndAliases:
    def test_change_primary_slug_creates_alias_and_middleware_resolves(self, session_client, workspace, create_user):
        old_slug = workspace.slug
        project = Project.objects.create(
            name="Tracker", identifier="TRACKER", workspace=workspace, created_by=create_user
        )
        ProjectMember.objects.create(project=project, member=create_user, role=20)

        # Generic PATCH must not silently rename slug
        patch_resp = session_client.patch(f"/api/workspaces/{old_slug}/", {"slug": "gizmo"}, format="json")
        assert patch_resp.status_code == status.HTTP_400_BAD_REQUEST

        # Mismatched confirm_slug -> 400
        bad_confirm = session_client.post(
            f"/api/workspaces/{old_slug}/change-slug/",
            {"new_slug": "gizmo", "confirm_slug": "other", "keep_previous_as_alias": True},
            format="json",
        )
        assert bad_confirm.status_code == status.HTTP_400_BAD_REQUEST

        # Valid change creates old_slug alias
        change_resp = session_client.post(
            f"/api/workspaces/{old_slug}/change-slug/",
            {"new_slug": "gizmo", "confirm_slug": "gizmo", "keep_previous_as_alias": True},
            format="json",
        )
        assert change_resp.status_code == status.HTTP_200_OK
        assert change_resp.data["slug"] == "gizmo"
        assert any(a["slug"] == old_slug and a["is_active"] for a in change_resp.data["aliases"])

        # Resolve endpoint identifies alias and canonical slug
        resolve_resp = session_client.get(f"/api/workspace-slug-resolve/?slug={old_slug}")
        assert resolve_resp.status_code == status.HTTP_200_OK
        assert resolve_resp.data == {
            "workspace_id": str(workspace.id),
            "canonical_slug": "gizmo",
            "requested_slug": old_slug,
            "is_alias": True,
        }

        # Middleware rewrites API calls on old alias and adds canonical header
        aliased_resp = session_client.get(f"/api/workspaces/{old_slug}/projects/")
        assert aliased_resp.status_code == status.HTTP_200_OK
        assert aliased_resp["X-Workspace-Canonical-Slug"] == "gizmo"
        assert len(aliased_resp.data) == 1

    def test_alias_crud_toggle_make_primary_and_collisions(self, session_client, workspace, create_user):
        other_ws = Workspace.objects.create(name="Other", slug="other-ws", owner=create_user)
        WorkspaceMember.objects.create(workspace=other_ws, member=create_user, role=20)

        # Create alias
        create_resp = session_client.post(
            f"/api/workspaces/{workspace.slug}/slug-aliases/",
            {"slug": "pm-bogatyreva", "is_active": True},
            format="json",
        )
        assert create_resp.status_code == status.HTTP_201_CREATED
        alias_id = create_resp.data["id"]

        # Collision with existing primary slug or active alias
        collision = session_client.post(
            f"/api/workspaces/{workspace.slug}/slug-aliases/",
            {"slug": "other-ws"},
            format="json",
        )
        assert collision.status_code == status.HTTP_409_CONFLICT

        check_other = session_client.get(
            f"/api/workspace-slug-check/?slug=pm-bogatyreva&workspace_slug={other_ws.slug}&for_primary=true"
        )
        assert check_other.status_code == status.HTTP_200_OK
        assert check_other.data["status"] is False

        check_own = session_client.get(
            f"/api/workspace-slug-check/?slug=pm-bogatyreva&workspace_slug={workspace.slug}&for_primary=true"
        )
        assert check_own.status_code == status.HTTP_200_OK
        assert check_own.data["status"] is True
        assert check_own.data["is_own_alias"] is True

        # Disable alias -> resolve returns 404
        toggle_resp = session_client.patch(
            f"/api/workspaces/{workspace.slug}/slug-aliases/{alias_id}/",
            {"is_active": False},
            format="json",
        )
        assert toggle_resp.status_code == status.HTTP_200_OK
        assert toggle_resp.data["is_active"] is False
        assert (
            session_client.get("/api/workspace-slug-resolve/?slug=pm-bogatyreva").status_code
            == status.HTTP_404_NOT_FOUND
        )

        # Make alias primary
        old_primary = workspace.slug
        promote_resp = session_client.post(
            f"/api/workspaces/{old_primary}/slug-aliases/{alias_id}/make-primary/",
            {"confirm_slug": "pm-bogatyreva", "keep_previous_as_alias": True},
            format="json",
        )
        assert promote_resp.status_code == status.HTTP_200_OK
        assert promote_resp.data["slug"] == "pm-bogatyreva"
        assert WorkspaceSlugAlias.objects.filter(workspace=workspace, slug=old_primary, is_active=True).exists()

        # Soft-deleting workspace releases aliases
        workspace.refresh_from_db()
        workspace.delete()
        assert not WorkspaceSlugAlias.objects.filter(slug=old_primary, deleted_at__isnull=True).exists()

    def test_non_admin_cannot_manage_slug_or_aliases(self, session_client, workspace):
        member = User.objects.create_user(email="slug-member@example.com", username="slug_member")
        WorkspaceMember.objects.create(workspace=workspace, member=member, role=15)
        session_client.force_authenticate(user=member)

        assert (
            session_client.post(
                f"/api/workspaces/{workspace.slug}/change-slug/",
                {"new_slug": "hacked", "confirm_slug": "hacked"},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )
        assert (
            session_client.post(
                f"/api/workspaces/{workspace.slug}/slug-aliases/",
                {"slug": "hacked-alias"},
                format="json",
            ).status_code
            == status.HTTP_403_FORBIDDEN
        )

    def test_file_assets_path_is_not_treated_as_alias(self, session_client, workspace):
        from django.test import RequestFactory
        from django.http import HttpResponse
        from plane.middleware.workspace_alias import WorkspaceSlugAliasMiddleware

        factory = RequestFactory()
        request = factory.get("/api/workspaces/file-assets/12345678-1234-5678-1234-567812345678/key/")
        mw = WorkspaceSlugAliasMiddleware(lambda req: HttpResponse("ok"))
        response = mw(request)
        assert response.status_code == 200
        assert not response.has_header("X-Workspace-Canonical-Slug")
        assert request.path_info == "/api/workspaces/file-assets/12345678-1234-5678-1234-567812345678/key/"
