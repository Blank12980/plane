# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Third Party Imports
from rest_framework import serializers

# Module imports
from .base import BaseSerializer
from .user import UserLiteSerializer
from plane.db.models import Workspace, WorkspaceSlugAlias
from plane.utils.constants import RESTRICTED_WORKSPACE_SLUGS
from plane.utils.workspace_slug import normalize_workspace_slug


class WorkspaceSerializer(BaseSerializer):
    owner = UserLiteSerializer(read_only=True)
    logo_url = serializers.CharField(read_only=True)
    total_projects = serializers.IntegerField(read_only=True)
    total_members = serializers.IntegerField(read_only=True)

    def validate_slug(self, value):
        normalized = normalize_workspace_slug(value)
        # Check if the slug is restricted
        if normalized in RESTRICTED_WORKSPACE_SLUGS:
            raise serializers.ValidationError("Slug is not valid")
        # Check uniqueness case-insensitively against workspaces and active aliases
        if (
            Workspace.objects.filter(slug__iexact=normalized).exists()
            or WorkspaceSlugAlias.objects.filter(slug__iexact=normalized, deleted_at__isnull=True).exists()
        ):
            raise serializers.ValidationError("Slug is already in use")
        return normalized

    class Meta:
        model = Workspace
        fields = "__all__"
        read_only_fields = [
            "id",
            "created_by",
            "updated_by",
            "created_at",
            "updated_at",
            "owner",
            "logo_url",
        ]
