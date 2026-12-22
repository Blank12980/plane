# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import uuid

# Django imports
from django.conf import settings
from django.db import models


TELEGRAM_DELIVERY_MODE_WEBHOOK = "webhook"
TELEGRAM_DELIVERY_MODE_POLLING = "polling"
TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER = "cloudflare_worker"
TELEGRAM_DELIVERY_MODES = (
    (TELEGRAM_DELIVERY_MODE_WEBHOOK, "Webhook"),
    (TELEGRAM_DELIVERY_MODE_POLLING, "Long polling"),
    (TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER, "Cloudflare Worker"),
)

TELEGRAM_LOG_STATUS_SENT = "sent"
TELEGRAM_LOG_STATUS_FAILED = "failed"
TELEGRAM_LOG_STATUS_RETRY = "retry"
TELEGRAM_LOG_STATUS_DEAD = "dead"
TELEGRAM_LOG_STATUS_AUTH_ERROR = "auth_error"
TELEGRAM_LOG_STATUSES = (
    (TELEGRAM_LOG_STATUS_SENT, "Sent"),
    (TELEGRAM_LOG_STATUS_FAILED, "Failed"),
    (TELEGRAM_LOG_STATUS_RETRY, "Retry"),
    (TELEGRAM_LOG_STATUS_DEAD, "Dead"),
    (TELEGRAM_LOG_STATUS_AUTH_ERROR, "Auth error"),
)


class TelegramSettings(models.Model):
    """Instance-wide Telegram bot configuration and notification policy (singleton, edited in God Mode)."""

    SINGLETON_PK = 1

    # Master switch for Telegram bot and notifications (OFF by default).
    enabled = models.BooleanField(default=False)
    # Fernet-encrypted BotFather API token; never exposed in plaintext in API responses.
    bot_token_encrypted = models.TextField(blank=True, default="")
    # Fernet-encrypted optional HTTPS/HTTP/SOCKS5 proxy URL used exclusively for Telegram Bot API requests.
    proxy_url_encrypted = models.TextField(blank=True, default="")
    # Public bot handle without leading '@' (populated via Telegram getMe).
    bot_username = models.CharField(max_length=128, blank=True, default="")
    bot_display_name = models.CharField(max_length=255, blank=True, default="")
    # How bot updates and deliveries run: webhook, polling, or cloudflare_worker.
    delivery_mode = models.CharField(
        max_length=24,
        choices=TELEGRAM_DELIVERY_MODES,
        default=TELEGRAM_DELIVERY_MODE_WEBHOOK,
    )
    # Cloudflare Worker deployment URL & shared secrets (Fernet-encrypted; Worker holds BOT_TOKEN).
    worker_url = models.CharField(max_length=500, blank=True, default="")
    worker_api_key_encrypted = models.TextField(blank=True, default="")
    worker_hmac_secret_encrypted = models.TextField(blank=True, default="")
    # Fernet-encrypted secret verified via X-Telegram-Bot-Api-Secret-Token header on webhook calls.
    webhook_secret_encrypted = models.TextField(blank=True, default="")
    webhook_url = models.CharField(max_length=500, blank=True, default="")
    webhook_registered_at = models.DateTimeField(null=True, blank=True)
    # Default Telegram delivery opt-in for new users (OFF by default).
    default_user_enabled = models.BooleanField(default=False)
    # Whether users may link/unlink their own Telegram accounts from profile settings or MCP.
    allow_user_linking = models.BooleanField(default=True)
    # Whether users may pick immediate delivery (if False, all Telegram notifications are batched every 5 min).
    allow_immediate_delivery = models.BooleanField(default=True)
    # Instance privacy control: if False, comment body text is omitted from Telegram messages.
    include_comment_body_allowed = models.BooleanField(default=True)
    # Per-user flood guard (messages per minute).
    rate_limit_per_user_per_minute = models.PositiveIntegerField(default=20)
    # Opt-in verbose capture of every outbound Telegram bot message with full text/status.
    verbose_logging_enabled = models.BooleanField(default=False)
    # Last processed update_id + 1 for long-polling mode.
    last_polling_offset = models.BigIntegerField(default=0)

    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "Telegram settings"
        verbose_name_plural = "Telegram settings"
        db_table = "telegram_settings"

    def save(self, *args, **kwargs):
        self.pk = self.SINGLETON_PK
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        instance, _ = cls.objects.get_or_create(pk=cls.SINGLETON_PK)
        return instance


class TelegramDeliveryLog(models.Model):
    """Verbose outbound Telegram bot delivery log (captured only when verbose_logging_enabled is True)."""

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    status = models.CharField(
        max_length=16,
        choices=TELEGRAM_LOG_STATUSES,
        default=TELEGRAM_LOG_STATUS_SENT,
        db_index=True,
    )
    delivery_mode = models.CharField(max_length=24, blank=True, default="", db_index=True)
    bot_username = models.CharField(max_length=128, blank=True, default="")
    chat_id = models.BigIntegerField(db_index=True)
    recipient_user_id = models.UUIDField(null=True, blank=True, db_index=True)
    recipient_email = models.CharField(max_length=255, blank=True, default="")
    recipient_username = models.CharField(max_length=255, blank=True, default="")
    recipient_display = models.CharField(max_length=255, blank=True, default="")
    event_type = models.CharField(max_length=64, blank=True, default="", db_index=True)
    delivery_id = models.CharField(max_length=128, blank=True, default="")
    parse_mode = models.CharField(max_length=32, blank=True, default="")
    message_text = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    telegram_message_id = models.BigIntegerField(null=True, blank=True)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    error_code = models.IntegerField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")
    proxy_used = models.BooleanField(default=False)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Telegram delivery log"
        verbose_name_plural = "Telegram delivery logs"
        db_table = "telegram_delivery_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "created_at"], name="telegram_de_status_7b2d1a_idx"),
            models.Index(fields=["event_type", "created_at"], name="telegram_de_event_t_4c9e2b_idx"),
        ]
