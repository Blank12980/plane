# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Public API (/api/v1/) endpoints for Workspace Administrators (requires workspace:admin scope + role 20)."""

# Third party imports
import pytz
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

# Module imports
from plane.api.views.base import BaseAPIView
from plane.app.serializers.webhook import WebhookSerializer
from plane.db.models import ClientAccessGrant, Project, ProjectMember, Webhook, Workspace, WorkspaceMember
from plane.license.models import INSTANCE_SUPER_ADMIN_ROLE, Instance, InstanceAdmin
from plane.utils.project_access import is_workspace_admin

ALLOWED_WORKSPACE_ROLES = (5, 15, 20)
SAFE_WEBHOOK_FIELDS = (
    "id",
    "url",
    "is_active",
    "created_at",
    "updated_at",
    "project",
    "issue",
    "cycle",
    "module",
    "issue_comment",
)
CREATE_WEBHOOK_FIELDS = (*SAFE_WEBHOOK_FIELDS, "secret_key")


def _is_super_admin(user) -> bool:
    instance = Instance.objects.first()
    if instance is None:
        return False
    return InstanceAdmin.objects.using("default").filter(
        instance=instance, user=user, role__gte=INSTANCE_SUPER_ADMIN_ROLE
    ).exists()


class WorkspaceAdminV1Permission(BasePermission):
    """Strictly requires Workspace Admin (role 20) or Instance Admin."""

    message = "Workspace administrator permissions (role 20) are required."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        slug = getattr(view, "kwargs", {}).get("slug")
        if not slug:
            return False
        return is_workspace_admin(request.user, slug)


class WorkspaceMemberReadOrAdminWritePermission(BasePermission):
    """GET allowed for active workspace members (role >= 5); unsafe methods require Workspace Admin."""

    message = "You do not have permission to access or modify this workspace."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        slug = getattr(view, "kwargs", {}).get("slug")
        if not slug:
            return False
        if request.method in ("GET", "HEAD", "OPTIONS"):
            if is_workspace_admin(request.user, slug):
                return True
            return WorkspaceMember.objects.filter(
                workspace__slug=slug,
                member=request.user,
                is_active=True,
                role__gte=5,
            ).exists()
        return is_workspace_admin(request.user, slug)


def serialize_workspace_settings(workspace: Workspace) -> dict:
    member_count = WorkspaceMember.objects.filter(
        workspace=workspace, is_active=True, is_instance_admin_access=False, member__is_bot=False
    ).count()
    project_count = Project.objects.filter(
        workspace=workspace, deleted_at__isnull=True, archived_at__isnull=True
    ).count()
    return {
        "id": str(workspace.id),
        "name": workspace.name,
        "slug": workspace.slug,
        "organization_size": workspace.organization_size,
        "timezone": workspace.timezone,
        "owner_id": str(workspace.owner_id),
        "member_count": member_count,
        "project_count": project_count,
        "created_at": workspace.created_at,
        "updated_at": workspace.updated_at,
    }


class WorkspaceSettingsV1Endpoint(BaseAPIView):
    """Read (any member) or update (workspace admin) workspace settings."""

    model = Workspace
    permission_classes = [WorkspaceMemberReadOrAdminWritePermission]
    token_scopes = {"GET": "read", "PATCH": "workspace:admin"}

    def get(self, request, slug):
        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        return Response(serialize_workspace_settings(workspace), status=status.HTTP_200_OK)

    def patch(self, request, slug):
        if not isinstance(request.data, dict):
            return Response({"error": "JSON object expected."}, status=status.HTTP_400_BAD_REQUEST)

        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        allowed = {"name", "organization_size", "timezone"}
        unknown = set(request.data.keys()) - allowed
        if unknown:
            return Response(
                {"error": f"Unsupported or read-only fields: {', '.join(sorted(unknown))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updated_fields = []
        if "name" in request.data:
            name = request.data["name"]
            if not isinstance(name, str) or not (1 <= len(name.strip()) <= 80):
                return Response({"name": "Workspace name must be 1..80 characters."}, status=status.HTTP_400_BAD_REQUEST)
            workspace.name = name.strip()
            updated_fields.append("name")

        if "organization_size" in request.data:
            org_size = request.data["organization_size"]
            if org_size is not None and (not isinstance(org_size, str) or len(org_size.strip()) > 20):
                return Response(
                    {"organization_size": "Must be a string up to 20 characters or null."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            workspace.organization_size = org_size.strip() if isinstance(org_size, str) else None
            updated_fields.append("organization_size")

        if "timezone" in request.data:
            tz = request.data["timezone"]
            if not isinstance(tz, str) or tz not in pytz.all_timezones_set:
                return Response({"timezone": "Invalid IANA timezone."}, status=status.HTTP_400_BAD_REQUEST)
            workspace.timezone = tz
            updated_fields.append("timezone")

        if updated_fields:
            workspace.save(update_fields=[*updated_fields, "updated_at"])

        return Response(serialize_workspace_settings(workspace), status=status.HTTP_200_OK)


def cascade_workspace_member_role_change(workspace: Workspace, member_id, new_role: int) -> None:
    """Keep project memberships & client grants consistent when a workspace role changes."""
    if new_role <= 5:
        ProjectMember.objects.filter(
            workspace=workspace,
            member_id=member_id,
            is_active=True,
            is_instance_admin_access=False,
            role__gt=new_role,
        ).update(role=new_role)
    if new_role > 3:
        ClientAccessGrant.objects.filter(workspace=workspace, user_id=member_id).delete()


def cascade_workspace_member_removal(workspace: Workspace, member_id) -> None:
    """Deactivate all project memberships and revoke client grants when a member is removed."""
    ProjectMember.objects.filter(
        workspace=workspace,
        member_id=member_id,
        is_active=True,
        is_instance_admin_access=False,
    ).update(is_active=False)
    ClientAccessGrant.objects.filter(workspace=workspace, user_id=member_id).delete()


class WorkspaceMemberManageV1Endpoint(BaseAPIView):
    """Update a workspace member's role or remove them from the workspace (workspace admin only)."""

    model = WorkspaceMember
    permission_classes = [WorkspaceAdminV1Permission]
    token_scopes = {"PATCH": "workspace:admin", "DELETE": "workspace:admin"}

    def patch(self, request, slug, pk):
        new_role = request.data.get("role") if isinstance(request.data, dict) else None
        if not isinstance(new_role, int) or isinstance(new_role, bool) or new_role not in ALLOWED_WORKSPACE_ROLES:
            return Response(
                {"role": f"Role must be one of {ALLOWED_WORKSPACE_ROLES} (5=Guest, 15=Member, 20=Admin)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
            membership = get_object_or_404(
                WorkspaceMember.objects.select_for_update(of=("self",)).select_related("member"),
                workspace=workspace,
                is_active=True,
                is_instance_admin_access=False,
                member__is_bot=False,
                pk=pk,
            )

            if membership.member_id == workspace.owner_id and not _is_super_admin(request.user):
                return Response(
                    {"error": "Cannot modify the workspace owner's role."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            if membership.role == 20 and new_role < 20:
                remaining_admins = (
                    WorkspaceMember.objects.select_for_update()
                    .filter(
                        workspace=workspace,
                        role=20,
                        is_active=True,
                        is_instance_admin_access=False,
                        member__is_active=True,
                    )
                    .exclude(pk=membership.pk)
                    .count()
                )
                if remaining_admins == 0:
                    return Response(
                        {"error": "Cannot demote the last active administrator of the workspace."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            membership.role = new_role
            membership.save(update_fields=["role", "updated_at"])
            cascade_workspace_member_role_change(workspace, membership.member_id, new_role)

        return Response(
            {
                "id": str(membership.id),
                "member_id": str(membership.member_id),
                "display_name": membership.member.display_name,
                "email": membership.member.email,
                "role": membership.role,
                "is_active": membership.is_active,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request, slug, pk):
        with transaction.atomic():
            workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
            membership = get_object_or_404(
                WorkspaceMember.objects.select_for_update(),
                workspace=workspace,
                is_active=True,
                is_instance_admin_access=False,
                member__is_bot=False,
                pk=pk,
            )

            if membership.member_id == workspace.owner_id and not _is_super_admin(request.user):
                return Response(
                    {"error": "Cannot remove the workspace owner."},
                    status=status.HTTP_403_FORBIDDEN,
                )

            if membership.role == 20:
                remaining_admins = (
                    WorkspaceMember.objects.select_for_update()
                    .filter(
                        workspace=workspace,
                        role=20,
                        is_active=True,
                        is_instance_admin_access=False,
                        member__is_active=True,
                    )
                    .exclude(pk=membership.pk)
                    .count()
                )
                if remaining_admins == 0:
                    return Response(
                        {"error": "Cannot remove the last active administrator of the workspace."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            membership.is_active = False
            membership.save(update_fields=["is_active", "updated_at"])
            cascade_workspace_member_removal(workspace, membership.member_id)

        return Response(status=status.HTTP_204_NO_CONTENT)


class WorkspaceWebhookV1Endpoint(BaseAPIView):
    """Manage workspace webhooks via v1 API (workspace admin only, SSRF-validated, secret masked on reads)."""

    model = Webhook
    permission_classes = [WorkspaceAdminV1Permission]
    token_scopes = {
        "GET": "workspace:admin",
        "POST": "workspace:admin",
        "PATCH": "workspace:admin",
        "DELETE": "workspace:admin",
    }

    def get(self, request, slug, pk=None):
        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        if pk is not None:
            webhook = get_object_or_404(Webhook, workspace=workspace, pk=pk)
            serializer = WebhookSerializer(webhook, fields=SAFE_WEBHOOK_FIELDS)
            return Response(serializer.data, status=status.HTTP_200_OK)
        webhooks = Webhook.objects.filter(workspace=workspace).order_by("-created_at")
        serializer = WebhookSerializer(webhooks, many=True, fields=SAFE_WEBHOOK_FIELDS)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request, slug):
        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        serializer = WebhookSerializer(
            data=request.data,
            context={"workspace_id": workspace.id, "request": request},
            fields=CREATE_WEBHOOK_FIELDS,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(workspace_id=workspace.id)
        response = Response(serializer.data, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response

    def patch(self, request, slug, pk):
        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        webhook = get_object_or_404(Webhook, workspace=workspace, pk=pk)
        serializer = WebhookSerializer(
            webhook,
            data=request.data,
            context={"workspace_id": workspace.id, "request": request},
            partial=True,
            fields=SAFE_WEBHOOK_FIELDS,
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request, slug, pk):
        workspace = get_object_or_404(Workspace, slug=slug, deleted_at__isnull=True)
        webhook = get_object_or_404(Webhook, workspace=workspace, pk=pk)
        webhook.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
