# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from django.urls import path


from plane.app.views import (
    NotificationViewSet,
    UnreadNotificationEndpoint,
    MarkAllReadNotificationViewSet,
    UserNotificationPreferenceEndpoint,
    UserNotificationScopesEndpoint,
    UserTelegramEndpoint,
    UserTelegramLinkEndpoint,
    UserTelegramTestEndpoint,
    TelegramWebhookEndpoint,
    TelegramWorkerActionEndpoint,
)


urlpatterns = [
    path(
        "workspaces/<str:slug>/users/notifications/",
        NotificationViewSet.as_view({"get": "list"}),
        name="notifications",
    ),
    path(
        "workspaces/<str:slug>/users/notifications/<uuid:pk>/",
        NotificationViewSet.as_view({"get": "retrieve", "patch": "partial_update", "delete": "destroy"}),
        name="notifications",
    ),
    path(
        "workspaces/<str:slug>/users/notifications/<uuid:pk>/read/",
        NotificationViewSet.as_view({"post": "mark_read", "delete": "mark_unread"}),
        name="notifications",
    ),
    path(
        "workspaces/<str:slug>/users/notifications/<uuid:pk>/archive/",
        NotificationViewSet.as_view({"post": "archive", "delete": "unarchive"}),
        name="notifications",
    ),
    path(
        "workspaces/<str:slug>/users/notifications/unread/",
        UnreadNotificationEndpoint.as_view(),
        name="unread-notifications",
    ),
    path(
        "workspaces/<str:slug>/users/notifications/mark-all-read/",
        MarkAllReadNotificationViewSet.as_view({"post": "create"}),
        name="mark-all-read-notifications",
    ),
    path(
        "users/me/notification-preferences/",
        UserNotificationPreferenceEndpoint.as_view(),
        name="user-notification-preferences",
    ),
    path(
        "users/me/notification-scopes/",
        UserNotificationScopesEndpoint.as_view(),
        name="user-notification-scopes",
    ),
    path(
        "users/me/telegram/",
        UserTelegramEndpoint.as_view(),
        name="user-telegram",
    ),
    path(
        "users/me/telegram/link/",
        UserTelegramLinkEndpoint.as_view(),
        name="user-telegram-link",
    ),
    path(
        "users/me/telegram/test/",
        UserTelegramTestEndpoint.as_view(),
        name="user-telegram-test",
    ),
    path(
        "integrations/telegram/webhook/",
        TelegramWebhookEndpoint.as_view(),
        name="telegram-webhook",
    ),
    path(
        "integrations/telegram/worker/action/",
        TelegramWorkerActionEndpoint.as_view(),
        name="telegram-worker-action",
    ),
]
