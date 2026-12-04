# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.conf import settings
from django.db import models

# Module imports
from .base import BaseModel


class Notification(BaseModel):
    workspace = models.ForeignKey("db.Workspace", related_name="notifications", on_delete=models.CASCADE)
    project = models.ForeignKey("db.Project", related_name="notifications", on_delete=models.CASCADE, null=True)
    data = models.JSONField(null=True)
    entity_identifier = models.UUIDField(null=True)
    entity_name = models.CharField(max_length=255)
    title = models.TextField()
    message = models.JSONField(null=True)
    message_html = models.TextField(blank=True, default="<p></p>")
    message_stripped = models.TextField(blank=True, null=True)
    sender = models.CharField(max_length=255)
    triggered_by = models.ForeignKey(
        "db.User",
        related_name="triggered_notifications",
        on_delete=models.SET_NULL,
        null=True,
    )
    receiver = models.ForeignKey("db.User", related_name="received_notifications", on_delete=models.CASCADE)
    read_at = models.DateTimeField(null=True)
    snoozed_till = models.DateTimeField(null=True)
    archived_at = models.DateTimeField(null=True)

    class Meta:
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"
        db_table = "notifications"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["entity_identifier"], name="notif_entity_identifier_idx"),
            models.Index(fields=["entity_name"], name="notif_entity_name_idx"),
            models.Index(fields=["read_at"], name="notif_read_at_idx"),
            models.Index(fields=["receiver", "read_at"], name="notif_entity_idx"),
            models.Index(
                fields=["receiver", "workspace", "read_at", "created_at"],
                name="notif_receiver_status_idx",
            ),
            models.Index(
                fields=["receiver", "workspace", "entity_name", "read_at"],
                name="notif_receiver_entity_idx",
            ),
            models.Index(
                fields=["receiver", "workspace", "snoozed_till", "archived_at"],
                name="notif_receiver_state_idx",
            ),
            models.Index(
                fields=["receiver", "workspace", "sender"],
                name="notif_receiver_sender_idx",
            ),
            models.Index(
                fields=["workspace", "entity_identifier", "entity_name"],
                name="notif_entity_lookup_idx",
            ),
        ]

    def __str__(self):
        """Return name of the notifications"""
        return f"{self.receiver.email} <{self.workspace.name}>"


def get_default_preference():
    return {
        "property_change": {"email": True},
        "state": {"email": True},
        "comment": {"email": True},
        "mentions": {"email": True},
    }


def default_email_preferences():
    return {
        "events": {
            "property_change": True,
            "state_change": True,
            "issue_completed": True,
            "comment": True,
            "mention": True,
            "assigned": True,
            "time_budget": True,
        },
        "relations": {
            "created": True,
            "assigned": True,
            "subscribed": True,
            "mentioned": True,
        },
        "delivery_mode": "batched",
        "quiet_hours": {
            "enabled": False,
            "start": "22:00",
            "end": "08:00",
            "mute": True,
        },
        "muted_workspace_ids": [],
        "muted_project_ids": [],
        "workspace_overrides": {},
        "project_overrides": {},
    }


def default_telegram_preferences():
    return {
        "events": {
            "property_change": False,
            "state_change": True,
            "issue_completed": True,
            "comment": True,
            "mention": True,
            "assigned": True,
            "time_budget": True,
        },
        "relations": {
            "created": True,
            "assigned": True,
            "subscribed": True,
            "mentioned": True,
        },
        "delivery_mode": "immediate",
        "include_comment_body": True,
        "include_link": True,
        "quiet_hours": {
            "enabled": False,
            "start": "22:00",
            "end": "08:00",
            "mute": True,
        },
        "muted_workspace_ids": [],
        "muted_project_ids": [],
        "workspace_overrides": {},
        "project_overrides": {},
    }


class UserNotificationPreference(BaseModel):
    # user it is related to
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preferences",
    )
    # workspace if it is applicable
    workspace = models.ForeignKey(
        "db.Workspace",
        on_delete=models.CASCADE,
        related_name="workspace_notification_preferences",
        null=True,
    )
    # project
    project = models.ForeignKey(
        "db.Project",
        on_delete=models.CASCADE,
        related_name="project_notification_preferences",
        null=True,
    )

    # legacy flat preference fields (synced with email_preferences.events for backwards compatibility)
    property_change = models.BooleanField(default=True)
    state_change = models.BooleanField(default=True)
    comment = models.BooleanField(default=True)
    mention = models.BooleanField(default=True)
    issue_completed = models.BooleanField(default=True)

    # per-channel master toggles (email ON by default, telegram OFF by default)
    email_enabled = models.BooleanField(default=True)
    telegram_enabled = models.BooleanField(default=False)

    # flexible per-channel structured rules (events, relations, delivery_mode, quiet_hours, workspace/project overrides)
    email_preferences = models.JSONField(default=default_email_preferences, blank=True)
    telegram_preferences = models.JSONField(default=default_telegram_preferences, blank=True)

    class Meta:
        verbose_name = "UserNotificationPreference"
        verbose_name_plural = "UserNotificationPreferences"
        db_table = "user_notification_preferences"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["user"],
                condition=models.Q(workspace__isnull=True, project__isnull=True, deleted_at__isnull=True),
                name="uniq_global_user_notif_pref",
            )
        ]

    def __str__(self):
        """Return the user"""
        return f"<{self.user}>"


class EmailNotificationLog(BaseModel):
    # receiver
    receiver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="email_notifications",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="triggered_emails",
        null=True,
        blank=True,
    )
    # entity - can be issues, pages, module, project, etc.
    entity_identifier = models.UUIDField(null=True)
    entity_name = models.CharField(max_length=255)
    # event classification & delivery scheduling
    event_type = models.CharField(max_length=64, blank=True, default="")
    delivery_mode = models.CharField(max_length=16, default="batched")
    deliver_after = models.DateTimeField(null=True, blank=True)
    # data
    data = models.JSONField(null=True)
    # sent at
    processed_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField(null=True)
    error_message = models.CharField(max_length=500, blank=True, default="")
    entity = models.CharField(max_length=200)
    old_value = models.CharField(max_length=300, blank=True, null=True)
    new_value = models.CharField(max_length=300, blank=True, null=True)

    class Meta:
        verbose_name = "Email Notification Log"
        verbose_name_plural = "Email Notification Logs"
        db_table = "email_notification_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["processed_at", "deliver_after"], name="email_notif_proc_deliv_idx"),
        ]
