# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import uuid

# Django imports
from django.conf import settings
from django.db import models


SMTP_LOG_STATUS_SENT = "sent"
SMTP_LOG_STATUS_FAILED = "failed"
SMTP_LOG_STATUSES = (
    (SMTP_LOG_STATUS_SENT, "Sent"),
    (SMTP_LOG_STATUS_FAILED, "Failed"),
)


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
    # Opt-in verbose capture of every outbound SMTP message with full body/headers/status.
    verbose_logging_enabled = models.BooleanField(default=False)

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


class SmtpDeliveryLog(models.Model):
    """Verbose outbound SMTP delivery log (captured only when verbose_logging_enabled is True)."""

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    status = models.CharField(
        max_length=16,
        choices=SMTP_LOG_STATUSES,
        default=SMTP_LOG_STATUS_SENT,
        db_index=True,
    )
    from_email = models.CharField(max_length=512, blank=True, default="")
    to_emails = models.JSONField(default=list, blank=True)
    cc_emails = models.JSONField(default=list, blank=True)
    bcc_emails = models.JSONField(default=list, blank=True)
    reply_to = models.JSONField(default=list, blank=True)
    recipients_text = models.TextField(blank=True, default="")
    subject = models.CharField(max_length=998, blank=True, default="")
    body_text = models.TextField(blank=True, default="")
    body_html = models.TextField(blank=True, default="")
    body_truncated = models.BooleanField(default=False)
    attachments = models.JSONField(default=list, blank=True)
    smtp_host = models.CharField(max_length=255, blank=True, default="")
    smtp_port = models.PositiveIntegerField(null=True, blank=True)
    use_tls = models.BooleanField(default=False)
    use_ssl = models.BooleanField(default=False)
    source = models.CharField(max_length=32, blank=True, default="smtp", db_index=True)
    error_message = models.TextField(blank=True, default="")
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "SMTP delivery log"
        verbose_name_plural = "SMTP delivery logs"
        db_table = "smtp_delivery_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "created_at"], name="smtp_delive_status_66f5a3_idx"),
            models.Index(fields=["source", "created_at"], name="smtp_delive_source_8e0f1c_idx"),
        ]
