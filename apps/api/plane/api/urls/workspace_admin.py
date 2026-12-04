# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.api.views import (
    WorkspaceMemberManageV1Endpoint,
    WorkspaceSettingsV1Endpoint,
    WorkspaceWebhookV1Endpoint,
)

urlpatterns = [
    path(
        "workspaces/<str:slug>/settings/",
        WorkspaceSettingsV1Endpoint.as_view(),
        name="workspace-settings-v1",
    ),
    path(
        "workspaces/<str:slug>/members/<uuid:pk>/",
        WorkspaceMemberManageV1Endpoint.as_view(),
        name="workspace-member-manage-v1",
    ),
    path(
        "workspaces/<str:slug>/webhooks/",
        WorkspaceWebhookV1Endpoint.as_view(),
        name="workspace-webhooks-v1",
    ),
    path(
        "workspaces/<str:slug>/webhooks/<uuid:pk>/",
        WorkspaceWebhookV1Endpoint.as_view(),
        name="workspace-webhook-detail-v1",
    ),
]
