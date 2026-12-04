# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.conf import settings
from django.db import models


class EmailNotificationSettings(models.Model):
    """Instance-wide policy for user email notifications over SMTP (singleton, edited in God Mode)."""

    SINGLETON_PK = 1

    # Master switch for user email notifications (requires SMTP enabled & configured).
    enabled = models.BooleanField(default=True)
    # Default email notification opt-in for newly registered users (ON by default).
    default_user_enabled = models.BooleanField(default=True)
    # Whether users may choose immediate email delivery in addition to batched digests.
    allow_immediate_delivery = models.BooleanField(default=True)
    # Stacking/digest batch window in minutes.
    batch_interval_minutes = models.PositiveSmallIntegerField(default=5)
    # Privacy control: include comment body text in email notifications.
    include_comment_body = models.BooleanField(default=True)
    # Per-user hourly rate limit to protect SMTP quotas and prevent mail storms.
    rate_limit_per_user_per_hour = models.PositiveIntegerField(default=60)

    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "Email notification settings"
        verbose_name_plural = "Email notification settings"
        db_table = "email_notification_settings"

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        instance, _ = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return instance
