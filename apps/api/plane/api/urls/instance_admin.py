# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.api.views import (
    InstanceInfoV1Endpoint,
    InstanceMcpV1Endpoint,
    InstanceSmtpTestV1Endpoint,
    InstanceSmtpV1Endpoint,
    InstanceTelegramLinksV1Endpoint,
    InstanceTelegramV1Endpoint,
    InstanceTelegramVerifyV1Endpoint,
    InstanceTelegramWebhookV1Endpoint,
    InstanceUsersV1Endpoint,
    InstanceWorkspaceMembersV1Endpoint,
    InstanceWorkspacesV1Endpoint,
)

urlpatterns = [
    path("instance/", InstanceInfoV1Endpoint.as_view(), name="v1-instance-info"),
    path("instance/smtp/", InstanceSmtpV1Endpoint.as_view(), name="v1-instance-smtp"),
    path("instance/smtp/test/", InstanceSmtpTestV1Endpoint.as_view(), name="v1-instance-smtp-test"),
    path("instance/telegram/", InstanceTelegramV1Endpoint.as_view(), name="v1-instance-telegram"),
    path("instance/telegram/verify/", InstanceTelegramVerifyV1Endpoint.as_view(), name="v1-instance-telegram-verify"),
    path("instance/telegram/webhook/", InstanceTelegramWebhookV1Endpoint.as_view(), name="v1-instance-telegram-webhook"),
    path("instance/telegram/links/", InstanceTelegramLinksV1Endpoint.as_view(), name="v1-instance-telegram-links"),
    path(
        "instance/telegram/links/<uuid:pk>/",
        InstanceTelegramLinksV1Endpoint.as_view(),
        name="v1-instance-telegram-link-detail",
    ),
    path("instance/mcp/", InstanceMcpV1Endpoint.as_view(), name="v1-instance-mcp"),
    path("instance/workspaces/", InstanceWorkspacesV1Endpoint.as_view(), name="v1-instance-workspaces"),
    path("instance/workspaces/<uuid:pk>/", InstanceWorkspacesV1Endpoint.as_view(), name="v1-instance-workspace-detail"),
    path(
        "instance/workspaces/<uuid:workspace_id>/members/",
        InstanceWorkspaceMembersV1Endpoint.as_view(),
        name="v1-instance-workspace-members",
    ),
    path(
        "instance/workspaces/<uuid:workspace_id>/members/<uuid:pk>/",
        InstanceWorkspaceMembersV1Endpoint.as_view(),
        name="v1-instance-workspace-member-detail",
    ),
    path("instance/users/", InstanceUsersV1Endpoint.as_view(), name="v1-instance-users"),
    path("instance/users/<uuid:pk>/", InstanceUsersV1Endpoint.as_view(), name="v1-instance-user-detail"),
]
