# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Telegram bot settings management, account linking, command handling, and message formatting."""

# Python imports
import hashlib
import hmac
import html
import ipaddress
import logging
import os
import re
import secrets
import socket
import uuid
from datetime import timedelta
from urllib.parse import urlparse

# Third party imports
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

# Module imports
from plane.db.models import TelegramLinkToken, TelegramNotificationLog, User, UserTelegramLink
from plane.license.models import (
    TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER,
    TELEGRAM_DELIVERY_MODE_WEBHOOK,
    TelegramSettings,
)
from plane.license.utils.encryption import decrypt_data, encrypt_data
from plane.notifications.cloudflare_worker_client import (
    CloudflareWorkerClient,
    mask_secret_hint,
)
from plane.notifications.email_service import resolve_base_url
from plane.notifications.preferences import (
    get_or_create_preference,
    normalize_channel_preferences,
)
from plane.notifications.telegram_client import (
    TelegramAPIError,
    TelegramBotClient,
    is_valid_bot_token_format,
    mask_bot_token,
    mask_proxy_url,
    redact_telegram_secrets,
)
from plane.settings.redis import redis_instance

logger = logging.getLogger("plane.worker")

TELEGRAM_POLICY_CACHE_KEY = "notifications:telegram:policy:v1"
TELEGRAM_POLICY_CACHE_SECONDS = 10
TELEGRAM_WEBHOOK_PATH = "/api/integrations/telegram/webhook/"
TELEGRAM_WORKER_ACTION_PATH = "/api/integrations/telegram/worker/action/"
LINK_TOKEN_TTL_MINUTES = 10
WEBHOOK_SECRET_PATTERN = re.compile(r"^[A-Za-z0-9_-]{16,256}$")
BOT_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,64}$")
MAX_TELEGRAM_HTML_BUDGET = 3800

FIELD_LABELS_RU = {
    "state": "Статус",
    "priority": "Приоритет",
    "assignees": "Исполнители",
    "labels": "Метки",
    "name": "Название",
    "target_date": "Срок выполнения",
    "start_date": "Дата начала",
    "deadline_at": "Дедлайн",
    "parent": "Родительская задача",
    "cycle": "Цикл",
    "module": "Модуль",
    "estimate_point": "Оценка",
    "comment": "Комментарий",
    "mention": "Упоминание",
}


def hash_link_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_webhook_secret() -> str:
    # Telegram allows 1..256 chars of [A-Za-z0-9_-]
    return secrets.token_urlsafe(32)


def generate_worker_secret_hex() -> str:
    """Generate a 256-bit (64 lowercase hex chars) shared secret for Worker auth/HMAC."""
    return secrets.token_hex(32)


def compute_worker_action_url() -> str:
    base = resolve_base_url()
    if not base:
        return ""
    return f"{base}{TELEGRAM_WORKER_ACTION_PATH}"


def get_telegram_policy() -> dict:
    """Cached non-secret summary of instance-wide Telegram configuration."""
    try:
        cached = cache.get(TELEGRAM_POLICY_CACHE_KEY)
    except Exception:
        cached = None
    if cached is not None:
        return cached

    row = TelegramSettings.load()
    token = decrypt_data(row.bot_token_encrypted) if row.bot_token_encrypted else ""
    proxy_url = decrypt_data(row.proxy_url_encrypted) if row.proxy_url_encrypted else ""
    worker_api_key = decrypt_data(row.worker_api_key_encrypted) if row.worker_api_key_encrypted else ""
    worker_hmac_secret = decrypt_data(row.worker_hmac_secret_encrypted) if row.worker_hmac_secret_encrypted else ""
    has_token = bool(token)
    has_proxy = bool(proxy_url)
    has_worker_api_key = bool(worker_api_key)
    has_worker_hmac_secret = bool(worker_hmac_secret)
    if row.delivery_mode == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
        is_active = bool(row.enabled and row.worker_url and has_worker_api_key and has_worker_hmac_secret)
    else:
        is_active = bool(row.enabled and has_token)

    policy = {
        "enabled": bool(row.enabled),
        "has_bot_token": has_token,
        "bot_token_masked": mask_bot_token(token) if has_token else "",
        "has_proxy": has_proxy,
        "proxy_url_masked": mask_proxy_url(proxy_url) if has_proxy else "",
        "bot_username": row.bot_username or "",
        "bot_display_name": row.bot_display_name or "",
        "delivery_mode": row.delivery_mode,
        "worker_url": row.worker_url or "",
        "has_worker_api_key": has_worker_api_key,
        "worker_api_key_masked": mask_secret_hint(worker_api_key) if has_worker_api_key else "",
        "has_worker_hmac_secret": has_worker_hmac_secret,
        "worker_hmac_secret_masked": mask_secret_hint(worker_hmac_secret) if has_worker_hmac_secret else "",
        "worker_action_url": compute_worker_action_url(),
        "webhook_url": row.webhook_url or "",
        "webhook_registered_at": row.webhook_registered_at.isoformat() if row.webhook_registered_at else None,
        "has_webhook_secret": bool(row.webhook_secret_encrypted),
        "default_user_enabled": bool(row.default_user_enabled),
        "allow_user_linking": bool(row.allow_user_linking),
        "allow_immediate_delivery": bool(row.allow_immediate_delivery),
        "include_comment_body_allowed": bool(row.include_comment_body_allowed),
        "rate_limit_per_user_per_minute": int(row.rate_limit_per_user_per_minute),
        "verbose_logging_enabled": bool(row.verbose_logging_enabled),
        "active": is_active,
    }
    try:
        cache.set(TELEGRAM_POLICY_CACHE_KEY, policy, TELEGRAM_POLICY_CACHE_SECONDS)
    except Exception:
        pass
    return policy


def invalidate_telegram_policy():
    try:
        cache.delete(TELEGRAM_POLICY_CACHE_KEY)
    except Exception:
        pass


def get_decrypted_bot_token(row: TelegramSettings | None = None) -> str:
    """Read and decrypt bot token directly from DB (never stored in Redis cache)."""
    target = row or TelegramSettings.load()
    if not target.bot_token_encrypted:
        return ""
    return decrypt_data(target.bot_token_encrypted) or ""


def get_decrypted_proxy_url(row: TelegramSettings | None = None) -> str:
    """Read and decrypt Telegram Bot API proxy URL directly from DB (never stored in Redis cache)."""
    target = row or TelegramSettings.load()
    if not target.proxy_url_encrypted:
        return ""
    return decrypt_data(target.proxy_url_encrypted) or ""


def get_decrypted_worker_api_key(row: TelegramSettings | None = None) -> str:
    """Read and decrypt Worker Bearer API key directly from DB (never stored in Redis cache)."""
    target = row or TelegramSettings.load()
    if not target.worker_api_key_encrypted:
        return ""
    return decrypt_data(target.worker_api_key_encrypted) or ""


def get_decrypted_worker_hmac_secret(row: TelegramSettings | None = None) -> str:
    """Read and decrypt Worker HMAC secret directly from DB (never stored in Redis cache)."""
    target = row or TelegramSettings.load()
    if not target.worker_hmac_secret_encrypted:
        return ""
    return decrypt_data(target.worker_hmac_secret_encrypted) or ""


def get_worker_client(row: TelegramSettings | None = None) -> CloudflareWorkerClient | None:
    target = row or TelegramSettings.load()
    if not target.worker_url:
        return None
    hmac_secret = get_decrypted_worker_hmac_secret(target)
    if not hmac_secret:
        return None
    try:
        return CloudflareWorkerClient(target.worker_url, hmac_secret)
    except ValueError as exc:
        logger.warning("Failed to initialize CloudflareWorkerClient: %s", exc)
        return None


def get_bot_client() -> TelegramBotClient | None:
    row = TelegramSettings.load()
    token = get_decrypted_bot_token(row)
    if not token or not is_valid_bot_token_format(token):
        return None
    proxy_url = get_decrypted_proxy_url(row)
    try:
        return TelegramBotClient(token, proxy_url=proxy_url or None)
    except TelegramAPIError as exc:
        logger.warning("Failed to initialize TelegramBotClient: %s", redact_telegram_secrets(exc))
        return None


def ensure_webhook_secret(row: TelegramSettings) -> str:
    """Ensure a valid encrypted webhook secret exists on `row`, returning the plaintext secret."""
    if row.webhook_secret_encrypted:
        existing = decrypt_data(row.webhook_secret_encrypted)
        if existing and WEBHOOK_SECRET_PATTERN.match(existing):
            return existing
    secret = generate_webhook_secret()
    row.webhook_secret_encrypted = encrypt_data(secret)
    row.save(update_fields=["webhook_secret_encrypted", "updated_at"])
    invalidate_telegram_policy()
    return secret


def verify_webhook_secret(provided_secret: str | None) -> bool:
    """Constant-time validation of X-Telegram-Bot-Api-Secret-Token."""
    if not provided_secret or not isinstance(provided_secret, str):
        return False
    row = TelegramSettings.load()
    if not row.enabled or row.delivery_mode != TELEGRAM_DELIVERY_MODE_WEBHOOK:
        return False
    if not row.webhook_secret_encrypted:
        return False
    expected = decrypt_data(row.webhook_secret_encrypted)
    if not expected:
        return False
    return hmac.compare_digest(provided_secret.encode("utf-8"), expected.encode("utf-8"))


def compute_default_webhook_url() -> str:
    base = resolve_base_url()
    if not base:
        return ""
    return f"{base}{TELEGRAM_WEBHOOK_PATH}"


def validate_webhook_url(url: str) -> str:
    """Validate that webhook URL is HTTPS, public, and targets Gizmo's webhook path."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Webhook URL is required.")
    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        raise ValueError("Telegram requires an HTTPS webhook URL.")
    if not parsed.hostname:
        raise ValueError("Webhook URL must include a valid hostname.")
    if not parsed.path.endswith(TELEGRAM_WEBHOOK_PATH):
        raise ValueError(f"Webhook URL path must end with {TELEGRAM_WEBHOOK_PATH}.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Webhook URL must not include credentials, query params, or fragments.")

    hostname = parsed.hostname.lower()
    if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise ValueError("Webhook URL cannot point to localhost.")

    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve webhook host '{hostname}'.") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_unspecified:
            raise ValueError("Webhook URL must resolve to a public IP address.")

    return cleaned


def serialize_user_telegram_link(user_id) -> dict | None:
    link = UserTelegramLink.objects.filter(user_id=user_id).first()
    if link is None:
        return None
    return {
        "id": str(link.id),
        "telegram_user_id": link.telegram_user_id,
        "telegram_username": link.telegram_username,
        "first_name": link.first_name,
        "last_name": link.last_name,
        "is_active": bool(link.is_active),
        "linked_at": link.linked_at.isoformat() if link.linked_at else None,
        "last_notified_at": link.last_notified_at.isoformat() if link.last_notified_at else None,
        "last_error": link.last_error or "",
    }


def _check_redis_rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    if limit <= 0:
        return True
    try:
        ri = redis_instance()
        count = ri.incr(key)
        if count == 1:
            ri.expire(key, window_seconds)
        return count <= limit
    except Exception:
        return True


def check_telegram_rate_limit(user_id, limit_per_minute: int) -> bool:
    return _check_redis_rate_limit(f"notif:tg:rl:{user_id}", limit_per_minute, 60)


def check_webhook_ip_rate_limit(ip_address: str, limit_per_minute: int = 300) -> bool:
    return _check_redis_rate_limit(f"notif:tg:wh:{ip_address}", limit_per_minute, 60)


def create_link_token(user: User) -> dict:
    """Create a 192-bit one-time Telegram account linking token (only SHA-256 hash is stored)."""
    policy = get_telegram_policy()
    if not policy["active"]:
        raise ValueError("Интеграция Telegram отключена администратором экземпляра.")
    if not policy["allow_user_linking"]:
        raise ValueError("Самостоятельная привязка Telegram отключена администратором.")
    if not policy["bot_username"]:
        raise ValueError("Имя бота Telegram не настроено. Обратитесь к администратору.")

    if not _check_redis_rate_limit(f"notif:tg:linkgen:{user.id}", limit=10, window_seconds=600):
        raise PermissionError("Слишком много попыток привязки. Подождите несколько минут.")

    now = timezone.now()
    expires_at = now + timedelta(minutes=LINK_TOKEN_TTL_MINUTES)
    raw_token = secrets.token_urlsafe(32)
    token_digest = hash_link_token(raw_token)

    with transaction.atomic():
        # Invalidate previous unused link tokens for this user
        TelegramLinkToken.objects.filter(user=user, used_at__isnull=True).delete()
        # Opportunistically prune expired tokens
        TelegramLinkToken.objects.filter(expires_at__lt=now - timedelta(hours=1)).delete()
        TelegramLinkToken.objects.create(
            user=user,
            token_hash=token_digest,
            expires_at=expires_at,
        )

    bot_username = policy["bot_username"].lstrip("@")
    if not BOT_USERNAME_PATTERN.match(bot_username):
        raise ValueError("Имя бота Telegram имеет неверный формат. Проверьте настройки бота в админке.")
    return {
        "token": raw_token,
        "command": f"/start {raw_token}",
        "deep_link": f"https://t.me/{bot_username}?start={raw_token}",
        "bot_username": bot_username,
        "expires_at": expires_at.isoformat(),
    }


def complete_link_by_token(raw_token: str, tg_user: dict, chat_id: int) -> tuple[bool, str]:
    """Consume a one-time link token and bind the Telegram private chat to the Gizmo user.

    Returns (success, russian_reply_html).
    """
    policy = get_telegram_policy()
    if not policy["active"] or not policy["allow_user_linking"]:
        return False, "Привязка Telegram-аккаунтов сейчас отключена администратором экземпляра."

    cleaned = (raw_token or "").strip()
    if not cleaned or len(cleaned) > 128:
        return False, "Неверная ссылка привязки. Запросите новую в настройках профиля Gizmo."

    tg_user_id = tg_user.get("id")
    if not isinstance(tg_user_id, int):
        return False, "Не удалось определить ваш Telegram ID."

    token_digest = hash_link_token(cleaned)
    now = timezone.now()

    with transaction.atomic():
        link_token = (
            TelegramLinkToken.objects.select_for_update()
            .select_related("user")
            .filter(token_hash=token_digest, used_at__isnull=True, expires_at__gt=now)
            .first()
        )
        if link_token is None:
            return False, (
                "Ссылка привязки недействительна или истекла. "
                "Создайте новую в Gizmo: Настройки профиля → Уведомления → Telegram."
            )

        target_user = link_token.user
        if not target_user.is_active or target_user.is_bot:
            return False, "Аккаунт Gizmo неактивен и не может быть привязан."

        # Prevent binding one Telegram account to two different Gizmo users
        existing_tg = (
            UserTelegramLink.objects.select_for_update()
            .filter(telegram_user_id=tg_user_id)
            .exclude(user_id=target_user.id)
            .first()
        )
        if existing_tg is not None:
            return False, (
                "Этот Telegram-аккаунт уже привязан к другому пользователю Gizmo. "
                "Сначала выполните /unlink, чтобы отвязать текущий аккаунт."
            )

        link_token.used_at = now
        link_token.save(update_fields=["used_at"])

        UserTelegramLink.objects.update_or_create(
            user=target_user,
            defaults={
                "telegram_user_id": tg_user_id,
                "telegram_chat_id": int(chat_id),
                "telegram_username": (tg_user.get("username") or "")[:255],
                "first_name": (tg_user.get("first_name") or "")[:255],
                "last_name": (tg_user.get("last_name") or "")[:255],
                "language_code": (tg_user.get("language_code") or "")[:16],
                "is_active": True,
                "linked_at": now,
                "last_error": "",
                "consecutive_failures": 0,
            },
        )
        # Ensure preference row exists without auto-enabling Telegram notifications (OFF by default)
        pref = get_or_create_preference(target_user)

    base_url = resolve_base_url()
    settings_link = f"\n\n<a href=\"{html.escape(base_url + '/settings/profile/notifications')}\">Открыть настройки уведомлений</a>" if base_url else ""
    display = html.escape(target_user.display_name or target_user.email)
    status_hint = (
        "Рассылка уведомлений в Telegram сейчас <b>включена</b>."
        if pref.telegram_enabled
        else "По умолчанию рассылка уведомлений в Telegram <b>выключена</b>. "
        "Включите и настройте нужные события в интерфейсе Gizmo или командой /resume."
    )
    return True, (
        f"✅ Аккаунт Gizmo (<b>{display}</b>) успешно привязан!\n\n"
        f"{status_hint}{settings_link}\n\n"
        "Доступные команды: /status, /resume, /pause, /unlink, /help"
    )


def unlink_user_telegram(user: User, *, notify_chat: bool = True) -> bool:
    """Remove Telegram link for `user`, cancel pending outbox entries, and turn off `telegram_enabled`."""
    link = UserTelegramLink.objects.filter(user=user).first()
    if link is None:
        return False

    chat_id = link.telegram_chat_id
    recipient_hint = {
        "user_id": user.id,
        "email": user.email,
        "username": link.telegram_username,
        "display": user.display_name or " ".join(filter(None, [link.first_name, link.last_name])).strip(),
    }
    now = timezone.now()
    with transaction.atomic():
        link.delete()
        pref = get_or_create_preference(user)
        if pref.telegram_enabled:
            pref.telegram_enabled = False
            pref.save(update_fields=["telegram_enabled", "updated_at"])
        TelegramNotificationLog.objects.filter(
            receiver=user,
            state="pending",
            sent_at__isnull=True,
        ).update(state="cancelled", processed_at=now, lease_until=None)

    if notify_chat:
        row = TelegramSettings.load()
        if row.delivery_mode == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
            worker_client = get_worker_client(row)
            if worker_client is not None:
                worker_client.send_event(
                    delivery_id=str(uuid.uuid4()),
                    event_type="system.unlinked",
                    chat_id=chat_id,
                    details="Уведомления больше не будут приходить.",
                    recipient_hint=recipient_hint,
                )
        else:
            client = get_bot_client()
            if client is not None:
                try:
                    client.send_message(
                        chat_id=chat_id,
                        text="🔌 Ваш аккаунт Gizmo отвязан от Telegram. Уведомления больше не будут приходить.",
                        event_type="system.unlinked",
                        recipient_hint=recipient_hint,
                    )
                except TelegramAPIError:
                    pass
    return True


def send_test_telegram_message(user: User) -> dict:
    """Send a test message to the user's linked Telegram chat."""
    policy = get_telegram_policy()
    if not policy["active"]:
        raise ValueError("Интеграция Telegram отключена администратором экземпляра.")

    link = UserTelegramLink.objects.filter(user=user).first()
    if link is None:
        raise ValueError("Telegram-аккаунт не привязан.")

    if not _check_redis_rate_limit(f"notif:tg:test:{user.id}", limit=3, window_seconds=300):
        raise PermissionError("Слишком много тестовых сообщений. Подождите несколько минут.")

    if policy["delivery_mode"] == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
        worker_client = get_worker_client()
        if worker_client is None:
            raise ValueError("Cloudflare Worker не настроен.")
        res = worker_client.send_event(
            delivery_id=str(uuid.uuid4()),
            event_type="system.test",
            chat_id=link.telegram_chat_id,
            title=(user.display_name or user.email)[:160],
            details="Связь с Cloudflare Worker и ботом работает корректно.",
        )
        if res.outcome != "sent":
            if res.outcome == "dead":
                link.is_active = False
                link.last_error = res.error[:500]
                link.save(update_fields=["is_active", "last_error", "updated_at"])
            raise ValueError(f"Не удалось отправить сообщение через Worker: {res.error}")
    else:
        client = get_bot_client()
        if client is None:
            raise ValueError("Бот Telegram не настроен.")

        base_url = resolve_base_url()
        footer = f"\n<a href=\"{html.escape(base_url + '/settings/profile/notifications')}\">Настройки уведомлений</a>" if base_url else ""
        text = (
            "🔔 <b>Тестовое уведомление Gizmo</b>\n\n"
            f"Аккаунт: <b>{html.escape(user.display_name or user.email)}</b>\n"
            "Связь с ботом работает корректно."
            f"{footer}"
        )
        try:
            client.send_message(chat_id=link.telegram_chat_id, text=text, event_type="system.test")
        except TelegramAPIError as exc:
            if exc.is_blocked_or_unreachable_chat:
                link.is_active = False
                link.last_error = exc.description[:500]
                link.save(update_fields=["is_active", "last_error", "updated_at"])
            raise ValueError(f"Не удалось отправить сообщение в Telegram: {exc.description}") from exc

    link.is_active = True
    link.last_error = ""
    link.consecutive_failures = 0
    link.last_notified_at = timezone.now()
    link.save(update_fields=["is_active", "last_error", "consecutive_failures", "last_notified_at", "updated_at"])
    return {"message": "Тестовое уведомление отправлено в Telegram."}


def handle_telegram_update(update: dict) -> None:
    """Process a single Telegram Bot API Update object safely."""
    if not isinstance(update, dict):
        return
    message = update.get("message")
    if not isinstance(message, dict):
        return

    chat = message.get("chat") or {}
    # Security: ONLY accept private 1:1 chats — never deliver private project data into group chats
    if chat.get("type") != "private":
        return

    chat_id = chat.get("id")
    tg_user = message.get("from") or {}
    tg_user_id = tg_user.get("id")
    text = (message.get("text") or "").strip()
    if not isinstance(chat_id, int) or not isinstance(tg_user_id, int) or not text:
        return

    # Ignore non-command text to prevent bot reply amplification / Telegram flood DoS
    if not text.startswith("/"):
        return

    # Per-Telegram-user inbound command rate limit (10 commands / minute)
    if not _check_redis_rate_limit(f"notif:tg:cmd:{tg_user_id}", limit=10, window_seconds=60):
        return

    client = get_bot_client()
    if client is None:
        return

    parts = text.split(maxsplit=1)
    raw_cmd = parts[0].split("@", 1)[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    reply = None
    if raw_cmd == "/start":
        if arg:
            _, reply = complete_link_by_token(arg, tg_user, chat_id)
        else:
            existing = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
            if existing and existing.user.is_active:
                display = html.escape(existing.user.display_name or existing.user.email)
                reply = (
                    f"👋 Вы уже привязаны к аккаунту Gizmo <b>{display}</b>.\n"
                    "Используйте /status для проверки настроек или /help для списка команд."
                )
            else:
                base_url = resolve_base_url()
                hint = (
                    f"<a href=\"{html.escape(base_url + '/settings/profile/notifications')}\">Настройки профиля → Уведомления</a>"
                    if base_url
                    else "Настройки профиля → Уведомления"
                )
                reply = (
                    "👋 Привет! Я бот уведомлений <b>Gizmo</b>.\n\n"
                    f"Чтобы привязать аккаунт, откройте {hint} и нажмите «Привязать Telegram»."
                )
    elif raw_cmd == "/status":
        link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
        if not link or not link.user.is_active:
            reply = "Аккаунт Gizmo не привязан или неактивен. Привяжите его в настройках профиля Gizmo."
        else:
            pref = get_or_create_preference(link.user)
            tg_cfg = normalize_channel_preferences(pref.telegram_preferences, "telegram")
            enabled_events = [k for k, v in tg_cfg["events"].items() if v]
            state_str = "🟢 Включены" if pref.telegram_enabled else "⚪️ Выключены"
            mode_str = "Мгновенно" if tg_cfg["delivery_mode"] == "immediate" else "Сводка (каждые 5 мин)"
            reply = (
                f"👤 Аккаунт: <b>{html.escape(link.user.display_name or link.user.email)}</b>\n"
                f"🔔 Уведомления: {state_str}\n"
                f"⏱ Режим доставки: {mode_str}\n"
                f"📌 Активные события ({len(enabled_events)}): <code>{html.escape(', '.join(enabled_events) or 'нет')}</code>"
            )
    elif raw_cmd == "/pause":
        link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
        if not link or not link.user.is_active:
            reply = "Аккаунт Gizmo не привязан или неактивен."
        else:
            pref = get_or_create_preference(link.user)
            pref.telegram_enabled = False
            pref.save(update_fields=["telegram_enabled", "updated_at"])
            reply = "🔕 Уведомления в Telegram приостановлены. Чтобы включить снова, отправьте /resume."
    elif raw_cmd == "/resume":
        link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
        if not link or not link.user.is_active:
            reply = "Аккаунт Gizmo не привязан или неактивен."
        else:
            pref = get_or_create_preference(link.user)
            pref.telegram_enabled = True
            pref.save(update_fields=["telegram_enabled", "updated_at"])
            if not link.is_active:
                link.is_active = True
                link.last_error = ""
                link.consecutive_failures = 0
                link.save(update_fields=["is_active", "last_error", "consecutive_failures", "updated_at"])
            reply = "🔔 Уведомления в Telegram включены согласно вашим настройкам в Gizmo."
    elif raw_cmd == "/unlink":
        link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
        if not link:
            reply = "Этот Telegram не привязан ни к одному аккаунту Gizmo."
        else:
            unlink_user_telegram(link.user, notify_chat=False)
            reply = "🔌 Аккаунт Gizmo успешно отвязан. Уведомления остановлены."
    elif raw_cmd == "/help":
        reply = (
            "🤖 <b>Команды бота Gizmo</b>\n\n"
            "/status — текущий статус привязки и настроек\n"
            "/resume — включить доставку уведомлений в Telegram\n"
            "/pause — приостановить уведомления в Telegram\n"
            "/unlink — отвязать аккаунт Gizmo\n"
            "/help — показать эту справку"
        )
    else:
        return

    if reply:
        try:
            client.send_message(chat_id=chat_id, text=reply, event_type=f"bot.{raw_cmd.lstrip('/')}")
        except TelegramAPIError as exc:
            logger.warning("Failed to reply to Telegram command: %s", redact_telegram_secrets(exc))


def _strip_html_for_telegram(raw_html: str | None, max_len: int = 350, *, workspace_id=None) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(str(raw_html), "html.parser")
    for mention in soup.find_all("mention-component"):
        raw_uid = mention.get("entity_identifier")
        name = None
        if raw_uid:
            try:
                parsed_uid = uuid.UUID(str(raw_uid))
            except (ValueError, TypeError):
                parsed_uid = None
            if parsed_uid is not None:
                qs = User.objects.filter(pk=parsed_uid, is_active=True)
                if workspace_id:
                    qs = qs.filter(
                        member_workspace__workspace_id=workspace_id,
                        member_workspace__is_active=True,
                    )
                name = qs.values_list("display_name", flat=True).first()
        mention.replace_with(f"@{name}" if name else "@user")
    text = " ".join(soup.get_text(" ").split())
    if len(text) > max_len:
        text = text[: max_len - 1] + "…"
    return text


def format_issue_telegram_message(
    *,
    entries: list[dict],
    base_url: str,
    include_comment_body: bool = True,
    include_link: bool = True,
) -> str:
    """Format one or more issue notification payloads into an escaped, length-budgeted Telegram HTML message."""
    first = entries[0] if entries else {}
    issue = first.get("issue") or {}
    ident = f"{issue.get('identifier', '')}-{issue.get('sequence_id', '')}".strip("-")
    issue_name = (issue.get("name") or "Задача")[:200]
    ws_id = issue.get("workspace_id")
    ws_slug = issue.get("workspace_slug") or ""
    proj_id = issue.get("project_id") or ""
    issue_id = issue.get("id") or ""

    header = f"📌 <b>{html.escape(ident)}</b> — {html.escape(issue_name)}"
    footer = ""
    if include_link and base_url and ws_slug and proj_id and issue_id:
        issue_url = f"{base_url}/{ws_slug}/projects/{proj_id}/issues/{issue_id}"
        footer = f"\n🔗 <a href=\"{html.escape(issue_url)}\">Открыть задачу в Gizmo</a>"

    lines = [header]
    used_len = len(header) + len(footer) + 64
    included = 0

    for entry in entries[:10]:
        act = entry.get("issue_activity") or {}
        actor_name = entry.get("actor_name") or ""
        if not actor_name and act.get("actor"):
            try:
                actor_uuid = uuid.UUID(str(act["actor"]))
                actor_name = (
                    User.objects.filter(pk=actor_uuid).values_list("display_name", flat=True).first() or ""
                )
            except (ValueError, TypeError):
                actor_name = ""
        actor_prefix = f"<b>{html.escape(actor_name[:80])}</b>: " if actor_name else ""
        field = act.get("field") or ""
        event_type = entry.get("event_type") or ""
        old_val = act.get("old_value")
        new_val = act.get("new_value")

        if event_type == "mention" or field == "mention":
            snippet = _strip_html_for_telegram(act.get("issue_comment") or new_val, max_len=300, workspace_id=ws_id)
            if include_comment_body and snippet:
                line = f"💬 {actor_prefix}упомянул(а) вас:\n<i>«{html.escape(snippet)}»</i>"
            else:
                line = f"💬 {actor_prefix}упомянул(а) вас в задаче"
        elif event_type == "comment" or field == "comment":
            snippet = _strip_html_for_telegram(act.get("issue_comment") or new_val, max_len=300, workspace_id=ws_id)
            if include_comment_body and snippet:
                line = f"💬 {actor_prefix}комментарий:\n<i>«{html.escape(snippet)}»</i>"
            else:
                line = f"💬 {actor_prefix}добавил(а) комментарий"
        elif event_type == "assigned":
            line = f"👤 {actor_prefix}назначил(а) задачу на вас"
        elif event_type == "state_change" or field == "state":
            old_s = html.escape(str(old_val or "—")[:100])
            new_s = html.escape(str(new_val or "—")[:100])
            line = f"🔄 {actor_prefix}статус: {old_s} → <b>{new_s}</b>"
        else:
            label = FIELD_LABELS_RU.get(field, field or "Обновление")
            old_s = html.escape(str(old_val)[:120]) if old_val not in (None, "", "None") else ""
            new_s = html.escape(str(new_val)[:120]) if new_val not in (None, "", "None") else ""
            if old_s and new_s:
                line = f"✏️ {actor_prefix}{html.escape(label)}: {old_s} → <b>{new_s}</b>"
            elif new_s:
                line = f"✏️ {actor_prefix}{html.escape(label)}: <b>{new_s}</b>"
            else:
                line = f"✏️ {actor_prefix}обновил(а) поле «{html.escape(label)}»"

        if used_len + len(line) + 1 > MAX_TELEGRAM_HTML_BUDGET:
            break
        lines.append(line)
        used_len += len(line) + 1
        included += 1

    remaining = len(entries) - included
    if remaining > 0:
        lines.append(f"… и ещё {remaining} обновлений")

    if footer:
        lines.append(footer)

    return "\n".join(lines)


def format_time_budget_telegram_message(*, data: dict, base_url: str, include_link: bool = True) -> str:
    title = (data or {}).get("title") or "Достигнут лимит бюджета времени"
    tb = (data or {}).get("time_budget") or {}
    ws_slug = (data or {}).get("workspace_slug") or ""
    proj_id = (data or {}).get("project_id") or ""
    proj_name = (data or {}).get("project_name") or ""
    limit_min = tb.get("limit_minutes") or 0
    total_min = tb.get("total_minutes") or 0
    month = tb.get("month") or ""
    limit_h = f"{limit_min / 60:.1f}".rstrip("0").rstrip(".")
    total_h = f"{total_min / 60:.1f}".rstrip("0").rstrip(".")

    lines = [
        f"⏱ <b>{html.escape(title)}</b>",
        f"Проект: <b>{html.escape(proj_name)}</b>",
        f"Месяц: {html.escape(str(month))}",
        f"Списано: <b>{html.escape(total_h)} ч.</b> из {html.escape(limit_h)} ч.",
    ]
    if include_link and base_url and ws_slug and proj_id:
        project_url = f"{base_url}/{ws_slug}/projects/{proj_id}/issues/"
        lines.append(f"\n🔗 <a href=\"{html.escape(project_url)}\">Открыть проект в Gizmo</a>")
    return "\n".join(lines)


def build_worker_notification_payload(
    *,
    entries: list[dict],
    entity_name: str,
    base_url: str,
    include_comment_body: bool = True,
    include_link: bool = True,
) -> dict:
    """Build a minimal, privacy-respecting Cloudflare Worker `/webhooks/tracker` payload."""
    first = entries[0] if entries else {}
    if entity_name != "issue":
        tb = (first or {}).get("time_budget") or {}
        ws_slug = (first or {}).get("workspace_slug") or ""
        proj_id = (first or {}).get("project_id") or ""
        proj_name = (first or {}).get("project_name") or ""
        limit_min = tb.get("limit_minutes") or 0
        total_min = tb.get("total_minutes") or 0
        month = tb.get("month") or ""
        limit_h = f"{limit_min / 60:.1f}".rstrip("0").rstrip(".")
        total_h = f"{total_min / 60:.1f}".rstrip("0").rstrip(".")
        details = f"Проект: {proj_name}\nМесяц: {month}\nСписано: {total_h} ч. из {limit_h} ч."
        has_https_base = isinstance(base_url, str) and base_url.startswith("https://")
        issue_url = (
            f"{base_url}/{ws_slug}/projects/{proj_id}/issues/"
            if (include_link and has_https_base and ws_slug and proj_id)
            else None
        )
        return {
            "event_type": "time_budget.alert",
            "issue_key": None,
            "title": str((first or {}).get("title") or "Достигнут лимит бюджета времени")[:160],
            "status": None,
            "details": details[:1200],
            "issue_url": issue_url[:500] if issue_url else None,
        }

    issue = first.get("issue") or {}
    ident = str(issue.get("identifier") or "").upper()
    seq = str(issue.get("sequence_id") or "")
    issue_key = f"{ident}-{seq}".strip("-")[:32]
    issue_name = str(issue.get("name") or "Задача")[:160]
    state_name = str(issue.get("state_name") or "")[:60] or None
    ws_id = issue.get("workspace_id")
    ws_slug = issue.get("workspace_slug") or ""
    proj_id = issue.get("project_id") or ""
    issue_id = issue.get("id") or ""
    has_https_base = isinstance(base_url, str) and base_url.startswith("https://")
    issue_url = (
        f"{base_url}/{ws_slug}/projects/{proj_id}/issues/{issue_id}"
        if (include_link and has_https_base and ws_slug and proj_id and issue_id)
        else None
    )

    last = entries[-1] if entries else {}
    act = last.get("issue_activity") or {}
    raw_event_type = last.get("event_type") or ""
    field = act.get("field") or ""

    if raw_event_type == "assigned":
        worker_type = "issue.assigned"
    elif raw_event_type == "state_change" or field == "state":
        worker_type = "issue.status_changed"
        if act.get("new_value"):
            state_name = str(act.get("new_value"))[:60]
    elif raw_event_type == "comment" or field == "comment":
        worker_type = "issue.commented"
    elif raw_event_type == "mention" or field == "mention":
        worker_type = "issue.mentioned"
    else:
        worker_type = "issue.updated"

    detail_lines: list[str] = []
    for entry in entries[:5]:
        e_act = entry.get("issue_activity") or {}
        e_type = entry.get("event_type") or ""
        e_field = e_act.get("field") or ""
        actor = str(entry.get("actor_name") or "").strip()[:80]
        prefix = f"{actor}: " if actor else ""
        if e_type in ("comment", "mention") or e_field in ("comment", "mention"):
            snippet = _strip_html_for_telegram(
                e_act.get("issue_comment") or e_act.get("new_value"),
                max_len=240,
                workspace_id=ws_id,
            )
            if include_comment_body and snippet:
                action_label = "упоминание" if (e_type == "mention" or e_field == "mention") else "комментарий"
                detail_lines.append(f"{prefix}{action_label}: «{snippet}»")
            else:
                detail_lines.append(f"{prefix}новый комментарий" if e_type == "comment" or e_field == "comment" else f"{prefix}упоминание в задаче")
        elif e_type == "state_change" or e_field == "state":
            old_s = str(e_act.get("old_value") or "—")[:60]
            new_s = str(e_act.get("new_value") or "—")[:60]
            detail_lines.append(f"{prefix}статус: {old_s} → {new_s}")
        elif e_type == "assigned":
            detail_lines.append(f"{prefix}назначил(а) задачу на вас")
        else:
            label = FIELD_LABELS_RU.get(e_field, e_field or "Обновление")
            new_s = str(e_act.get("new_value") or "")[:80]
            if new_s and new_s != "None":
                detail_lines.append(f"{prefix}{label}: {new_s}")
            else:
                detail_lines.append(f"{prefix}обновил(а) поле «{label}»")

    if len(entries) > 5:
        detail_lines.append(f"… и ещё {len(entries) - 5} обновлений")

    return {
        "event_type": worker_type,
        "issue_key": issue_key,
        "title": issue_name,
        "status": state_name,
        "details": "\n".join(detail_lines)[:1200] if detail_lines else None,
        "issue_url": issue_url[:500] if issue_url else None,
    }
