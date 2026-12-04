# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Telegram bot account linking, one-time link tokens, and notification delivery logs.

Link and token models are plain (hard-deleted) security records rather than soft-deleted BaseModels
so unlinking frees unique constraints cleanly and never retains stale chat bindings.
"""

# Python imports
import uuid

# Django imports
from django.conf import settings
from django.db import models
from django.utils import timezone


class UserTelegramLink(models.Model):
    """Verified 1:1 binding between a Gizmo user and a private Telegram chat."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="telegram_link",
    )
    telegram_user_id = models.BigIntegerField(unique=True, db_index=True)
    telegram_chat_id = models.BigIntegerField(db_index=True)
    telegram_username = models.CharField(max_length=255, blank=True, default="")
    first_name = models.CharField(max_length=255, blank=True, default="")
    last_name = models.CharField(max_length=255, blank=True, default="")
    language_code = models.CharField(max_length=16, blank=True, default="")
    is_active = models.BooleanField(default=True)
    linked_at = models.DateTimeField(default=timezone.now)
    last_notified_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default="")
    consecutive_failures = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Telegram Link"
        verbose_name_plural = "User Telegram Links"
        db_table = "user_telegram_links"
        ordering = ("-linked_at",)

    def __str__(self):
        handle = f"@{self.telegram_username}" if self.telegram_username else str(self.telegram_user_id)
        return f"{self.user_id} <-> {handle}"


class TelegramLinkToken(models.Model):
    """Short-lived, single-use token used to link a user account via `/start <token>`.

    Only the SHA-256 hex digest is persisted in the database.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="telegram_link_tokens",
    )
    token_hash = models.CharField(max_length=64, unique=True, db_index=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Telegram Link Token"
        verbose_name_plural = "Telegram Link Tokens"
        db_table = "telegram_link_tokens"
        ordering = ("-created_at",)

    @property
    def is_valid(self):
        return self.used_at is None and self.expires_at > timezone.now()


class TelegramBotIdempotency(models.Model):
    """Transactional idempotency store for mutating Cloudflare Worker -> Gizmo bot actions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    idempotency_key = models.CharField(max_length=128, unique=True, db_index=True)
    request_hash = models.CharField(max_length=64)
    result = models.JSONField(default=dict)
    expires_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Telegram Bot Idempotency"
        verbose_name_plural = "Telegram Bot Idempotency Records"
        db_table = "bot_idempotency"
        ordering = ("-created_at",)


class TelegramNotificationLog(models.Model):
    """Queue and delivery log for Telegram notifications (immediate, batched, and Outbox)."""

    OUTBOX_STATES = (
        ("pending", "Pending"),
        ("sent", "Sent"),
        ("dead", "Dead"),
        ("cancelled", "Cancelled"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    delivery_id = models.UUIDField(default=uuid.uuid4, unique=True, db_index=True)
    receiver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="telegram_notifications",
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="triggered_telegram_notifications",
        null=True,
        blank=True,
    )
    workspace = models.ForeignKey(
        "db.Workspace",
        on_delete=models.CASCADE,
        related_name="telegram_notifications",
        null=True,
        blank=True,
    )
    project = models.ForeignKey(
        "db.Project",
        on_delete=models.CASCADE,
        related_name="telegram_notifications",
        null=True,
        blank=True,
    )
    entity_identifier = models.UUIDField(null=True, blank=True)
    entity_name = models.CharField(max_length=255, default="issue")
    event_type = models.CharField(max_length=64, blank=True, default="")
    delivery_mode = models.CharField(max_length=16, default="immediate")
    deliver_after = models.DateTimeField(null=True, blank=True)
    state = models.CharField(max_length=16, choices=OUTBOX_STATES, default="pending", db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    lease_until = models.DateTimeField(null=True, blank=True, db_index=True)
    data = models.JSONField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    error_message = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Telegram Notification Log"
        verbose_name_plural = "Telegram Notification Logs"
        db_table = "telegram_notification_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["processed_at", "receiver"], name="tg_notif_proc_recv_idx"),
            models.Index(fields=["deliver_after", "processed_at"], name="tg_notif_deliver_idx"),
            models.Index(fields=["sent_at"], name="tg_notif_sent_at_idx"),
            models.Index(fields=["created_at"], name="tg_notif_created_at_idx"),
            models.Index(fields=["state", "next_attempt_at", "lease_until"], name="tg_notif_outbox_idx"),
        ]
