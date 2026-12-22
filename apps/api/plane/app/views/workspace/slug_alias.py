# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.db import IntegrityError

# Third party imports
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

# Module imports
from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import WorkSpaceSerializer, WorkspaceSlugAliasSerializer
from plane.app.views.base import BaseAPIView, BaseViewSet
from plane.db.models import Workspace, WorkspaceMember, WorkspaceSlugAlias
from plane.utils.project_access import is_instance_admin
from plane.utils.workspace_slug import (
    WorkspaceSlugError,
    change_workspace_slug,
    check_workspace_slug_availability,
    invalidate_workspace_slug_cache,
    normalize_workspace_slug,
)


def _user_can_access_workspace(user, workspace: Workspace) -> bool:
    if is_instance_admin(user):
        return True
    return WorkspaceMember.objects.filter(
        workspace=workspace,
        member=user,
        is_active=True,
        is_instance_admin_access=False,
    ).exists()


def _serialize_workspace_for_user(workspace: Workspace, user) -> dict:
    member_count = WorkspaceMember.objects.filter(
        workspace=workspace,
        member__is_bot=False,
        is_active=True,
        is_instance_admin_access=False,
    ).count()
    member_role = (
        WorkspaceMember.objects.filter(workspace=workspace, member=user, is_active=True)
        .values_list("role", flat=True)
        .first()
    )
    workspace.total_members = member_count
    workspace.role = member_role if member_role is not None else ROLE.ADMIN.value
    return WorkSpaceSerializer(workspace).data


class WorkspaceSlugResolveEndpoint(BaseAPIView):
    """Resolve a workspace primary slug or active alias to its canonical slug for the signed-in user."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        raw_slug = request.GET.get("slug", "")
        slug = normalize_workspace_slug(raw_slug)
        if not slug:
            return Response({"error": "Workspace slug is required"}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.filter(slug__iexact=slug).first()
        is_alias = False
        if workspace is None:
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
                workspace = alias.workspace
                is_alias = True

        if workspace is None or not _user_can_access_workspace(request.user, workspace):
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        return Response(
            {
                "workspace_id": str(workspace.id),
                "canonical_slug": workspace.slug,
                "requested_slug": slug,
                "is_alias": is_alias,
            },
            status=status.HTTP_200_OK,
        )


class WorkspaceSlugChangeEndpoint(BaseAPIView):
    """Change a workspace's primary URL (slug) with explicit confirmation."""

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def post(self, request, slug):
        workspace = Workspace.objects.filter(slug__iexact=normalize_workspace_slug(slug)).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        new_slug = normalize_workspace_slug(request.data.get("new_slug"))
        confirm_slug = normalize_workspace_slug(request.data.get("confirm_slug"))
        raw_keep = request.data.get("keep_previous_as_alias", True)
        if isinstance(raw_keep, str):
            keep_previous_as_alias = raw_keep.lower() not in ("false", "0", "no")
        else:
            keep_previous_as_alias = bool(raw_keep)

        if not new_slug:
            return Response({"error": "Укажите новый URL пространства."}, status=status.HTTP_400_BAD_REQUEST)

        if confirm_slug != new_slug:
            return Response(
                {"error": "Подтверждение не совпадает с новым URL пространства."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            updated = change_workspace_slug(
                workspace,
                new_slug,
                keep_previous_as_alias=keep_previous_as_alias,
                actor=request.user,
            )
        except WorkspaceSlugError as exc:
            return Response({"error": exc.message, "code": exc.code}, status=exc.status_code)
        except IntegrityError:
            return Response(
                {"error": "Этот URL уже занят другим рабочим пространством или дополнительной ссылкой."},
                status=status.HTTP_409_CONFLICT,
            )

        return Response(_serialize_workspace_for_user(updated, request.user), status=status.HTTP_200_OK)


class WorkspaceSlugAliasViewSet(BaseViewSet):
    """CRUD and promotion controls for workspace additional URLs (redirect aliases)."""

    model = WorkspaceSlugAlias
    serializer_class = WorkspaceSlugAliasSerializer

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(workspace__slug__iexact=normalize_workspace_slug(self.kwargs.get("slug")))
            .order_by("-created_at")
        )

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def list(self, request, slug):
        aliases = self.get_queryset()
        return Response(WorkspaceSlugAliasSerializer(aliases, many=True).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def create(self, request, slug):
        workspace = Workspace.objects.filter(slug__iexact=normalize_workspace_slug(slug)).first()
        if workspace is None:
            return Response({"error": "Workspace not found"}, status=status.HTTP_404_NOT_FOUND)

        raw_alias_slug = request.data.get("slug")
        alias_slug = normalize_workspace_slug(raw_alias_slug)
        raw_active = request.data.get("is_active", True)
        if isinstance(raw_active, str):
            is_active = raw_active.lower() not in ("false", "0", "no")
        else:
            is_active = bool(raw_active)

        available, reason, _ = check_workspace_slug_availability(alias_slug)
        if not available:
            error_messages = {
                "required": "Укажите дополнительный URL.",
                "too_long": "URL не должен превышать 48 символов.",
                "invalid_format": "URL может содержать только латинские буквы, цифры, дефис (-) и подчёркивание (_).",
                "restricted": "Этот URL зарезервирован системой и недоступен.",
                "taken": "Этот URL уже занят рабочим пространством.",
                "alias_taken": "Этот URL уже используется как дополнительная ссылка.",
            }
            status_code = (
                status.HTTP_409_CONFLICT if reason in ("taken", "alias_taken") else status.HTTP_400_BAD_REQUEST
            )
            return Response(
                {"error": error_messages.get(reason or "", "Указанный URL недоступен."), "code": reason},
                status=status_code,
            )

        try:
            alias = WorkspaceSlugAlias.objects.create(
                workspace=workspace,
                slug=alias_slug,
                is_active=is_active,
                created_by=request.user,
            )
        except IntegrityError:
            return Response(
                {"error": "Этот URL уже используется как дополнительная ссылка."},
                status=status.HTTP_409_CONFLICT,
            )

        invalidate_workspace_slug_cache(alias_slug)
        return Response(WorkspaceSlugAliasSerializer(alias).data, status=status.HTTP_201_CREATED)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def partial_update(self, request, slug, pk):
        alias = self.get_queryset().filter(pk=pk).first()
        if alias is None:
            return Response({"error": "Дополнительный URL не найден."}, status=status.HTTP_404_NOT_FOUND)

        old_slug = alias.slug
        update_fields = ["updated_at"]

        if "slug" in request.data:
            new_slug = normalize_workspace_slug(request.data.get("slug"))
            if new_slug != old_slug:
                available, reason, _ = check_workspace_slug_availability(new_slug)
                if not available:
                    status_code = (
                        status.HTTP_409_CONFLICT
                        if reason in ("taken", "alias_taken")
                        else status.HTTP_400_BAD_REQUEST
                    )
                    return Response(
                        {"error": "Указанный URL недоступен или уже занят.", "code": reason},
                        status=status_code,
                    )
                alias.slug = new_slug
                update_fields.append("slug")

        if "is_active" in request.data:
            raw_active = request.data.get("is_active")
            if isinstance(raw_active, str):
                alias.is_active = raw_active.lower() not in ("false", "0", "no")
            else:
                alias.is_active = bool(raw_active)
            update_fields.append("is_active")

        alias.updated_by = request.user
        update_fields.append("updated_by")
        try:
            alias.save(update_fields=update_fields)
        except IntegrityError:
            return Response(
                {"error": "Этот URL уже используется как дополнительная ссылка."},
                status=status.HTTP_409_CONFLICT,
            )

        invalidate_workspace_slug_cache(old_slug, alias.slug)
        return Response(WorkspaceSlugAliasSerializer(alias).data, status=status.HTTP_200_OK)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def destroy(self, request, slug, pk):
        alias = self.get_queryset().filter(pk=pk).first()
        if alias is None:
            return Response({"error": "Дополнительный URL не найден."}, status=status.HTTP_404_NOT_FOUND)

        old_slug = alias.slug
        alias.is_active = False
        alias.save(update_fields=["is_active", "updated_at"])
        alias.delete()
        invalidate_workspace_slug_cache(old_slug)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @allow_permission([ROLE.ADMIN], level="WORKSPACE")
    def make_primary(self, request, slug, pk):
        alias = self.get_queryset().select_related("workspace").filter(pk=pk).first()
        if alias is None:
            return Response({"error": "Дополнительный URL не найден."}, status=status.HTTP_404_NOT_FOUND)

        confirm_slug = normalize_workspace_slug(request.data.get("confirm_slug"))
        if confirm_slug != normalize_workspace_slug(alias.slug):
            return Response(
                {"error": "Подтверждение не совпадает с выбранным URL."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        raw_keep = request.data.get("keep_previous_as_alias", True)
        if isinstance(raw_keep, str):
            keep_previous_as_alias = raw_keep.lower() not in ("false", "0", "no")
        else:
            keep_previous_as_alias = bool(raw_keep)

        try:
            updated = change_workspace_slug(
                alias.workspace,
                alias.slug,
                keep_previous_as_alias=keep_previous_as_alias,
                actor=request.user,
            )
        except WorkspaceSlugError as exc:
            return Response({"error": exc.message, "code": exc.code}, status=exc.status_code)

        return Response(_serialize_workspace_for_user(updated, request.user), status=status.HTTP_200_OK)
