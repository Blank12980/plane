# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""God Mode Playground & Instance Diagnostics endpoints (SMTP, Telegram, AI, and core subsystems)."""

from __future__ import annotations

from datetime import timedelta
import html
import os
import re
from smtplib import (
    SMTPAuthenticationError,
    SMTPConnectError,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
    SMTPServerDisconnected,
)
import time
import uuid

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.mail import BadHeaderError, EmailMultiAlternatives, get_connection
from django.core.validators import validate_email
from django.db import connection, transaction
from django.db.models import Q
from django.db.models.functions import Greatest
from django.shortcuts import get_object_or_404
from django.utils import timezone
import nh3
from rest_framework import status
from rest_framework.response import Response

from .ai import _check_admin_action_rate_limit, serialize_request_log
from .base import BaseAPIView
from .mcp import mcp_activity_queryset, mcp_health
from plane.ai.gateway import execute_ai_request
from plane.celery import app as celery_app
from plane.db.models import (
    APIToken,
    EmailNotificationLog,
    Issue,
    Project,
    TelegramNotificationLog,
    User,
    UserTelegramLink,
    Workspace,
)
from plane.license.api.permissions import InstanceSuperAdminPermission
from plane.license.models import (
    AIAPIKey,
    AIModel,
    AIProvider,
    AIRequestLog,
    McpSettings,
    TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER,
    TELEGRAM_DELIVERY_MODE_POLLING,
    TelegramSettings,
)
from plane.license.utils.instance_value import get_configuration_value, get_email_configuration
from plane.notifications.email_service import (
    check_test_email_rate_limit,
    get_email_notification_policy,
    get_smtp_status,
    parse_smtp_port,
    sanitize_header_value,
    validate_smtp_host,
)
from plane.notifications.preferences import (
    NOTIFICATION_EVENT_KEYS,
    NOTIFICATION_RELATION_KEYS,
    evaluate_channel_delivery,
    get_or_create_preference,
    normalize_channel_preferences,
)
from plane.notifications.telegram_client import TelegramAPIError, redact_bot_token
from plane.notifications.telegram_service import (
    get_bot_client,
    get_telegram_policy,
    get_worker_client,
    handle_telegram_update,
)
from plane.settings.redis import redis_instance

SAFE_EMAIL_HTML_TAGS = {
    "p",
    "br",
    "b",
    "strong",
    "i",
    "em",
    "u",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "a",
    "h1",
    "h2",
    "h3",
    "span",
    "div",
    "hr",
}
SAFE_EMAIL_HTML_ATTRS = {"a": {"href", "title"}}


def _no_store(data, http_status=status.HTTP_200_OK) -> Response:
    response = Response(data, status=http_status)
    response["Cache-Control"] = "no-store"
    return response


def _ms(start: float) -> int:
    return max(0, int(round((time.monotonic() - start) * 1000)))


URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^@\s/]+)@")


def _scrub_diagnostic_error(exc: Exception) -> str:
    """Scrub any embedded connection URI credentials from diagnostic error messages."""
    return URL_CREDENTIALS_RE.sub(r"\1[REDACTED]@", str(exc))[:200]


def _run_check(check_id: str, name: str, fn) -> dict:
    start = time.monotonic()
    try:
        result = fn()
        return {
            "id": check_id,
            "name": name,
            "status": result.get("status", "ok"),
            "latency_ms": _ms(start),
            "summary": result.get("summary", ""),
            "details": result.get("details", {}),
        }
    except Exception as exc:
        return {
            "id": check_id,
            "name": name,
            "status": "error",
            "latency_ms": _ms(start),
            "summary": f"Ошибка проверки: {type(exc).__name__}",
            "details": {"error_type": type(exc).__name__},
        }


def _check_database() -> dict:
    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
        cursor.fetchone()
    return {
        "status": "ok",
        "summary": "PostgreSQL доступен и отвечает на запросы.",
        "details": {
            "users": User.objects.count(),
            "workspaces": Workspace.objects.filter(deleted_at__isnull=True).count(),
            "projects": Project.objects.filter(deleted_at__isnull=True).count(),
            "issues": Issue.objects.filter(deleted_at__isnull=True).count(),
            "active_api_tokens": APIToken.objects.filter(is_active=True).count(),
        },
    }


def _check_redis() -> dict:
    probe_key = f"playground:health:{uuid.uuid4().hex}"
    ri = redis_instance()
    ri.set(probe_key, "ok", ex=15)
    raw = ri.get(probe_key)
    ri.delete(probe_key)
    val = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
    if val != "ok":
        return {"status": "error", "summary": "Redis вернул некорректное значение при проверке записи/чтения."}

    cache_key = f"playground:cache:{uuid.uuid4().hex}"
    cache.set(cache_key, "ok", 15)
    cache_ok = cache.get(cache_key) == "ok"
    cache.delete(cache_key)
    return {
        "status": "ok" if cache_ok else "warn",
        "summary": "Redis и Django cache работают штатно." if cache_ok else "Redis доступен, но Django cache не подтвердил запись.",
        "details": {"redis_roundtrip": True, "django_cache_roundtrip": cache_ok},
    }


def _check_celery() -> dict:
    celery_imports = getattr(settings, "CELERY_IMPORTS", ())
    logger_registered = "plane.bgtasks.logger_task" in celery_imports
    workers = []
    ping_error = None
    try:
        resp = celery_app.control.inspect(timeout=2.0).ping()
        if isinstance(resp, dict):
            workers = list(resp.keys())
    except Exception as exc:
        ping_error = _scrub_diagnostic_error(exc)

    if workers:
        return {
            "status": "ok" if logger_registered else "warn",
            "summary": f"Активных Celery-воркеров: {len(workers)}.",
            "details": {
                "workers_count": len(workers),
                "workers": workers[:10],
                "logger_task_in_imports": logger_registered,
            },
        }
    return {
        "status": "warn",
        "summary": "Нет ответа от Celery-воркеров (возможно, брокер/воркер не запущен или перегружен).",
        "details": {
            "workers_count": 0,
            "logger_task_in_imports": logger_registered,
            "error": ping_error or "no worker replied within 2s",
        },
    }


def _check_storage() -> dict:
    probe_name = f"healthcheck/playground_probe_{uuid.uuid4().hex}.txt"
    saved_name = default_storage.save(probe_name, ContentFile(b"gizmo-ok"))
    try:
        with default_storage.open(saved_name, "rb") as fh:
            data = fh.read()
        ok = data == b"gizmo-ok"
    finally:
        try:
            default_storage.delete(saved_name)
        except Exception:
            pass
    return {
        "status": "ok" if ok else "error",
        "summary": "Файловое хранилище (S3/MinIO/Media) успешно прошло тест запись→чтение→удаление." if ok else "Не удалось прочитать тестовый файл.",
        "details": {
            "storage_backend": default_storage.__class__.__name__,
            "use_minio": bool(getattr(settings, "USE_MINIO", False)),
            "bucket": getattr(settings, "AWS_STORAGE_BUCKET_NAME", None),
        },
    }


def _check_smtp() -> dict:
    smtp_status = get_smtp_status()
    if not smtp_status["enable_smtp"]:
        return {
            "status": "skipped",
            "summary": "SMTP выключен (ENABLE_SMTP=0). Включите и настройте SMTP в разделе «Почта».",
            "details": smtp_status,
        }
    (
        email_host,
        email_host_user,
        email_host_password,
        email_port,
        email_use_tls,
        email_use_ssl,
        _email_from,
    ) = get_email_configuration()
    port = parse_smtp_port(email_port)
    if not (email_host or "").strip() or port is None:
        return {
            "status": "error",
            "summary": "SMTP включён, но не задан хост или корректный порт.",
            "details": smtp_status,
        }
    try:
        safe_host = validate_smtp_host(email_host)
    except ValueError as exc:
        return {
            "status": "error",
            "summary": f"Небезопасный или некорректный SMTP-хост: {exc}",
            "details": smtp_status,
        }
    use_ssl = str(email_use_ssl) == "1"
    use_tls = str(email_use_tls) == "1" and not use_ssl
    conn = get_connection(
        host=safe_host,
        port=port,
        username=email_host_user or None,
        password=email_host_password or None,
        use_tls=use_tls,
        use_ssl=use_ssl,
        timeout=8,
    )
    try:
        conn.open()
        conn.close()
        return {
            "status": "ok",
            "summary": f"Успешное подключение и аутентификация на SMTP {safe_host}:{port}.",
            "details": {**smtp_status, "tls": use_tls, "ssl": use_ssl},
        }
    except SMTPAuthenticationError:
        return {
            "status": "error",
            "summary": "SMTP-сервер отклонил логин или пароль.",
            "details": smtp_status,
        }
    except Exception:
        return {
            "status": "error",
            "summary": "Не удалось подключиться к SMTP-серверу. Проверьте хост, порт и режим TLS/SSL.",
            "details": smtp_status,
        }


def _check_telegram() -> dict:
    policy = get_telegram_policy()
    active_links = UserTelegramLink.objects.filter(is_active=True).count()
    if not policy["has_bot_token"]:
        return {
            "status": "skipped",
            "summary": "Токен Telegram-бота не задан. Настройте его в разделе «Telegram».",
            "details": {
                "enabled": policy["enabled"],
                "has_proxy": policy["has_proxy"],
                "proxy_url_masked": policy["proxy_url_masked"],
                "active_links": active_links,
            },
        }
    client = get_bot_client()
    if client is None:
        return {
            "status": "error",
            "summary": "Сохранённый токен Telegram-бота имеет некорректный формат.",
            "details": {
                "enabled": policy["enabled"],
                "has_proxy": policy["has_proxy"],
                "proxy_url_masked": policy["proxy_url_masked"],
                "active_links": active_links,
            },
        }
    try:
        me = client.get_me()
        wh = client.get_webhook_info()
        return {
            "status": "ok" if policy["enabled"] else "warn",
            "summary": (
                f"Бот @{me.get('username')} отвечает. Привязанных аккаунтов: {active_links}."
                if policy["enabled"]
                else f"Бот @{me.get('username')} отвечает, но интеграция Telegram выключена."
            ),
            "details": {
                "enabled": policy["enabled"],
                "has_proxy": policy["has_proxy"],
                "proxy_url_masked": policy["proxy_url_masked"],
                "bot_username": me.get("username"),
                "delivery_mode": policy["delivery_mode"],
                "webhook_url": wh.get("url") or "",
                "pending_update_count": wh.get("pending_update_count", 0),
                "last_error_message": wh.get("last_error_message") or "",
                "active_links": active_links,
            },
        }
    except TelegramAPIError as exc:
        return {
            "status": "error",
            "summary": f"Telegram API вернул ошибку: {redact_bot_token(str(exc))[:200]}",
            "details": {
                "enabled": policy["enabled"],
                "has_proxy": policy["has_proxy"],
                "proxy_url_masked": policy["proxy_url_masked"],
                "active_links": active_links,
            },
        }


def _check_mcp() -> dict:
    settings_row = McpSettings.load()
    health = mcp_health()
    day_ago = timezone.now() - timedelta(hours=24)
    calls_24h = mcp_activity_queryset(day_ago).count()
    celery_imports = getattr(settings, "CELERY_IMPORTS", ())
    logger_ok = "plane.bgtasks.logger_task" in celery_imports

    if not settings_row.enabled:
        st = "skipped"
        summary = "MCP выключен администратором экземпляра."
    elif health["status"] == "ok" and logger_ok:
        st = "ok"
        summary = f"MCP-сервер v{health.get('version') or '?'} доступен. Вызовов в журнале за 24 ч: {calls_24h}."
    elif health["status"] != "ok":
        st = "warn"
        summary = f"Контейнер MCP недоступен по внутренней сети. Записей в журнале за 24 ч: {calls_24h}."
    else:
        st = "warn"
        summary = "MCP доступен, но фоновый логгер не зарегистрирован."

    return {
        "status": st,
        "summary": summary,
        "details": {
            "enabled": settings_row.enabled,
            "container_health": health,
            "calls_24h": calls_24h,
            "direct_mcp_capture": True,
            "logger_task_registered": logger_ok,
        },
    }


def _check_notifications() -> dict:
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    email_policy = get_email_notification_policy()
    tg_policy = get_telegram_policy()

    email_pending = EmailNotificationLog.objects.filter(processed_at__isnull=True).count()
    email_sent_24h = EmailNotificationLog.objects.filter(sent_at__gte=day_ago).count()
    tg_pending = TelegramNotificationLog.objects.filter(processed_at__isnull=True).count()
    tg_sent_24h = TelegramNotificationLog.objects.filter(sent_at__gte=day_ago).count()
    tg_failed_24h = TelegramNotificationLog.objects.filter(
        created_at__gte=day_ago, sent_at__isnull=True
    ).exclude(error_message="").count()

    st = "ok" if (email_policy["active"] or tg_policy["active"]) else "warn"
    return {
        "status": st,
        "summary": f"За 24 ч отправлено: Email {email_sent_24h}, Telegram {tg_sent_24h}. В очереди: Email {email_pending}, Telegram {tg_pending}.",
        "details": {
            "email_active": email_policy["active"],
            "telegram_active": tg_policy["active"],
            "email_pending": email_pending,
            "email_sent_24h": email_sent_24h,
            "telegram_pending": tg_pending,
            "telegram_sent_24h": tg_sent_24h,
            "telegram_failed_24h": tg_failed_24h,
        },
    }


def _check_auth() -> dict:
    keys = [
        {"key": "ENABLE_SIGNUP", "default": "1"},
        {"key": "ENABLE_EMAIL_PASSWORD", "default": "1"},
        {"key": "ENABLE_MAGIC_LINK_LOGIN", "default": "0"},
        {"key": "GOOGLE_CLIENT_ID", "default": ""},
        {"key": "GITHUB_CLIENT_ID", "default": ""},
        {"key": "GITLAB_CLIENT_ID", "default": ""},
    ]
    vals = dict(zip([k["key"] for k in keys], get_configuration_value(keys)))
    enabled_methods = []
    if str(vals["ENABLE_EMAIL_PASSWORD"]) == "1":
        enabled_methods.append("email_password")
    if str(vals["ENABLE_MAGIC_LINK_LOGIN"]) == "1":
        enabled_methods.append("magic_link")
    if vals["GOOGLE_CLIENT_ID"]:
        enabled_methods.append("google")
    if vals["GITHUB_CLIENT_ID"]:
        enabled_methods.append("github")
    if vals["GITLAB_CLIENT_ID"]:
        enabled_methods.append("gitlab")

    return {
        "status": "ok" if enabled_methods else "warn",
        "summary": f"Активные способы входа: {', '.join(enabled_methods) or 'не настроены'}.",
        "details": {
            "signup_enabled": str(vals["ENABLE_SIGNUP"]) == "1",
            "methods": enabled_methods,
        },
    }


def _check_ai() -> dict:
    now = timezone.now()
    day_ago = now - timedelta(hours=24)
    providers = AIProvider.objects.filter(is_active=True).count()
    keys_qs = AIAPIKey.objects.filter(is_active=True)
    keys_active = keys_qs.count()
    keys_expired = keys_qs.filter(expires_at__isnull=False, expires_at__lte=now).count()
    models_active = AIModel.objects.filter(is_active=True).count()
    logs_24h = AIRequestLog.objects.filter(created_at__gte=day_ago).count()
    errors_24h = AIRequestLog.objects.filter(created_at__gte=day_ago).exclude(status="success").count()

    if models_active == 0:
        st = "skipped"
        summary = "Управляемые AI-модели ещё не добавлены (раздел «Искусственный интеллект»)."
    elif keys_expired > 0:
        st = "warn"
        summary = f"Активных моделей: {models_active}, но есть просроченные API-ключи ({keys_expired})."
    else:
        st = "ok"
        summary = f"Провайдеров: {providers}, ключей: {keys_active}, моделей: {models_active}. Запросов за 24 ч: {logs_24h}."

    return {
        "status": st,
        "summary": summary,
        "details": {
            "providers_active": providers,
            "keys_active": keys_active,
            "keys_expired": keys_expired,
            "models_active": models_active,
            "requests_24h": logs_24h,
            "errors_24h": errors_24h,
        },
    }


def _check_mail_stack() -> dict:
    enabled = os.environ.get("MAIL_STACK_ENABLED", "0") == "1"
    domain = os.environ.get("MAIL_DOMAIN", "")
    if not enabled:
        return {
            "status": "skipped",
            "summary": "Встроенный почтовый стек (Mailu/IMAP) отключён.",
            "details": {"enabled": False},
        }
    return {
        "status": "ok" if domain else "warn",
        "summary": f"Почтовый стек включён для домена {domain}." if domain else "Почтовый стек включён, но MAIL_DOMAIN не задан.",
        "details": {"enabled": True, "domain": domain},
    }


DIAGNOSTIC_CHECKS = [
    ("database", "База данных (PostgreSQL)", _check_database),
    ("redis", "Кэш и брокер состояний (Redis / Valkey)", _check_redis),
    ("celery", "Очередь фоновых задач (Celery)", _check_celery),
    ("storage", "Файловое хранилище (S3 / MinIO)", _check_storage),
    ("smtp", "SMTP-сервис", _check_smtp),
    ("telegram", "Telegram-бот", _check_telegram),
    ("mcp", "MCP-сервер и журнал вызовов", _check_mcp),
    ("notifications", "Пайплайн уведомлений", _check_notifications),
    ("auth", "Методы аутентификации", _check_auth),
    ("ai", "Реестр и шлюз ИИ", _check_ai),
    ("mail_stack", "Почтовый стек", _check_mail_stack),
]


class PlaygroundDiagnosticsEndpoint(BaseAPIView):
    """Run safe, non-destructive diagnostics across core instance subsystems."""

    permission_classes = [InstanceSuperAdminPermission]

    def _execute(self, requested_checks: list[str] | None = None):
        overall_start = time.monotonic()
        requested_set = {str(c).strip() for c in requested_checks} if requested_checks else None
        results = []
        for check_id, name, fn in DIAGNOSTIC_CHECKS:
            if requested_set is not None and check_id not in requested_set:
                continue
            results.append(_run_check(check_id, name, fn))

        summary = {"ok": 0, "warn": 0, "error": 0, "skipped": 0}
        for item in results:
            st = item["status"]
            summary[st] = summary.get(st, 0) + 1

        return _no_store(
            {
                "checked_at": timezone.now().isoformat(),
                "total_ms": _ms(overall_start),
                "summary": summary,
                "checks": results,
            }
        )

    def get(self, request):
        if not _check_admin_action_rate_limit(request.user.id, "diagnostics", limit=20, window_seconds=60):
            return _no_store(
                {"error": "Too many diagnostic runs. Please wait a minute."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )
        return self._execute()

    def post(self, request):
        if not _check_admin_action_rate_limit(request.user.id, "diagnostics", limit=20, window_seconds=60):
            return _no_store(
                {"error": "Too many diagnostic runs. Please wait a minute."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )
        checks = request.data.get("checks") if isinstance(request.data, dict) else None
        if checks is not None and not isinstance(checks, list):
            return _no_store({"error": "checks must be a list of check IDs."}, status.HTTP_400_BAD_REQUEST)
        return self._execute(requested_checks=checks)


class PlaygroundTargetsEndpoint(BaseAPIView):
    """Returns selector lists (linked Telegram users, users, workspaces, AI models) for the Playground UI."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        links = list(
            UserTelegramLink.objects.select_related("user")
            .filter(is_active=True)
            .order_by("-linked_at")[:100]
        )
        users = list(User.objects.filter(is_active=True).order_by("-date_joined")[:100])
        workspaces = list(Workspace.objects.filter(deleted_at__isnull=True).order_by("name")[:100])
        models = list(
            AIModel.objects.select_related("api_key", "api_key__provider")
            .filter(is_active=True, api_key__is_active=True, api_key__provider__is_active=True)
            .order_by("-is_default", "name")[:100]
        )
        return _no_store(
            {
                "telegram_links": [
                    {
                        "id": str(link.id),
                        "user_id": str(link.user_id),
                        "user_email": link.user.email,
                        "user_display_name": link.user.display_name,
                        "telegram_username": link.telegram_username,
                        "telegram_first_name": link.first_name,
                    }
                    for link in links
                ],
                "users": [
                    {
                        "id": str(u.id),
                        "email": u.email,
                        "display_name": u.display_name,
                        "user_timezone": u.user_timezone,
                    }
                    for u in users
                ],
                "workspaces": [{"id": str(w.id), "slug": w.slug, "name": w.name} for w in workspaces],
                "ai_models": [
                    {
                        "id": str(m.id),
                        "name": m.name,
                        "model_id": m.model_id,
                        "provider_name": m.api_key.provider.name,
                        "provider_type": m.api_key.provider.provider_type,
                        "input_modalities": list(m.input_modalities or []),
                        "output_modalities": list(m.output_modalities or []),
                        "is_default": m.is_default,
                    }
                    for m in models
                ],
                "notification_events": list(NOTIFICATION_EVENT_KEYS),
                "notification_relations": list(NOTIFICATION_RELATION_KEYS),
            }
        )


class PlaygroundSmtpEndpoint(BaseAPIView):
    """Interactive SMTP Playground: connection/auth test and custom email delivery test."""

    permission_classes = [InstanceSuperAdminPermission]

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        if not check_test_email_rate_limit(request.user.id, limit=10, window_seconds=600):
            return _no_store(
                {"error": "Too many SMTP playground requests. Please wait a few minutes."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        action = str(request.data.get("action") or "send_test").strip()
        smtp_status = get_smtp_status()
        (
            email_host,
            email_host_user,
            email_host_password,
            email_port,
            email_use_tls,
            email_use_ssl,
            email_from,
        ) = get_email_configuration()

        port = parse_smtp_port(email_port)
        if not (email_host or "").strip() or port is None:
            return _no_store(
                {"error": "SMTP host and a valid port (1-65535) must be configured first."},
                status.HTTP_400_BAD_REQUEST,
            )
        try:
            safe_host = validate_smtp_host(email_host)
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        use_ssl = str(email_use_ssl) == "1"
        use_tls = str(email_use_tls) == "1" and not use_ssl

        connection_obj = get_connection(
            host=safe_host,
            port=port,
            username=email_host_user or None,
            password=email_host_password or None,
            use_tls=use_tls,
            use_ssl=use_ssl,
            timeout=15,
        )

        if action == "check_connection":
            start = time.monotonic()
            try:
                connection_obj.open()
                connect_ms = _ms(start)
                connection_obj.close()
                return _no_store(
                    {
                        "ok": True,
                        "action": "check_connection",
                        "latency_ms": connect_ms,
                        "smtp_enabled": smtp_status["enable_smtp"],
                        "host": safe_host,
                        "port": port,
                        "tls": use_tls,
                        "ssl": use_ssl,
                        "message": "Успешное подключение и аутентификация на SMTP-сервере.",
                    }
                )
            except SMTPAuthenticationError:
                return _no_store(
                    {"ok": False, "error": "Invalid SMTP credentials provided."},
                    status.HTTP_400_BAD_REQUEST,
                )
            except Exception:
                return _no_store(
                    {
                        "ok": False,
                        "error": "Could not connect to SMTP server. Check host, port, TLS/SSL mode, and credentials.",
                    },
                    status.HTTP_400_BAD_REQUEST,
                )

        # action == "send_test"
        receiver_email = sanitize_header_value(request.data.get("receiver_email") or "")
        if not receiver_email:
            return _no_store({"error": "receiver_email is required."}, status.HTTP_400_BAD_REQUEST)
        try:
            validate_email(receiver_email)
        except DjangoValidationError:
            return _no_store({"error": "Invalid receiver email address."}, status.HTTP_400_BAD_REQUEST)

        subject = sanitize_header_value(request.data.get("subject") or "Тестовое письмо из Gizmo Playground")[:200]
        body_text = str(request.data.get("body_text") or "Тестовое письмо, отправленное из God Mode Playground.")[:10000]
        body_html_raw = str(request.data.get("body_html") or "")[:20000]
        body_html = (
            nh3.clean(
                body_html_raw,
                tags=SAFE_EMAIL_HTML_TAGS,
                attributes=SAFE_EMAIL_HTML_ATTRS,
                url_schemes={"http", "https", "mailto"},
            )
            if body_html_raw.strip()
            else ""
        )

        start = time.monotonic()
        try:
            msg = EmailMultiAlternatives(
                subject=subject,
                body=body_text,
                from_email=sanitize_header_value(email_from),
                to=[receiver_email],
                connection=connection_obj,
            )
            msg._gizmo_source = "playground"
            if body_html:
                msg.attach_alternative(body_html, "text/html")
            msg.send(fail_silently=False)
            return _no_store(
                {
                    "ok": True,
                    "action": "send_test",
                    "latency_ms": _ms(start),
                    "smtp_enabled": smtp_status["enable_smtp"],
                    "receiver_email": receiver_email,
                    "subject": subject,
                    "message": "Тестовое письмо успешно отправлено.",
                }
            )
        except BadHeaderError:
            return _no_store({"ok": False, "error": "Invalid email header."}, status.HTTP_400_BAD_REQUEST)
        except SMTPAuthenticationError:
            return _no_store({"ok": False, "error": "Invalid SMTP credentials provided."}, status.HTTP_400_BAD_REQUEST)
        except SMTPSenderRefused:
            return _no_store({"ok": False, "error": "From address was refused by SMTP server."}, status.HTTP_400_BAD_REQUEST)
        except SMTPRecipientsRefused:
            return _no_store({"ok": False, "error": "Recipient address was refused by SMTP server."}, status.HTTP_400_BAD_REQUEST)
        except (SMTPConnectError, SMTPServerDisconnected, TimeoutError, ConnectionError, Exception):
            return _no_store(
                {
                    "ok": False,
                    "error": "Could not deliver test email. Check SMTP host, port, TLS/SSL mode, and credentials.",
                },
                status.HTTP_400_BAD_REQUEST,
            )


class PlaygroundTelegramEndpoint(BaseAPIView):
    """Interactive Telegram Bot Playground: verify bot, send test message, poll once, simulate routing."""

    permission_classes = [InstanceSuperAdminPermission]

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        if not _check_admin_action_rate_limit(request.user.id, "tg_playground", limit=20, window_seconds=60):
            return _no_store(
                {"error": "Too many Telegram playground actions. Please wait a minute."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        action = str(request.data.get("action") or "verify_bot").strip()

        if action == "verify_bot":
            start = time.monotonic()
            policy = get_telegram_policy()
            if policy["delivery_mode"] == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
                worker_client = get_worker_client()
                if worker_client is None:
                    return _no_store(
                        {"ok": False, "error": "Cloudflare Worker is not configured."},
                        status.HTTP_400_BAD_REQUEST,
                    )
                try:
                    worker_client.check_health()
                    verified = worker_client.verify_bot()
                    bot = verified.get("bot") if isinstance(verified.get("bot"), dict) else {}
                    wh = verified.get("webhook") if isinstance(verified.get("webhook"), dict) else {}
                    return _no_store(
                        {
                            "ok": True,
                            "action": "verify_bot",
                            "via_worker": True,
                            "latency_ms": _ms(start),
                            "has_proxy": False,
                            "proxy_url_masked": "",
                            "bot": {
                                "id": bot.get("id"),
                                "username": bot.get("username"),
                                "first_name": bot.get("first_name"),
                            },
                            "webhook": {
                                "url": wh.get("url") or "",
                                "pending_update_count": wh.get("pending_update_count", 0),
                                "last_error_message": wh.get("last_error_message") or "",
                            },
                        }
                    )
                except TelegramAPIError as exc:
                    return _no_store(
                        {"ok": False, "error": redact_bot_token(str(exc)), "latency_ms": _ms(start)},
                        status.HTTP_400_BAD_REQUEST,
                    )

            client = get_bot_client()
            if client is None:
                return _no_store({"ok": False, "error": "Telegram bot token is not configured."}, status.HTTP_400_BAD_REQUEST)
            try:
                me = client.get_me()
                wh = client.get_webhook_info()
                return _no_store(
                    {
                        "ok": True,
                        "action": "verify_bot",
                        "latency_ms": _ms(start),
                        "has_proxy": policy["has_proxy"],
                        "proxy_url_masked": policy["proxy_url_masked"],
                        "bot": {
                            "id": me.get("id"),
                            "username": me.get("username"),
                            "first_name": me.get("first_name"),
                        },
                        "webhook": {
                            "url": wh.get("url") or "",
                            "pending_update_count": wh.get("pending_update_count", 0),
                            "last_error_message": wh.get("last_error_message") or "",
                        },
                    }
                )
            except TelegramAPIError as exc:
                return _no_store(
                    {"ok": False, "error": redact_bot_token(str(exc)), "latency_ms": _ms(start)},
                    status.HTTP_400_BAD_REQUEST,
                )

        if action == "send_message":
            link_id = request.data.get("link_id")
            message = str(request.data.get("message") or "").strip()
            if not link_id:
                return _no_store({"error": "link_id is required."}, status.HTTP_400_BAD_REQUEST)
            if not message or len(message) > 3500:
                return _no_store({"error": "message must be between 1 and 3500 characters."}, status.HTTP_400_BAD_REQUEST)
            link = get_object_or_404(UserTelegramLink.objects.select_related("user"), pk=link_id, is_active=True)
            policy = get_telegram_policy()
            if policy["delivery_mode"] == TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
                worker_client = get_worker_client()
                if worker_client is None:
                    return _no_store({"error": "Cloudflare Worker is not configured."}, status.HTTP_400_BAD_REQUEST)
                start = time.monotonic()
                res = worker_client.send_event(
                    delivery_id=str(uuid.uuid4()),
                    event_type="system.test",
                    chat_id=link.telegram_chat_id,
                    title="Gizmo Playground",
                    details=message,
                )
                if res.outcome != "sent":
                    return _no_store(
                        {"ok": False, "error": res.error, "latency_ms": _ms(start)},
                        status.HTTP_400_BAD_REQUEST,
                    )
                return _no_store(
                    {
                        "ok": True,
                        "action": "send_message",
                        "via_worker": True,
                        "latency_ms": _ms(start),
                        "message_id": None,
                        "recipient": {
                            "user_email": link.user.email,
                            "telegram_username": link.telegram_username,
                        },
                    }
                )

            client = get_bot_client()
            if client is None:
                return _no_store({"error": "Telegram bot token is not configured."}, status.HTTP_400_BAD_REQUEST)
            start = time.monotonic()
            safe_html = f"<b>🧪 Gizmo Playground</b>\n{html.escape(message)}"
            try:
                result = client.send_message(
                    chat_id=link.telegram_chat_id,
                    text=safe_html,
                    parse_mode="HTML",
                    event_type="playground",
                )
                return _no_store(
                    {
                        "ok": True,
                        "action": "send_message",
                        "latency_ms": _ms(start),
                        "message_id": result.get("message_id") if isinstance(result, dict) else None,
                        "recipient": {
                            "user_email": link.user.email,
                            "telegram_username": link.telegram_username,
                        },
                    }
                )
            except TelegramAPIError as exc:
                return _no_store(
                    {"ok": False, "error": redact_bot_token(str(exc)), "latency_ms": _ms(start)},
                    status.HTTP_400_BAD_REQUEST,
                )

        if action == "poll_once":
            row = TelegramSettings.load()
            if row.delivery_mode != TELEGRAM_DELIVERY_MODE_POLLING:
                return _no_store(
                    {"error": "Manual poll_once is only available when delivery_mode is 'polling'."},
                    status.HTTP_400_BAD_REQUEST,
                )
            client = get_bot_client()
            if client is None:
                return _no_store({"error": "Telegram bot token is not configured."}, status.HTTP_400_BAD_REQUEST)

            lock_id = "telegram_bot_poll_lock"
            lock_acquired = True
            try:
                lock_acquired = bool(redis_instance().set(lock_id, "playground", nx=True, ex=30))
            except Exception:
                lock_acquired = True
            if not lock_acquired:
                return _no_store(
                    {"ok": False, "error": "Another Telegram poll is currently in progress. Try again in a moment."},
                    status.HTTP_409_CONFLICT,
                )

            start = time.monotonic()
            processed = 0
            try:
                row.refresh_from_db()
                updates = client.get_updates(offset=row.last_polling_offset, timeout=0, limit=25)
                max_next_offset = row.last_polling_offset
                for upd in updates or []:
                    upd_id = upd.get("update_id")
                    if isinstance(upd_id, int) and upd_id + 1 > max_next_offset:
                        max_next_offset = upd_id + 1
                    handle_telegram_update(upd)
                    processed += 1
                if max_next_offset > row.last_polling_offset:
                    with transaction.atomic():
                        TelegramSettings.objects.filter(pk=row.pk).update(
                            last_polling_offset=Greatest("last_polling_offset", max_next_offset),
                            updated_at=timezone.now(),
                        )
                    row.refresh_from_db()
                return _no_store(
                    {
                        "ok": True,
                        "action": "poll_once",
                        "latency_ms": _ms(start),
                        "updates_processed": processed,
                        "next_offset": row.last_polling_offset,
                    }
                )
            except TelegramAPIError as exc:
                return _no_store(
                    {"ok": False, "error": redact_bot_token(str(exc)), "latency_ms": _ms(start)},
                    status.HTTP_400_BAD_REQUEST,
                )
            finally:
                try:
                    redis_instance().delete(lock_id)
                except Exception:
                    pass

        if action == "simulate_notification":
            user_id = request.data.get("user_id")
            channel = str(request.data.get("channel") or "telegram").strip().lower()
            event_type = str(request.data.get("event_type") or "comment").strip()
            relation = str(request.data.get("relation") or "assigned").strip()
            workspace_id = request.data.get("workspace_id") or None
            project_id = request.data.get("project_id") or None
            is_completed_state = bool(request.data.get("is_completed_state", False))

            if channel not in ("email", "telegram"):
                return _no_store({"error": "channel must be 'email' or 'telegram'."}, status.HTTP_400_BAD_REQUEST)
            if event_type not in NOTIFICATION_EVENT_KEYS:
                return _no_store({"error": "Invalid event_type."}, status.HTTP_400_BAD_REQUEST)
            if relation and relation not in NOTIFICATION_RELATION_KEYS:
                return _no_store({"error": "Invalid relation."}, status.HTTP_400_BAD_REQUEST)

            user = get_object_or_404(User, pk=user_id) if user_id else request.user
            pref = get_or_create_preference(user)
            reasons: list[str] = []

            if channel == "email":
                policy = get_email_notification_policy()
                if not policy["enabled"]:
                    reasons.append("Глобальные email-уведомления отключены в God Mode.")
                if not policy["smtp_configured"]:
                    reasons.append("SMTP не включён или не настроен.")
                if not pref.email_enabled:
                    reasons.append("Пользователь отключил канал Email в своих настройках.")
                allow_immediate = policy["allow_immediate_delivery"]
                channel_cfg = normalize_channel_preferences(pref.email_preferences, "email", legacy_pref=pref)
            else:
                policy = get_telegram_policy()
                if not policy["enabled"]:
                    reasons.append("Telegram-интеграция выключена в God Mode.")
                if not policy["has_bot_token"]:
                    reasons.append("Токен Telegram-бота не задан.")
                has_link = UserTelegramLink.objects.filter(user=user, is_active=True).exists()
                if not has_link:
                    reasons.append("У пользователя нет активной привязки к Telegram-боту.")
                if not pref.telegram_enabled:
                    reasons.append("Пользователь отключил канал Telegram в своих настройках (выключен по умолчанию).")
                allow_immediate = policy["allow_immediate_delivery"]
                channel_cfg = normalize_channel_preferences(pref.telegram_preferences, "telegram")

            pref_deliver, deliver_after, mode = evaluate_channel_delivery(
                pref=pref,
                channel=channel,
                event_type=event_type,
                relation=relation,
                workspace_id=workspace_id,
                project_id=project_id,
                user_timezone=user.user_timezone,
                is_completed_state=is_completed_state,
                allow_immediate=allow_immediate,
            )
            if not pref_deliver and not reasons:
                reasons.append("Уведомление отфильтровано правилами пользователя (тип события, роль, тихие часы или мьют пространства/проекта).")

            will_deliver = pref_deliver and len(reasons) == 0
            if will_deliver:
                if deliver_after:
                    reasons.append(f"Уведомление будет отложено до окончания тихих часов: {deliver_after.isoformat()}.")
                else:
                    reasons.append(f"Уведомление будет доставлено в режиме '{mode}'.")

            return _no_store(
                {
                    "ok": True,
                    "action": "simulate_notification",
                    "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name},
                    "channel": channel,
                    "event_type": event_type,
                    "relation": relation,
                    "will_deliver": will_deliver,
                    "delivery_mode": mode,
                    "deliver_after": deliver_after.isoformat() if deliver_after else None,
                    "reasons": reasons,
                    "effective_channel_preferences": channel_cfg,
                }
            )

        return _no_store({"error": f"Unsupported action '{action}'."}, status.HTTP_400_BAD_REQUEST)


class PlaygroundAiEndpoint(BaseAPIView):
    """Interactive AI Playground: invoke any configured AIModel with prompt, images, and tools and inspect the full log."""

    permission_classes = [InstanceSuperAdminPermission]

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        if not _check_admin_action_rate_limit(request.user.id, "ai_playground", limit=15, window_seconds=60):
            return _no_store(
                {"error": "Too many AI playground requests. Please wait a minute."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )

        model_pk = request.data.get("model_id")
        if not model_pk:
            return _no_store({"error": "model_id (AIModel UUID) is required."}, status.HTTP_400_BAD_REQUEST)
        ai_model = get_object_or_404(AIModel.objects.select_related("api_key", "api_key__provider"), pk=model_pk)

        prompt = request.data.get("prompt")
        messages = request.data.get("messages")
        system_prompt = request.data.get("system_prompt")
        input_images = request.data.get("input_images")
        tools = request.data.get("tools")
        params = request.data.get("params") or {}
        operation_override = request.data.get("operation_override") or None
        simulate_tools = bool(request.data.get("simulate_tool_execution", False))

        if not prompt and not messages:
            return _no_store({"error": "prompt or messages is required."}, status.HTTP_400_BAD_REQUEST)
        if prompt is not None and len(str(prompt)) > 50_000:
            return _no_store({"error": "prompt must be 50,000 characters or fewer."}, status.HTTP_400_BAD_REQUEST)
        if system_prompt is not None and len(str(system_prompt)) > 20_000:
            return _no_store({"error": "system_prompt must be 20,000 characters or fewer."}, status.HTTP_400_BAD_REQUEST)
        if messages is not None and (not isinstance(messages, list) or len(messages) > 100):
            return _no_store({"error": "messages must be a list of at most 100 items."}, status.HTTP_400_BAD_REQUEST)
        if tools is not None and (not isinstance(tools, list) or len(tools) > 64):
            return _no_store({"error": "tools must be a JSON array of at most 64 items."}, status.HTTP_400_BAD_REQUEST)
        if not isinstance(params, dict) or len(params) > 30:
            return _no_store({"error": "params must be a JSON object with at most 30 keys."}, status.HTTP_400_BAD_REQUEST)
        valid_operations = {
            None,
            "chat",
            "image_generation",
            "embeddings",
            "rerank",
            "speech",
            "transcription",
            "video_generation",
            "anthropic_messages",
            "gemini_generate",
        }
        if operation_override not in valid_operations:
            return _no_store({"error": "Invalid operation_override."}, status.HTTP_400_BAD_REQUEST)

        # Validate numeric params up front so bad numbers return 400 instead of 500
        try:
            if params.get("temperature") is not None:
                temp = float(params["temperature"])
                if not (0.0 <= temp <= 2.0):
                    raise ValueError("temperature must be between 0 and 2.")
                params["temperature"] = temp
            if params.get("top_p") is not None:
                tp = float(params["top_p"])
                if not (0.0 <= tp <= 1.0):
                    raise ValueError("top_p must be between 0 and 1.")
                params["top_p"] = tp
            if params.get("max_tokens") is not None:
                mt = int(params["max_tokens"])
                if not (1 <= mt <= 65536):
                    raise ValueError("max_tokens must be between 1 and 65536.")
                params["max_tokens"] = mt
        except (TypeError, ValueError) as exc:
            return _no_store({"error": f"Invalid params: {exc}"}, status.HTTP_400_BAD_REQUEST)

        def _mock_tool_executor(tool_name: str, tool_args):
            return {
                "simulated": True,
                "tool": tool_name,
                "echo_arguments": tool_args,
                "timestamp": timezone.now().isoformat(),
            }

        log = execute_ai_request(
            ai_model,
            prompt=str(prompt) if prompt is not None else None,
            messages=messages if isinstance(messages, list) else None,
            system_prompt=str(system_prompt) if system_prompt else None,
            input_images=input_images if isinstance(input_images, list) else None,
            tools=tools,
            tool_executor=_mock_tool_executor if simulate_tools else None,
            params=params,
            caller="playground",
            user=request.user,
            operation_override=operation_override,
            timeout=60,
        )
        return _no_store({"log": serialize_request_log(log, include_details=True)})
