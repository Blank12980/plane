# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Opt-in verbose delivery logging for outbound SMTP emails and Telegram bot messages."""

# Python imports
from email.mime.base import MIMEBase
import logging
import re
from typing import Any

# Module imports
from plane.notifications.telegram_client import redact_telegram_secrets

logger = logging.getLogger("plane.worker")

MAX_SMTP_BODY_TEXT_CHARS = 65_536
MAX_SMTP_BODY_HTML_CHARS = 131_072
MAX_TELEGRAM_TEXT_CHARS = 16_384
MAX_ERROR_CHARS = 2_000

_URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^@\s/]+)@")
_SECRET_PAYLOAD_KEYS = frozenset(
    {
        "authorization",
        "bot_token",
        "token",
        "secret",
        "secret_token",
        "hmac_secret",
        "worker_hmac_secret",
        "worker_api_key",
        "password",
        "proxy_url",
        "x-gizmo-signature",
        "x-telegram-bot-api-secret-token",
    }
)


def is_smtp_verbose_logging_enabled() -> bool:
    """Return True when God Mode verbose SMTP logging is enabled (never raises)."""
    try:
        from plane.notifications.email_service import get_email_notification_policy

        return bool(get_email_notification_policy().get("verbose_logging_enabled", False))
    except Exception:
        return False


def is_telegram_verbose_logging_enabled() -> bool:
    """Return True when God Mode verbose Telegram logging is enabled (never raises)."""
    try:
        from plane.notifications.telegram_service import get_telegram_policy

        return bool(get_telegram_policy().get("verbose_logging_enabled", False))
    except Exception:
        return False


def scrub_smtp_error(error: Any, password: str | None = None) -> str:
    """Remove SMTP passwords and embedded URL credentials from error messages."""
    text = str(error or "")
    if password:
        text = text.replace(password, "[REDACTED]")
    text = _URL_CREDENTIALS_RE.sub(r"\1[REDACTED]@", text)
    return text[:MAX_ERROR_CHARS]


def infer_smtp_source(subject: str, explicit_source: str = "") -> str:
    """Resolve a normalized source label for an outbound SMTP message."""
    if explicit_source and str(explicit_source).strip():
        return str(explicit_source).strip().lower()[:32]
    low = (subject or "").lower()
    if "playground" in low:
        return "playground"
    if "test" in low or "тестов" in low:
        return "test"
    if any(
        marker in low
        for marker in (
            "magic",
            "verification",
            "verify",
            "password",
            "парол",
            "sign in",
            "код вход",
            "activat",
            "активац",
            "deactivat",
            "email update",
            "change email",
        )
    ):
        return "auth"
    if any(marker in low for marker in ("invited", "invitation", "приглаш")):
        return "invite"
    if any(marker in low for marker in ("export", "экспорт")):
        return "export"
    if "[gizmo]" in low or "уведомлен" in low or "activity" in low:
        return "notification"
    return "smtp"


def _normalize_email_list(values: Any) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    for item in values:
        cleaned = str(item or "").strip()
        if cleaned:
            result.append(cleaned)
    return result


def _extract_attachment_metadata(attachments: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not attachments:
        return items
    for attachment in attachments:
        if isinstance(attachment, tuple) and len(attachment) >= 2:
            filename = str(attachment[0] or "")[:255]
            content = attachment[1]
            raw_mime = attachment[2] if len(attachment) >= 3 and attachment[2] else "application/octet-stream"
            mimetype = str(raw_mime)[:128]
            if isinstance(content, bytes):
                size_bytes = len(content)
            elif isinstance(content, str):
                size_bytes = len(content.encode("utf-8", errors="ignore"))
            else:
                size_bytes = 0
            items.append(
                {
                    "filename": filename,
                    "content_type": mimetype,
                    "size_bytes": size_bytes,
                }
            )
        elif isinstance(attachment, MIMEBase):
            filename = str(attachment.get_filename() or "")[:255]
            mimetype = str(attachment.get_content_type() or "application/octet-stream")[:128]
            payload = attachment.get_payload(decode=True)
            size_bytes = len(payload) if isinstance(payload, (bytes, bytearray)) else 0
            items.append(
                {
                    "filename": filename,
                    "content_type": mimetype,
                    "size_bytes": size_bytes,
                }
            )
    return items


def extract_email_message_parts(message: Any) -> dict[str, Any]:
    """Extract safe, serializable fields and capped body text/HTML from a Django EmailMessage."""
    from_email = str(getattr(message, "from_email", "") or "")[:512]
    to_emails = _normalize_email_list(getattr(message, "to", None))
    cc_emails = _normalize_email_list(getattr(message, "cc", None))
    bcc_emails = _normalize_email_list(getattr(message, "bcc", None))
    reply_to = _normalize_email_list(getattr(message, "reply_to", None))
    subject = str(getattr(message, "subject", "") or "")[:998]

    raw_body = getattr(message, "body", "") or ""
    body_str = raw_body.decode("utf-8", errors="replace") if isinstance(raw_body, bytes) else str(raw_body)
    content_subtype = str(getattr(message, "content_subtype", "plain") or "plain").lower()

    body_text = ""
    body_html = ""
    if content_subtype == "html":
        body_html = body_str
    else:
        body_text = body_str

    alternatives = getattr(message, "alternatives", None) or []
    for alt in alternatives:
        alt_content = None
        alt_mimetype = ""
        if isinstance(alt, tuple) and len(alt) >= 2:
            alt_content, alt_mimetype = alt[0], str(alt[1] or "")
        elif hasattr(alt, "content") and hasattr(alt, "mimetype"):
            alt_content, alt_mimetype = alt.content, str(alt.mimetype or "")
        if alt_content is None:
            continue
        alt_str = alt_content.decode("utf-8", errors="replace") if isinstance(alt_content, bytes) else str(alt_content)
        mime_lower = alt_mimetype.lower()
        if "text/html" in mime_lower and not body_html:
            body_html = alt_str
        elif "text/plain" in mime_lower and not body_text:
            body_text = alt_str

    body_truncated = False
    if len(body_text) > MAX_SMTP_BODY_TEXT_CHARS:
        body_text = body_text[:MAX_SMTP_BODY_TEXT_CHARS]
        body_truncated = True
    if len(body_html) > MAX_SMTP_BODY_HTML_CHARS:
        body_html = body_html[:MAX_SMTP_BODY_HTML_CHARS]
        body_truncated = True

    explicit_source = str(getattr(message, "_gizmo_source", "") or "")
    source = infer_smtp_source(subject, explicit_source)
    attachments = _extract_attachment_metadata(getattr(message, "attachments", None))

    return {
        "from_email": from_email,
        "to_emails": to_emails,
        "cc_emails": cc_emails,
        "bcc_emails": bcc_emails,
        "reply_to": reply_to,
        "recipients_text": ", ".join([*to_emails, *cc_emails, *bcc_emails]),
        "subject": subject,
        "body_text": body_text,
        "body_html": body_html,
        "body_truncated": body_truncated,
        "attachments": attachments,
        "source": source,
    }


def record_smtp_delivery_log(
    *,
    message: Any,
    status: str,
    smtp_host: str = "",
    smtp_port: int | None = None,
    use_tls: bool = False,
    use_ssl: bool = False,
    error_message: str = "",
    password: str | None = None,
    duration_ms: int | None = None,
) -> None:
    """Persist an SmtpDeliveryLog row safely without ever breaking actual email delivery."""
    try:
        from plane.license.models import SmtpDeliveryLog

        parts = extract_email_message_parts(message)
        safe_error = scrub_smtp_error(error_message, password=password)
        SmtpDeliveryLog.objects.create(
            status=status,
            from_email=parts["from_email"],
            to_emails=parts["to_emails"],
            cc_emails=parts["cc_emails"],
            bcc_emails=parts["bcc_emails"],
            reply_to=parts["reply_to"],
            recipients_text=parts["recipients_text"],
            subject=parts["subject"],
            body_text=parts["body_text"],
            body_html=parts["body_html"],
            body_truncated=parts["body_truncated"],
            attachments=parts["attachments"],
            smtp_host=str(smtp_host or "")[:255],
            smtp_port=int(smtp_port) if smtp_port is not None else None,
            use_tls=bool(use_tls),
            use_ssl=bool(use_ssl),
            source=parts["source"],
            error_message=safe_error,
            duration_ms=max(0, int(duration_ms)) if duration_ms is not None else None,
        )
    except Exception as exc:
        logger.warning("Failed to persist SmtpDeliveryLog: %s", scrub_smtp_error(exc, password=password))


def format_worker_event_preview(payload: dict[str, Any]) -> str:
    """Build a readable plain-text preview for Cloudflare Worker outbound Telegram events."""
    lines: list[str] = []
    issue_key = payload.get("issue_key")
    title = payload.get("title")
    if issue_key and title:
        lines.append(f"{issue_key} — {title}")
    elif title:
        lines.append(str(title))
    elif issue_key:
        lines.append(str(issue_key))
    if payload.get("status"):
        lines.append(f"Статус: {payload['status']}")
    if payload.get("details"):
        lines.append(str(payload["details"]))
    if payload.get("issue_url"):
        lines.append(str(payload["issue_url"]))
    return "\n".join(lines).strip()


def _sanitize_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {}
    clean: dict[str, Any] = {}
    for key, value in payload.items():
        if str(key).lower() in _SECRET_PAYLOAD_KEYS:
            clean[str(key)] = "[REDACTED]"
        elif isinstance(value, str):
            clean[str(key)] = redact_telegram_secrets(value)
        elif isinstance(value, (int, float, bool)) or value is None:
            clean[str(key)] = value
        else:
            clean[str(key)] = redact_telegram_secrets(value)
    return clean


def record_telegram_delivery_log(
    *,
    status: str,
    chat_id: int,
    message_text: str,
    delivery_mode: str = "",
    bot_username: str = "",
    event_type: str = "",
    delivery_id: str = "",
    parse_mode: str = "",
    payload: dict[str, Any] | None = None,
    telegram_message_id: int | None = None,
    http_status: int | None = None,
    error_code: int | None = None,
    error_message: str = "",
    proxy_used: bool = False,
    duration_ms: int | None = None,
    recipient_hint: dict[str, Any] | None = None,
) -> None:
    """Persist a TelegramDeliveryLog row safely without ever breaking Telegram delivery."""
    try:
        from plane.db.models import UserTelegramLink
        from plane.license.models import TelegramDeliveryLog
        from plane.notifications.telegram_service import get_telegram_policy

        resolved_mode = delivery_mode
        resolved_bot = bot_username
        if not resolved_mode or not resolved_bot:
            try:
                policy = get_telegram_policy()
                resolved_mode = resolved_mode or str(policy.get("delivery_mode") or "")
                resolved_bot = resolved_bot or str(policy.get("bot_username") or "")
            except Exception:
                pass

        recipient_user_id = None
        recipient_email = ""
        recipient_username = ""
        recipient_display = ""

        if isinstance(recipient_hint, dict):
            recipient_user_id = recipient_hint.get("user_id") or None
            recipient_email = str(recipient_hint.get("email") or "")[:255]
            recipient_username = str(recipient_hint.get("username") or "").lstrip("@")[:255]
            recipient_display = str(recipient_hint.get("display") or "")[:255]
        else:
            link = (
                UserTelegramLink.objects.select_related("user")
                .filter(telegram_chat_id=int(chat_id))
                .first()
            )
            if link is not None:
                recipient_user_id = link.user_id
                recipient_email = str(link.user.email or "")[:255]
                recipient_username = str(link.telegram_username or "").lstrip("@")[:255]
                full_name = " ".join(filter(None, [link.first_name, link.last_name])).strip()
                recipient_display = str(link.user.display_name or full_name or link.user.email or "")[:255]

        safe_text = redact_telegram_secrets(message_text)[:MAX_TELEGRAM_TEXT_CHARS]
        safe_error = redact_telegram_secrets(error_message)[:MAX_ERROR_CHARS]
        safe_payload = _sanitize_payload(payload)

        TelegramDeliveryLog.objects.create(
            status=str(status)[:16],
            delivery_mode=str(resolved_mode or "")[:24],
            bot_username=str(resolved_bot or "").lstrip("@")[:128],
            chat_id=int(chat_id),
            recipient_user_id=recipient_user_id,
            recipient_email=recipient_email,
            recipient_username=recipient_username,
            recipient_display=recipient_display,
            event_type=str(event_type or "")[:64],
            delivery_id=str(delivery_id or "")[:128],
            parse_mode=str(parse_mode or "")[:32],
            message_text=safe_text,
            payload=safe_payload,
            telegram_message_id=int(telegram_message_id) if telegram_message_id is not None else None,
            http_status=int(http_status) if http_status is not None else None,
            error_code=int(error_code) if error_code is not None else None,
            error_message=safe_error,
            proxy_used=bool(proxy_used),
            duration_ms=max(0, int(duration_ms)) if duration_ms is not None else None,
        )
    except Exception as exc:
        logger.warning("Failed to persist TelegramDeliveryLog: %s", redact_telegram_secrets(exc))
