# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path

from plane.api.views import (
    UserEndpoint,
    UserNotificationPreferencesV1Endpoint,
    UserNotificationScopesV1Endpoint,
    UserSettingsV1Endpoint,
    UserTelegramLinkV1Endpoint,
    UserTelegramTestV1Endpoint,
    UserTelegramV1Endpoint,
    UserTokenEndpoint,
    UserWorkspacesEndpoint,
)

urlpatterns = [
    path(
        "users/me/",
        UserEndpoint.as_view(),
        name="users",
    ),
    path(
        "users/me/settings/",
        UserSettingsV1Endpoint.as_view(),
        name="user-settings-v1",
    ),
    path(
        "users/me/notification-preferences/",
        UserNotificationPreferencesV1Endpoint.as_view(),
        name="user-notification-preferences-v1",
    ),
    path(
        "users/me/notification-scopes/",
        UserNotificationScopesV1Endpoint.as_view(),
        name="user-notification-scopes-v1",
    ),
    path(
        "users/me/telegram/",
        UserTelegramV1Endpoint.as_view(),
        name="user-telegram-v1",
    ),
    path(
        "users/me/telegram/link/",
        UserTelegramLinkV1Endpoint.as_view(),
        name="user-telegram-link-v1",
    ),
    path(
        "users/me/telegram/test/",
        UserTelegramTestV1Endpoint.as_view(),
        name="user-telegram-test-v1",
    ),
    path(
        "users/me/workspaces/",
        UserWorkspacesEndpoint.as_view(),
        name="user-workspaces",
    ),
    path(
        "users/me/token/",
        UserTokenEndpoint.as_view(),
        name="user-token",
    ),
]
