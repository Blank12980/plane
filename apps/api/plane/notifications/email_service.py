# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""SMTP configuration checks, email notification policy, rate limiting, and safe rendering."""

# Python imports
from email.utils import parseaddr
import html
import ipaddress
import logging
import os
import re
import socket

# Django imports
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import EmailMultiAlternatives, get_connection
from django.core.validators import validate_email

# Module imports
from plane.license.models import EmailNotificationSettings
from plane.license.utils.instance_value import get_configuration_value, get_email_configuration
from plane.settings.redis import redis_instance
from plane.utils.email import generate_plain_text_from_html

logger = logging.getLogger("plane.worker")

EMAIL_NOTIF_POLICY_CACHE_KEY = "notifications:email:policy:v1"
EMAIL_NOTIF_POLICY_CACHE_SECONDS = 10
CONTROL_CHAR_RE = re.compile(r"[\x00-\x1F\x7F-\x9F]")
# Cloud metadata / link-local / CGNAT metadata ranges that an SMTP host should NEVER target.
BLOCKED_SMTP_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)


def sanitize_header_value(value: str | None) -> str:
    """Strip CR/LF and ASCII control characters to prevent SMTP header injection."""
    if not value:
        return ""
    return CONTROL_CHAR_RE.sub("", str(value)).strip()


def parse_smtp_port(raw_port) -> int | None:
    try:
        port = int(str(raw_port).strip())
    except (TypeError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def validate_email_from_address(value: str | None) -> str:
    """Validate `EMAIL_FROM` in either `addr@domain` or `Display Name <addr@domain>` form."""
    cleaned = sanitize_header_value(value)
    if not cleaned:
        return ""
    _display, addr = parseaddr(cleaned)
    if not addr:
        raise ValueError("Invalid sender email address.")
    try:
        validate_email(addr)
    except DjangoValidationError as exc:
        raise ValueError("Invalid sender email address.") from exc
    return cleaned


def validate_smtp_host(host: str | None) -> str:
    """Validate SMTP host against cloud metadata, loopback, and unspecified addresses."""
    cleaned = sanitize_header_value(host)
    if not cleaned:
        raise ValueError("SMTP host is required.")
    if any(ch in cleaned for ch in (" ", "/", "@", "?")):
        raise ValueError("Invalid SMTP hostname.")

    lower = cleaned.lower()
    allow_loopback = os.environ.get("SMTP_ALLOW_LOOPBACK", "0") == "1"
    block_private = os.environ.get("SMTP_BLOCK_PRIVATE_HOSTS", "0") == "1"

    if not allow_loopback and lower in ("localhost", "localhost.localdomain", "127.0.0.1", "::1", "0.0.0.0"):
        raise ValueError("SMTP host cannot target loopback addresses.")

    try:
        addr_infos = socket.getaddrinfo(cleaned, None)
    except socket.gaierror:
        # Allow saving a hostname even if DNS is temporarily unavailable, unless it's a literal blocked IP
        try:
            ip = ipaddress.ip_address(cleaned)
        except ValueError:
            return cleaned
        addr_infos = [(None, None, None, None, (str(ip), 0))]

    for info in addr_infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if ip.is_unspecified or ip.is_multicast:
            raise ValueError("SMTP host resolves to an invalid address.")
        if any(ip in net for net in BLOCKED_SMTP_NETWORKS):
            raise ValueError("SMTP host cannot target link-local or cloud metadata addresses.")
        if not allow_loopback and ip.is_loopback:
            raise ValueError("SMTP host cannot target loopback addresses.")
        if block_private and not ip.is_global:
            raise ValueError("SMTP host must resolve to a public IP address.")

    return cleaned


def check_test_email_rate_limit(user_id, limit: int = 5, window_seconds: int = 600) -> bool:
    """Rate limit test-email triggers to prevent unthrottled relay/port-scanning."""
    try:
        ri = redis_instance()
        key = f"notif:smtp:test_rl:{user_id}"
        count = ri.incr(key)
        if count == 1:
            ri.expire(key, window_seconds)
        return count <= limit
    except Exception:
        return True


def get_smtp_status() -> dict:
    """Return safe, non-secret SMTP configuration state."""
    (enable_smtp,) = get_configuration_value(
        [{"key": "ENABLE_SMTP", "default": os.environ.get("ENABLE_SMTP", "0")}]
    )
    (
        email_host,
        email_host_user,
        email_host_password,
        email_port,
        email_use_tls,
        email_use_ssl,
        email_from,
    ) = get_email_configuration()

    parsed_port = parse_smtp_port(email_port)
    smtp_enabled = str(enable_smtp) == "1"
    smtp_configured = bool(smtp_enabled and (email_host or "").strip() and parsed_port is not None)
    return {
        "enable_smtp": smtp_enabled,
        "smtp_configured": smtp_configured,
        "email_host": (email_host or "").strip(),
        "email_port": parsed_port or 587,
        "email_host_user": email_host_user or "",
        "has_password": bool(email_host_password),
        "email_use_tls": str(email_use_tls) == "1",
        "email_use_ssl": str(email_use_ssl) == "1",
        "email_from": (email_from or "").strip(),
    }


def get_email_notification_policy() -> dict:
    """Cached instance-wide email notification policy combined with SMTP readiness."""
    try:
        cached = cache.get(EMAIL_NOTIF_POLICY_CACHE_KEY)
    except Exception:
        cached = None
    if cached is not None:
        return cached

    smtp = get_smtp_status()
    row = EmailNotificationSettings.load()
    policy = {
        "enabled": bool(row.enabled),
        "default_user_enabled": bool(row.default_user_enabled),
        "allow_immediate_delivery": bool(row.allow_immediate_delivery),
        "batch_interval_minutes": int(row.batch_interval_minutes),
        "include_comment_body": bool(row.include_comment_body),
        "rate_limit_per_user_per_hour": int(row.rate_limit_per_user_per_hour),
        "verbose_logging_enabled": bool(row.verbose_logging_enabled),
        "smtp_enabled": smtp["enable_smtp"],
        "smtp_configured": smtp["smtp_configured"],
        "email_from": smtp["email_from"],
        "active": bool(row.enabled and smtp["smtp_configured"]),
    }
    try:
        cache.set(EMAIL_NOTIF_POLICY_CACHE_KEY, policy, EMAIL_NOTIF_POLICY_CACHE_SECONDS)
    except Exception:
        pass
    return policy


def invalidate_email_notification_policy():
    try:
        cache.delete(EMAIL_NOTIF_POLICY_CACHE_KEY)
    except Exception:
        pass


def resolve_base_url(issue_id=None) -> str:
    """Resolve public base URL for links inside notification emails (never drops emails on Redis TTL expiry)."""
    if issue_id:
        try:
            ri = redis_instance()
            cached = ri.get(str(issue_id))
            if cached:
                decoded = cached.decode("utf-8") if isinstance(cached, bytes) else str(cached)
                if decoded.strip():
                    return decoded.strip().rstrip("/")
        except Exception:
            pass

    for candidate in (
        getattr(settings, "APP_BASE_URL", None),
        getattr(settings, "WEB_URL", None),
        os.environ.get("APP_BASE_URL"),
        os.environ.get("WEB_URL"),
    ):
        if candidate and str(candidate).strip():
            return str(candidate).strip().rstrip("/")
    return ""


def check_email_rate_limit(user_id, limit_per_hour: int) -> bool:
    """Return True if sending another email to `user_id` is within hourly limit (fails open if Redis is down)."""
    if not limit_per_hour or limit_per_hour <= 0:
        return True
    try:
        ri = redis_instance()
        key = f"notif:email:rl:{user_id}"
        count = ri.incr(key)
        if count == 1:
            ri.expire(key, 3600)
        return count <= limit_per_hour
    except Exception:
        return True


def build_smtp_connection(timeout: int = 30):
    """Build a Django email connection from validated SMTP settings, or return (None, None) if not configured."""
    (enable_smtp,) = get_configuration_value(
        [{"key": "ENABLE_SMTP", "default": os.environ.get("ENABLE_SMTP", "0")}]
    )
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
    if str(enable_smtp) != "1" or not (email_host or "").strip() or port is None:
        return None, None

    try:
        safe_host = validate_smtp_host(email_host)
    except ValueError:
        logger.warning("Blocked SMTP connection to disallowed host.")
        return None, None

    use_ssl = str(email_use_ssl) == "1"
    use_tls = str(email_use_tls) == "1" and not use_ssl

    connection = get_connection(
        host=safe_host,
        port=port,
        username=email_host_user or None,
        password=email_host_password or None,
        use_tls=use_tls,
        use_ssl=use_ssl,
        timeout=timeout,
    )
    return connection, sanitize_header_value(email_from) or "Team Gizmo <no-reply@localhost>"


def send_time_budget_email(
    *,
    receiver_email: str,
    title: str,
    data: dict,
    workspace_slug: str,
    project_id: str,
    project_name: str,
    base_url: str,
) -> bool:
    """Send an email notification for a project/module time budget alert."""
    connection, from_email = build_smtp_connection()
    if connection is None:
        return False

    tb = (data or {}).get("time_budget") or {}
    limit_min = tb.get("limit_minutes") or 0
    total_min = tb.get("total_minutes") or 0
    month = tb.get("month") or ""
    limit_h = f"{limit_min / 60:.1f}".rstrip("0").rstrip(".")
    total_h = f"{total_min / 60:.1f}".rstrip("0").rstrip(".")

    project_url = f"{base_url}/{workspace_slug}/projects/{project_id}/issues/" if base_url else ""
    prefs_url = f"{base_url}/settings/profile/notifications" if base_url else ""

    safe_title = html.escape(title)
    safe_project = html.escape(project_name)
    safe_month = html.escape(str(month))

    html_parts = [
        "<html><body style='font-family: -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif; color: #1f2937;'>",
        f"<h2 style='margin:0 0 12px 0;'>{safe_title}</h2>",
        f"<p><strong>Проект:</strong> {safe_project}</p>",
        f"<p><strong>Месяц:</strong> {safe_month}</p>",
        f"<p><strong>Списано времени:</strong> {html.escape(total_h)} ч. из {html.escape(limit_h)} ч.</p>",
    ]
    if project_url:
        html_parts.append(
            f"<p><a href='{html.escape(project_url)}' style='color:#2563eb;'>Открыть проект в Gizmo</a></p>"
        )
    if prefs_url:
        html_parts.append(
            f"<hr style='border:none;border-top:1px solid #e5e7eb;margin:20px 0;'/>"
            f"<p style='font-size:12px;color:#6b7280;'><a href='{html.escape(prefs_url)}'>Настроить уведомления</a></p>"
        )
    html_parts.append("</body></html>")
    html_content = "".join(html_parts)
    text_content = generate_plain_text_from_html(html_content)

    msg = EmailMultiAlternatives(
        subject=sanitize_header_value(f"[Gizmo] {title}"),
        body=text_content,
        from_email=from_email,
        to=[receiver_email],
        connection=connection,
    )
    msg._gizmo_source = "notification"
    msg.attach_alternative(html_content, "text/html")
    msg.send(fail_silently=False)
    return True
