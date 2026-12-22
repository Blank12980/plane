# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""God Mode endpoints for managing Email Notification policies and Telegram Bot integration."""

# Python imports
from datetime import timedelta
from typing import Any

# Django imports
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

# Third party imports
from rest_framework import serializers, status
from rest_framework.response import Response

# Module imports
from .base import BaseAPIView
from plane.db.models import (
    EmailNotificationLog,
    TelegramNotificationLog,
    UserNotificationPreference,
    UserTelegramLink,
)
from plane.license.api.permissions import InstanceSuperAdminPermission
from plane.license.models import (
    SMTP_LOG_STATUS_FAILED,
    SMTP_LOG_STATUS_SENT,
    TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER,
    TELEGRAM_DELIVERY_MODE_POLLING,
    TELEGRAM_DELIVERY_MODE_WEBHOOK,
    TELEGRAM_LOG_STATUS_AUTH_ERROR,
    TELEGRAM_LOG_STATUS_DEAD,
    TELEGRAM_LOG_STATUS_FAILED,
    TELEGRAM_LOG_STATUS_RETRY,
    TELEGRAM_LOG_STATUS_SENT,
    EmailNotificationSettings,
    SmtpDeliveryLog,
    TelegramDeliveryLog,
    TelegramSettings,
)
from plane.license.utils.encryption import encrypt_data
from plane.notifications.cloudflare_worker_client import (
    CloudflareWorkerClient,
    validate_worker_url,
)
from plane.notifications.email_service import (
    get_email_notification_policy,
    get_smtp_status,
    invalidate_email_notification_policy,
)
from plane.notifications.telegram_client import (
    TelegramAPIError,
    TelegramBotClient,
    is_valid_bot_token_format,
    validate_proxy_url,
)
from plane.notifications.telegram_service import (
    BOT_USERNAME_PATTERN,
    compute_default_webhook_url,
    ensure_webhook_secret,
    generate_worker_secret_hex,
    get_bot_client,
    get_decrypted_bot_token,
    get_decrypted_proxy_url,
    get_decrypted_worker_hmac_secret,
    get_telegram_policy,
    get_worker_client,
    invalidate_telegram_policy,
    unlink_user_telegram,
    validate_webhook_url,
)
from plane.utils.cache import invalidate_cache


class EmailNotificationSettingsSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    default_user_enabled = serializers.BooleanField(required=False)
    allow_immediate_delivery = serializers.BooleanField(required=False)
    batch_interval_minutes = serializers.IntegerField(required=False, min_value=1, max_value=60)
    include_comment_body = serializers.BooleanField(required=False)
    rate_limit_per_user_per_hour = serializers.IntegerField(required=False, min_value=1, max_value=1000)
    verbose_logging_enabled = serializers.BooleanField(required=False)


class TelegramSettingsUpdateSerializer(serializers.Serializer):
    enabled = serializers.BooleanField(required=False)
    bot_token = serializers.CharField(required=False, allow_blank=True, max_length=256, write_only=True)
    clear_bot_token = serializers.BooleanField(required=False, default=False)
    proxy_url = serializers.CharField(required=False, allow_blank=True, max_length=512, write_only=True)
    clear_proxy_url = serializers.BooleanField(required=False, default=False)
    delivery_mode = serializers.ChoiceField(
        choices=[
            TELEGRAM_DELIVERY_MODE_WEBHOOK,
            TELEGRAM_DELIVERY_MODE_POLLING,
            TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER,
        ],
        required=False,
    )
    worker_url = serializers.CharField(required=False, allow_blank=True, max_length=500)
    worker_api_key = serializers.CharField(required=False, allow_blank=True, max_length=256, write_only=True)
    clear_worker_api_key = serializers.BooleanField(required=False, default=False)
    worker_hmac_secret = serializers.CharField(required=False, allow_blank=True, max_length=256, write_only=True)
    clear_worker_hmac_secret = serializers.BooleanField(required=False, default=False)
    bot_username = serializers.CharField(required=False, allow_blank=True, max_length=128)
    bot_display_name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    default_user_enabled = serializers.BooleanField(required=False)
    allow_user_linking = serializers.BooleanField(required=False)
    allow_immediate_delivery = serializers.BooleanField(required=False)
    include_comment_body_allowed = serializers.BooleanField(required=False)
    rate_limit_per_user_per_minute = serializers.IntegerField(required=False, min_value=1, max_value=60)
    verbose_logging_enabled = serializers.BooleanField(required=False)


def email_notifications_admin_payload() -> dict:
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    policy = get_email_notification_policy()
    smtp = get_smtp_status()
    return {
        "settings": {
            "enabled": policy["enabled"],
            "default_user_enabled": policy["default_user_enabled"],
            "allow_immediate_delivery": policy["allow_immediate_delivery"],
            "batch_interval_minutes": policy["batch_interval_minutes"],
            "include_comment_body": policy["include_comment_body"],
            "rate_limit_per_user_per_hour": policy["rate_limit_per_user_per_hour"],
            "verbose_logging_enabled": policy["verbose_logging_enabled"],
        },
        "smtp": smtp,
        "active": policy["active"],
        "stats": {
            "users_total": UserNotificationPreference.objects.filter(
                workspace__isnull=True, project__isnull=True
            ).count(),
            "users_enabled": UserNotificationPreference.objects.filter(
                workspace__isnull=True, project__isnull=True, email_enabled=True
            ).count(),
            "queued_24h": EmailNotificationLog.objects.filter(created_at__gte=day_ago).count(),
            "sent_24h": EmailNotificationLog.objects.filter(sent_at__gte=day_ago).count(),
            "errors_24h": EmailNotificationLog.objects.filter(
                created_at__gte=day_ago, sent_at__isnull=True
            )
            .exclude(error_message="")
            .count(),
        },
    }


def telegram_admin_payload() -> dict:
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    policy = get_telegram_policy()
    return {
        "settings": {
            "enabled": policy["enabled"],
            "has_bot_token": policy["has_bot_token"],
            "bot_token_masked": policy["bot_token_masked"],
            "has_proxy": policy["has_proxy"],
            "proxy_url_masked": policy["proxy_url_masked"],
            "bot_username": policy["bot_username"],
            "bot_display_name": policy["bot_display_name"],
            "delivery_mode": policy["delivery_mode"],
            "worker_url": policy["worker_url"],
            "has_worker_api_key": policy["has_worker_api_key"],
            "worker_api_key_masked": policy["worker_api_key_masked"],
            "has_worker_hmac_secret": policy["has_worker_hmac_secret"],
            "worker_hmac_secret_masked": policy["worker_hmac_secret_masked"],
            "worker_action_url": policy["worker_action_url"],
            "webhook_url": policy["webhook_url"],
            "webhook_registered_at": policy["webhook_registered_at"],
            "has_webhook_secret": policy["has_webhook_secret"],
            "default_user_enabled": policy["default_user_enabled"],
            "allow_user_linking": policy["allow_user_linking"],
            "allow_immediate_delivery": policy["allow_immediate_delivery"],
            "include_comment_body_allowed": policy["include_comment_body_allowed"],
            "rate_limit_per_user_per_minute": policy["rate_limit_per_user_per_minute"],
            "verbose_logging_enabled": policy["verbose_logging_enabled"],
        },
        "active": policy["active"],
        "default_webhook_url": compute_default_webhook_url(),
        "stats": {
            "linked_users": UserTelegramLink.objects.count(),
            "active_links": UserTelegramLink.objects.filter(is_active=True).count(),
            "users_enabled": UserNotificationPreference.objects.filter(
                workspace__isnull=True, project__isnull=True, telegram_enabled=True
            ).count(),
            "sent_24h": TelegramNotificationLog.objects.filter(sent_at__gte=day_ago).count(),
            "errors_24h": TelegramNotificationLog.objects.filter(
                created_at__gte=day_ago, sent_at__isnull=True
            )
            .exclude(error_message="")
            .count(),
            "pending_outbox": TelegramNotificationLog.objects.filter(state="pending", sent_at__isnull=True).count(),
            "dead_outbox": TelegramNotificationLog.objects.filter(state="dead").count(),
        },
    }


def apply_telegram_settings_update(user, data: dict) -> tuple[dict, str | None]:
    """Validate and apply TelegramSettings updates; returns (payload, error_message_or_None)."""
    serializer = TelegramSettingsUpdateSerializer(data=data)
    serializer.is_valid(raise_exception=True)
    validated = serializer.validated_data

    row = TelegramSettings.load()

    clear_proxy = bool(validated.get("clear_proxy_url"))
    raw_proxy = validated["proxy_url"].strip() if "proxy_url" in validated else ""
    if clear_proxy:
        effective_proxy_url = ""
    elif raw_proxy:
        try:
            effective_proxy_url = validate_proxy_url(raw_proxy)
        except ValueError as exc:
            return {}, f"Некорректный URL прокси Telegram: {exc}"
    else:
        effective_proxy_url = get_decrypted_proxy_url(row)

    if validated.get("clear_bot_token"):
        old_client = get_bot_client()
        if old_client is not None:
            try:
                old_client.delete_webhook(drop_pending_updates=False)
            except TelegramAPIError:
                pass
        row.bot_token_encrypted = ""
        row.bot_username = ""
        row.bot_display_name = ""
        row.webhook_url = ""
        row.webhook_registered_at = None
        row.webhook_secret_encrypted = ""
        row.last_polling_offset = 0
        row.enabled = False
    elif "bot_token" in validated and validated["bot_token"].strip():
        raw_token = validated["bot_token"].strip()
        if not is_valid_bot_token_format(raw_token):
            return {}, "Неверный формат токена Telegram-бота. Получите токен у @BotFather."
        # Verify token with Telegram getMe before saving (using new or existing Bot API proxy)
        try:
            me = TelegramBotClient(raw_token, proxy_url=effective_proxy_url or None).get_me()
        except TelegramAPIError as exc:
            return {}, f"Не удалось проверить токен бота в Telegram: {exc.description}"
        # Clean up previous webhook / polling offset when rotating to a new bot token
        old_client = get_bot_client()
        if old_client is not None:
            try:
                old_client.delete_webhook(drop_pending_updates=False)
            except TelegramAPIError:
                pass
        row.bot_token_encrypted = encrypt_data(raw_token)
        row.bot_username = (me.get("username") or "").lstrip("@")[:128]
        row.bot_display_name = (me.get("first_name") or "")[:255]
        row.webhook_url = ""
        row.webhook_registered_at = None
        row.last_polling_offset = 0
        ensure_webhook_secret(row)

    if clear_proxy:
        row.proxy_url_encrypted = ""
    elif raw_proxy:
        row.proxy_url_encrypted = encrypt_data(effective_proxy_url)

    if "worker_url" in validated:
        raw_worker_url = validated["worker_url"].strip()
        if not raw_worker_url:
            row.worker_url = ""
        else:
            try:
                row.worker_url = validate_worker_url(raw_worker_url)
            except ValueError as exc:
                return {}, f"Некорректный URL Cloudflare Worker: {exc}"

    if validated.get("clear_worker_api_key"):
        row.worker_api_key_encrypted = ""
    elif "worker_api_key" in validated and validated["worker_api_key"].strip():
        row.worker_api_key_encrypted = encrypt_data(validated["worker_api_key"].strip())

    if validated.get("clear_worker_hmac_secret"):
        row.worker_hmac_secret_encrypted = ""
    elif "worker_hmac_secret" in validated and validated["worker_hmac_secret"].strip():
        row.worker_hmac_secret_encrypted = encrypt_data(validated["worker_hmac_secret"].strip())

    if "bot_username" in validated:
        cleaned_username = validated["bot_username"].strip().lstrip("@")
        if cleaned_username and not BOT_USERNAME_PATTERN.match(cleaned_username):
            return {}, "Некорректный username бота Telegram (допустимы латиница, цифры и _)."
        row.bot_username = cleaned_username[:128]

    if "bot_display_name" in validated:
        row.bot_display_name = validated["bot_display_name"].strip()[:255]

    for field in (
        "enabled",
        "delivery_mode",
        "default_user_enabled",
        "allow_user_linking",
        "allow_immediate_delivery",
        "include_comment_body_allowed",
        "rate_limit_per_user_per_minute",
        "verbose_logging_enabled",
    ):
        if field in validated:
            setattr(row, field, validated[field])

    if row.enabled:
        if row.delivery_mode == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
            if not (row.worker_url and row.worker_api_key_encrypted and row.worker_hmac_secret_encrypted and row.bot_username):
                return {}, "Для режима Cloudflare Workers укажите Worker URL, username бота, TRACKER_API_KEY и TRACKER_HMAC_SECRET."
        elif not row.bot_token_encrypted:
            return {}, "Сначала укажите и проверьте токен бота Telegram."

    row.updated_by = user
    row.save()
    invalidate_telegram_policy()
    return telegram_admin_payload(), None


class EmailNotificationSettingsEndpoint(BaseAPIView):
    """Manage instance-wide user email notification policy in God Mode."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        response = Response(email_notifications_admin_payload(), status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response

    @invalidate_cache(path="/api/instances/", user=False)
    def patch(self, request):
        serializer = EmailNotificationSettingsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row = EmailNotificationSettings.load()
        for field, value in serializer.validated_data.items():
            setattr(row, field, value)
        row.updated_by = request.user
        row.save()
        invalidate_email_notification_policy()
        response = Response(email_notifications_admin_payload(), status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response


class TelegramSettingsEndpoint(BaseAPIView):
    """Manage instance-wide Telegram bot configuration and policy in God Mode."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        response = Response(telegram_admin_payload(), status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response

    @invalidate_cache(path="/api/instances/", user=False)
    def patch(self, request):
        payload, error = apply_telegram_settings_update(request.user, request.data)
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(payload, status=status.HTTP_200_OK)
        response["Cache-Control"] = "no-store"
        return response


def verify_telegram_bot_connection(data: Any, *, include_can_join_groups: bool = True) -> tuple[dict, str | None]:
    """Verify saved or candidate Telegram bot via direct Bot API or Cloudflare Worker."""
    payload = data if isinstance(data, dict) else {}
    candidate_token = str(payload.get("bot_token") or "").strip()
    candidate_proxy = str(payload.get("proxy_url") or "").strip()
    clear_proxy = bool(payload.get("clear_proxy_url"))
    candidate_worker_url = str(payload.get("worker_url") or "").strip()
    candidate_worker_hmac = str(payload.get("worker_hmac_secret") or "").strip()

    row = TelegramSettings.load()
    if (
        not candidate_token
        and (row.delivery_mode == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER or bool(candidate_worker_url))
    ):
        raw_worker_url = candidate_worker_url or row.worker_url
        if not raw_worker_url:
            return {}, "Сначала укажите URL Cloudflare Worker."
        try:
            effective_worker_url = validate_worker_url(raw_worker_url)
        except ValueError as exc:
            return {}, f"Некорректный URL Cloudflare Worker: {exc}"
        effective_hmac = candidate_worker_hmac or get_decrypted_worker_hmac_secret(row)
        if not effective_hmac:
            return {}, "Секрет TRACKER_HMAC_SECRET не задан."
        try:
            worker_client = CloudflareWorkerClient(effective_worker_url, effective_hmac)
            worker_client.check_health()
            verified = worker_client.verify_bot()
        except TelegramAPIError as exc:
            return {}, exc.description

        bot = verified.get("bot") if isinstance(verified.get("bot"), dict) else {}
        wh = verified.get("webhook") if isinstance(verified.get("webhook"), dict) else {}
        if not candidate_worker_url and not candidate_worker_hmac:
            updated_fields = []
            if bot.get("username"):
                row.bot_username = str(bot["username"]).lstrip("@")[:128]
                updated_fields.append("bot_username")
            if bot.get("first_name"):
                row.bot_display_name = str(bot["first_name"])[:255]
                updated_fields.append("bot_display_name")
            if updated_fields:
                updated_fields.append("updated_at")
                row.save(update_fields=updated_fields)
                invalidate_telegram_policy()

        bot_info = {
            "id": bot.get("id"),
            "username": bot.get("username", ""),
            "first_name": bot.get("first_name", ""),
        }
        if include_can_join_groups:
            bot_info["can_join_groups"] = bool(bot.get("can_join_groups"))

        return {
            "ok": True,
            "via_worker": True,
            "worker_health": True,
            "proxy_used": False,
            "bot": bot_info,
            "webhook": {
                "url": wh.get("url", ""),
                "pending_update_count": wh.get("pending_update_count", 0),
                "last_error_message": wh.get("last_error_message", ""),
            },
        }, None

    if clear_proxy:
        effective_proxy = ""
    elif candidate_proxy:
        try:
            effective_proxy = validate_proxy_url(candidate_proxy)
        except ValueError as exc:
            return {}, f"Некорректный URL прокси Telegram: {exc}"
    else:
        effective_proxy = get_decrypted_proxy_url(row)

    using_saved_token = not bool(candidate_token)
    if candidate_token:
        if not is_valid_bot_token_format(candidate_token):
            return {}, "Неверный формат токена Telegram-бота."
        effective_token = candidate_token
    else:
        effective_token = get_decrypted_bot_token(row)
        if not effective_token:
            return {}, "Токен бота Telegram не задан."

    try:
        client = TelegramBotClient(effective_token, proxy_url=effective_proxy or None)
        me = client.get_me()
        wh = client.get_webhook_info()
    except TelegramAPIError as exc:
        return {}, exc.description

    if using_saved_token:
        row.bot_username = (me.get("username") or "").lstrip("@")[:128]
        row.bot_display_name = (me.get("first_name") or "")[:255]
        row.save(update_fields=["bot_username", "bot_display_name", "updated_at"])
        invalidate_telegram_policy()

    bot_info: dict = {
        "id": me.get("id"),
        "username": me.get("username", ""),
        "first_name": me.get("first_name", ""),
    }
    if include_can_join_groups:
        bot_info["can_join_groups"] = bool(me.get("can_join_groups"))

    return {
        "ok": True,
        "proxy_used": bool(effective_proxy),
        "bot": bot_info,
        "webhook": {
            "url": wh.get("url", ""),
            "pending_update_count": wh.get("pending_update_count", 0),
            "last_error_message": wh.get("last_error_message", ""),
        },
    }, None


class TelegramVerifyEndpoint(BaseAPIView):
    """Verify saved (or candidate) Telegram bot token and optional proxy via getMe + getWebhookInfo."""

    permission_classes = [InstanceSuperAdminPermission]

    @invalidate_cache(path="/api/instances/", user=False)
    def post(self, request):
        result, error = verify_telegram_bot_connection(request.data, include_can_join_groups=True)
        if error:
            return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


def register_telegram_webhook_via_worker(row: TelegramSettings, user) -> tuple[dict, str | None]:
    """Register Telegram webhook and bot commands through the configured Cloudflare Worker."""
    worker_client = get_worker_client(row)
    if worker_client is None:
        return {}, "Сначала укажите Worker URL и TRACKER_HMAC_SECRET."
    try:
        res = worker_client.register_webhook()
    except TelegramAPIError as exc:
        return {}, exc.description

    bot = res.get("bot") if isinstance(res.get("bot"), dict) else {}
    wh = res.get("webhook") if isinstance(res.get("webhook"), dict) else {}
    if bot.get("username"):
        row.bot_username = str(bot["username"]).lstrip("@")[:128]
    if bot.get("first_name"):
        row.bot_display_name = str(bot["first_name"])[:255]
    row.webhook_url = str(wh.get("url") or f"{row.worker_url.rstrip('/')}/webhooks/telegram")[:500]
    row.webhook_registered_at = timezone.now()
    row.updated_by = user
    row.save(
        update_fields=[
            "bot_username",
            "bot_display_name",
            "webhook_url",
            "webhook_registered_at",
            "updated_by",
            "updated_at",
        ]
    )
    invalidate_telegram_policy()
    return telegram_admin_payload(), None


class TelegramWebhookManageEndpoint(BaseAPIView):
    """Register or remove the Telegram webhook using an auto-generated encrypted secret token."""

    permission_classes = [InstanceSuperAdminPermission]

    @invalidate_cache(path="/api/instances/", user=False)
    def post(self, request):
        row = TelegramSettings.load()
        if row.delivery_mode == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
            payload, error = register_telegram_webhook_via_worker(row, request.user)
            if error:
                return Response({"error": error}, status=status.HTTP_400_BAD_REQUEST)
            return Response(payload, status=status.HTTP_200_OK)

        client = get_bot_client()
        if client is None:
            return Response({"error": "Сначала сохраните токен бота Telegram."}, status=status.HTTP_400_BAD_REQUEST)

        requested_url = (request.data.get("webhook_url") or "").strip() if isinstance(request.data, dict) else ""
        target_url = requested_url or compute_default_webhook_url()
        try:
            validated_url = validate_webhook_url(target_url)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        secret = ensure_webhook_secret(row)
        try:
            client.set_webhook(url=validated_url, secret_token=secret, allowed_updates=["message"])
        except TelegramAPIError as exc:
            return Response({"error": exc.description}, status=status.HTTP_400_BAD_REQUEST)

        row.delivery_mode = TELEGRAM_DELIVERY_MODE_WEBHOOK
        row.webhook_url = validated_url
        row.webhook_registered_at = timezone.now()
        row.updated_by = request.user
        row.save(update_fields=["delivery_mode", "webhook_url", "webhook_registered_at", "updated_by", "updated_at"])
        invalidate_telegram_policy()
        return Response(telegram_admin_payload(), status=status.HTTP_200_OK)

    @invalidate_cache(path="/api/instances/", user=False)
    def delete(self, request):
        row = TelegramSettings.load()
        client = get_bot_client()
        if client is not None:
            try:
                client.delete_webhook(drop_pending_updates=False)
            except TelegramAPIError as exc:
                return Response({"error": exc.description}, status=status.HTTP_400_BAD_REQUEST)
        row.webhook_registered_at = None
        row.webhook_url = ""
        row.updated_by = request.user
        row.save(update_fields=["webhook_registered_at", "webhook_url", "updated_by", "updated_at"])
        invalidate_telegram_policy()
        return Response(telegram_admin_payload(), status=status.HTTP_200_OK)


class TelegramLinksEndpoint(BaseAPIView):
    """List or unlink users connected to the Telegram bot from God Mode."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        links = UserTelegramLink.objects.select_related("user").order_by("-linked_at")[:500]
        rows = [
            {
                "id": str(link.id),
                "user": {
                    "id": str(link.user_id),
                    "display_name": link.user.display_name,
                    "email": link.user.email,
                },
                "telegram_user_id": link.telegram_user_id,
                "telegram_username": link.telegram_username,
                "first_name": link.first_name,
                "last_name": link.last_name,
                "is_active": link.is_active,
                "linked_at": link.linked_at,
                "last_notified_at": link.last_notified_at,
                "last_error": link.last_error,
            }
            for link in links
        ]
        return Response(rows, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        link = get_object_or_404(UserTelegramLink.objects.select_related("user"), pk=pk)
        unlink_user_telegram(link.user, notify_chat=True)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TelegramWorkerSecretsEndpoint(BaseAPIView):
    """Generate and store fresh TRACKER_API_KEY and TRACKER_HMAC_SECRET for Cloudflare Worker."""

    permission_classes = [InstanceSuperAdminPermission]

    @invalidate_cache(path="/api/instances/", user=False)
    def post(self, request):
        api_key = generate_worker_secret_hex()
        hmac_secret = generate_worker_secret_hex()
        row = TelegramSettings.load()
        row.worker_api_key_encrypted = encrypt_data(api_key)
        row.worker_hmac_secret_encrypted = encrypt_data(hmac_secret)
        row.updated_by = request.user
        row.save(update_fields=["worker_api_key_encrypted", "worker_hmac_secret_encrypted", "updated_by", "updated_at"])
        invalidate_telegram_policy()
        response = Response(
            {
                "tracker_api_key": api_key,
                "tracker_hmac_secret": hmac_secret,
                "overview": telegram_admin_payload(),
            },
            status=status.HTTP_200_OK,
        )
        response["Cache-Control"] = "no-store"
        return response


def _no_store_response(payload: dict, http_status: int = status.HTTP_200_OK) -> Response:
    response = Response(payload, status=http_status)
    response["Cache-Control"] = "no-store"
    return response


def _parse_int_param(raw: Any, default: int, *, min_value: int, max_value: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(min_value, min(max_value, value))


def _serialize_smtp_delivery_log(log: SmtpDeliveryLog, *, include_detail: bool = False) -> dict[str, Any]:
    preview = (log.body_text or "").strip()
    if not preview and log.body_html:
        preview = log.body_html.strip()
    data: dict[str, Any] = {
        "id": str(log.id),
        "status": log.status,
        "from_email": log.from_email,
        "to_emails": list(log.to_emails or []),
        "cc_emails": list(log.cc_emails or []),
        "bcc_emails": list(log.bcc_emails or []),
        "subject": log.subject,
        "body_preview": preview[:240],
        "has_html": bool(log.body_html),
        "attachments_count": len(log.attachments or []),
        "smtp_host": log.smtp_host,
        "smtp_port": log.smtp_port,
        "source": log.source,
        "error_message": log.error_message,
        "duration_ms": log.duration_ms,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }
    if include_detail:
        data.update(
            {
                "reply_to": list(log.reply_to or []),
                "body_text": log.body_text,
                "body_html": log.body_html,
                "body_truncated": bool(log.body_truncated),
                "attachments": list(log.attachments or []),
                "use_tls": bool(log.use_tls),
                "use_ssl": bool(log.use_ssl),
            }
        )
    return data


def _serialize_telegram_delivery_log(log: TelegramDeliveryLog, *, include_detail: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": str(log.id),
        "status": log.status,
        "delivery_mode": log.delivery_mode,
        "bot_username": log.bot_username,
        "chat_id": log.chat_id,
        "recipient_user_id": str(log.recipient_user_id) if log.recipient_user_id else None,
        "recipient_email": log.recipient_email,
        "recipient_username": log.recipient_username,
        "recipient_display": log.recipient_display,
        "event_type": log.event_type,
        "message_preview": (log.message_text or "").strip()[:240],
        "http_status": log.http_status,
        "error_code": log.error_code,
        "error_message": log.error_message,
        "proxy_used": bool(log.proxy_used),
        "duration_ms": log.duration_ms,
        "created_at": log.created_at.isoformat() if log.created_at else None,
    }
    if include_detail:
        data.update(
            {
                "delivery_id": log.delivery_id,
                "parse_mode": log.parse_mode,
                "message_text": log.message_text,
                "payload": log.payload if isinstance(log.payload, dict) else {},
                "telegram_message_id": log.telegram_message_id,
            }
        )
    return data


class SmtpDeliveryLogsEndpoint(BaseAPIView):
    """Inspect and clear verbose outbound SMTP delivery logs in God Mode."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        if pk is not None:
            log = get_object_or_404(SmtpDeliveryLog, pk=pk)
            return _no_store_response(_serialize_smtp_delivery_log(log, include_detail=True))

        days = _parse_int_param(request.query_params.get("days"), 30, min_value=1, max_value=365)
        limit = _parse_int_param(request.query_params.get("limit"), 50, min_value=1, max_value=200)
        offset = _parse_int_param(request.query_params.get("offset"), 0, min_value=0, max_value=1_000_000)
        status_filter = (request.query_params.get("status") or "").strip().lower()
        source_filter = (request.query_params.get("source") or "").strip().lower()
        q = (request.query_params.get("q") or "").strip()

        since = timezone.now() - timedelta(days=days)
        base_qs = SmtpDeliveryLog.objects.filter(created_at__gte=since)
        counts = base_qs.aggregate(
            total=Count("id"),
            sent=Count("id", filter=Q(status=SMTP_LOG_STATUS_SENT)),
            failed=Count("id", filter=Q(status=SMTP_LOG_STATUS_FAILED)),
        )

        qs = base_qs
        if status_filter in (SMTP_LOG_STATUS_SENT, SMTP_LOG_STATUS_FAILED):
            qs = qs.filter(status=status_filter)
        elif status_filter:
            return _no_store_response(
                {"error": "Invalid status filter."},
                http_status=status.HTTP_400_BAD_REQUEST,
            )

        if source_filter:
            qs = qs.filter(source=source_filter)
        if q:
            qs = qs.filter(
                Q(subject__icontains=q)
                | Q(from_email__icontains=q)
                | Q(recipients_text__icontains=q)
                | Q(body_text__icontains=q)
                | Q(error_message__icontains=q)
            )

        total = qs.count()
        rows = list(qs.order_by("-created_at")[offset : offset + limit])
        policy = get_email_notification_policy()
        return _no_store_response(
            {
                "verbose_logging_enabled": bool(policy.get("verbose_logging_enabled", False)),
                "total": total,
                "counts": {
                    "total": counts["total"] or 0,
                    "sent": counts["sent"] or 0,
                    "failed": counts["failed"] or 0,
                },
                "results": [_serialize_smtp_delivery_log(row) for row in rows],
            }
        )

    def delete(self, request):
        raw_days = request.query_params.get("older_than_days")
        if raw_days is not None and str(raw_days).strip() != "":
            try:
                days = int(raw_days)
            except (TypeError, ValueError):
                return _no_store_response(
                    {"error": "older_than_days must be a positive integer."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            if days < 1:
                return _no_store_response(
                    {"error": "older_than_days must be a positive integer."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            cutoff = timezone.now() - timedelta(days=days)
            deleted, _ = SmtpDeliveryLog.objects.filter(created_at__lte=cutoff).delete()
        else:
            deleted, _ = SmtpDeliveryLog.objects.all().delete()
        return _no_store_response({"deleted": deleted})


class TelegramDeliveryLogsEndpoint(BaseAPIView):
    """Inspect and clear verbose outbound Telegram bot delivery logs in God Mode."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        if pk is not None:
            log = get_object_or_404(TelegramDeliveryLog, pk=pk)
            return _no_store_response(_serialize_telegram_delivery_log(log, include_detail=True))

        days = _parse_int_param(request.query_params.get("days"), 30, min_value=1, max_value=365)
        limit = _parse_int_param(request.query_params.get("limit"), 50, min_value=1, max_value=200)
        offset = _parse_int_param(request.query_params.get("offset"), 0, min_value=0, max_value=1_000_000)
        status_filter = (request.query_params.get("status") or "").strip().lower()
        mode_filter = (request.query_params.get("delivery_mode") or "").strip().lower()
        event_filter = (request.query_params.get("event_type") or "").strip()
        q = (request.query_params.get("q") or "").strip()

        since = timezone.now() - timedelta(days=days)
        base_qs = TelegramDeliveryLog.objects.filter(created_at__gte=since)
        counts = base_qs.aggregate(
            total=Count("id"),
            sent=Count("id", filter=Q(status=TELEGRAM_LOG_STATUS_SENT)),
            failed=Count("id", filter=Q(status=TELEGRAM_LOG_STATUS_FAILED)),
            retry=Count("id", filter=Q(status=TELEGRAM_LOG_STATUS_RETRY)),
            dead=Count("id", filter=Q(status=TELEGRAM_LOG_STATUS_DEAD)),
            auth_error=Count("id", filter=Q(status=TELEGRAM_LOG_STATUS_AUTH_ERROR)),
        )

        valid_statuses = {
            TELEGRAM_LOG_STATUS_SENT,
            TELEGRAM_LOG_STATUS_FAILED,
            TELEGRAM_LOG_STATUS_RETRY,
            TELEGRAM_LOG_STATUS_DEAD,
            TELEGRAM_LOG_STATUS_AUTH_ERROR,
        }
        qs = base_qs
        if status_filter:
            if status_filter not in valid_statuses:
                return _no_store_response(
                    {"error": "Invalid status filter."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            qs = qs.filter(status=status_filter)

        valid_modes = {
            TELEGRAM_DELIVERY_MODE_WEBHOOK,
            TELEGRAM_DELIVERY_MODE_POLLING,
            TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER,
        }
        if mode_filter:
            if mode_filter not in valid_modes:
                return _no_store_response(
                    {"error": "Invalid delivery_mode filter."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            qs = qs.filter(delivery_mode=mode_filter)

        if event_filter:
            qs = qs.filter(event_type=event_filter)
        if q:
            search_q = (
                Q(message_text__icontains=q)
                | Q(recipient_email__icontains=q)
                | Q(recipient_username__icontains=q)
                | Q(recipient_display__icontains=q)
                | Q(bot_username__icontains=q)
                | Q(event_type__icontains=q)
                | Q(error_message__icontains=q)
            )
            try:
                search_q |= Q(chat_id=int(q))
            except (TypeError, ValueError):
                pass
            qs = qs.filter(search_q)

        total = qs.count()
        rows = list(qs.order_by("-created_at")[offset : offset + limit])
        policy = get_telegram_policy()
        return _no_store_response(
            {
                "verbose_logging_enabled": bool(policy.get("verbose_logging_enabled", False)),
                "total": total,
                "counts": {
                    "total": counts["total"] or 0,
                    "sent": counts["sent"] or 0,
                    "failed": counts["failed"] or 0,
                    "retry": counts["retry"] or 0,
                    "dead": counts["dead"] or 0,
                    "auth_error": counts["auth_error"] or 0,
                },
                "results": [_serialize_telegram_delivery_log(row) for row in rows],
            }
        )

    def delete(self, request):
        raw_days = request.query_params.get("older_than_days")
        if raw_days is not None and str(raw_days).strip() != "":
            try:
                days = int(raw_days)
            except (TypeError, ValueError):
                return _no_store_response(
                    {"error": "older_than_days must be a positive integer."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            if days < 1:
                return _no_store_response(
                    {"error": "older_than_days must be a positive integer."},
                    http_status=status.HTTP_400_BAD_REQUEST,
                )
            cutoff = timezone.now() - timedelta(days=days)
            deleted, _ = TelegramDeliveryLog.objects.filter(created_at__lte=cutoff).delete()
        else:
            deleted, _ = TelegramDeliveryLog.objects.all().delete()
        return _no_store_response({"deleted": deleted})
