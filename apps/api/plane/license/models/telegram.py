# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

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
