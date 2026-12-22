# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Minimal, hardened Telegram Bot API HTTP client.

- Always pins requests to https://api.telegram.org (never configurable to arbitrary hosts).
- Never follows redirects (prevents leaking bot token in URL across redirects).
- Supports an optional per-client HTTPS/HTTP/SOCKS5 proxy used strictly for api.telegram.org.
- Redacts bot tokens and proxy credentials from all exception messages and error descriptions.
"""

# Python imports
import ipaddress
import re
import time
from typing import Any
from urllib.parse import urlparse

# Third party imports
import requests

TELEGRAM_API_BASE_URL = "https://api.telegram.org"
BOT_TOKEN_PATTERN = re.compile(r"^\d{5,20}:[A-Za-z0-9_-]{20,128}$")
BOT_TOKEN_IN_URL_PATTERN = re.compile(r"bot\d+:[A-Za-z0-9_-]+")
URL_CREDENTIALS_PATTERN = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^@\s/]+)@")
ALLOWED_PROXY_SCHEMES = ("https", "http", "socks5", "socks5h")
PROXY_URL_MAX_LENGTH = 512
BLOCKED_PROXY_HOSTNAMES = frozenset({"metadata.google.internal", "metadata", "instance-data"})
BLOCKED_PROXY_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
DEFAULT_TIMEOUT_SECONDS = 15
MAX_MESSAGE_LENGTH = 4096


def redact_bot_token(text: Any) -> str:
    """Strip Telegram bot tokens from URLs or error strings before logging or returning to callers."""
    return BOT_TOKEN_IN_URL_PATTERN.sub("bot[REDACTED]", str(text or ""))


def redact_proxy_credentials(text: Any) -> str:
    """Strip embedded proxy credentials (user:pass@) from URLs or error strings."""
    return URL_CREDENTIALS_PATTERN.sub(r"\1[REDACTED]@", str(text or ""))


def redact_telegram_secrets(text: Any) -> str:
    """Redact both Telegram bot tokens and proxy URL credentials from error strings."""
    return redact_proxy_credentials(redact_bot_token(text))


def validate_proxy_url(proxy_url: str) -> str:
    """Validate and normalize an optional HTTPS/HTTP/SOCKS5 proxy URL for Telegram Bot API."""
    if not isinstance(proxy_url, str):
        raise ValueError("Proxy URL must be a string.")
    cleaned = proxy_url.strip()
    if not cleaned:
        raise ValueError("Proxy URL is required.")
    if len(cleaned) > PROXY_URL_MAX_LENGTH:
        raise ValueError(f"Proxy URL must be {PROXY_URL_MAX_LENGTH} characters or fewer.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError("Proxy URL must not contain whitespace or control characters.")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_PROXY_SCHEMES:
        raise ValueError("Proxy URL must use https://, http://, socks5://, or socks5h://.")
    if parsed.params or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Proxy URL must not contain a path, query parameters, or fragment.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("Proxy URL must include a valid hostname.")
    if (
        hostname in BLOCKED_PROXY_HOSTNAMES
        or hostname.endswith(".metadata.google.internal")
        or hostname.endswith(".internal.metadata")
    ):
        raise ValueError("Metadata hostnames are not allowed for proxy.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in proxy URL.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Port in proxy URL must be between 1 and 65535.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        candidates = [ip_literal]
        if isinstance(ip_literal, ipaddress.IPv6Address) and ip_literal.ipv4_mapped is not None:
            candidates.append(ip_literal.ipv4_mapped)
        for candidate in candidates:
            if candidate.is_unspecified or candidate.is_multicast or any(
                candidate in net for net in BLOCKED_PROXY_NETWORKS
            ):
                raise ValueError(
                    "Link-local, metadata, multicast, or unspecified IP addresses are not allowed for proxy."
                )

    normalized = scheme + cleaned[len(parsed.scheme) :]
    if parsed.path == "/" and normalized.endswith("/"):
        normalized = normalized[:-1]
    return normalized


def mask_proxy_url(proxy_url: str | None) -> str:
    """Return a masked display proxy URL (hiding username/password while keeping scheme/host/port)."""
    if not proxy_url or not isinstance(proxy_url, str) or not proxy_url.strip():
        return ""
    try:
        parsed = urlparse(proxy_url.strip())
        hostname = (parsed.hostname or "").strip()
        port = parsed.port
    except ValueError:
        return "••••••••"
    if not parsed.scheme or not hostname:
        return "••••••••"
    scheme = parsed.scheme.lower()
    host_display = f"[{hostname}]" if ":" in hostname else hostname
    port_suffix = f":{port}" if port is not None else ""
    if parsed.username is not None or parsed.password is not None:
        return f"{scheme}://••••••@{host_display}{port_suffix}"
    return f"{scheme}://{host_display}{port_suffix}"


def _to_requests_proxy_url(proxy_url: str) -> str:
    """Force remote DNS resolution (socks5h://) for SOCKS5 proxies."""
    if proxy_url.lower().startswith("socks5://"):
        return "socks5h://" + proxy_url[len("socks5://") :]
    return proxy_url


def is_valid_bot_token_format(token: str | None) -> bool:
    return isinstance(token, str) and bool(BOT_TOKEN_PATTERN.match(token.strip()))


def mask_bot_token(token: str | None) -> str:
    """Return a non-sensitive masked display token like `123456:••••••ABCD`."""
    if not token:
        return ""
    token = token.strip()
    if ":" not in token:
        return "••••••••"
    bot_id, secret = token.split(":", 1)
    suffix = secret[-4:] if len(secret) >= 4 else ""
    return f"{bot_id}:••••••{suffix}"


class TelegramAPIError(Exception):
    """Sanitized error from Telegram Bot API (never contains the bot token or proxy credentials)."""

    def __init__(
        self,
        description: str,
        *,
        status_code: int = 0,
        error_code: int | None = None,
        retry_after: int | None = None,
    ):
        safe_desc = redact_telegram_secrets(description)
        super().__init__(safe_desc)
        self.description = safe_desc
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after = retry_after

    @property
    def is_blocked_or_unreachable_chat(self) -> bool:
        """True when Telegram reports the user blocked the bot, deactivated account, or chat not found."""
        if self.error_code == 403:
            return True
        lower = self.description.lower()
        return any(
            marker in lower
            for marker in (
                "bot was blocked by the user",
                "user is deactivated",
                "chat not found",
                "bot can't initiate conversation",
            )
        )


class TelegramBotClient:
    """Thin HTTPS client for Telegram Bot API methods used by Gizmo."""

    def __init__(self, bot_token: str, *, timeout: int = DEFAULT_TIMEOUT_SECONDS, proxy_url: str | None = None):
        token = (bot_token or "").strip()
        if not is_valid_bot_token_format(token):
            raise TelegramAPIError("Invalid Telegram bot token format.", status_code=400)
        cleaned_proxy: str | None = None
        if proxy_url and str(proxy_url).strip():
            try:
                cleaned_proxy = validate_proxy_url(str(proxy_url))
            except ValueError as exc:
                raise TelegramAPIError(f"Invalid Telegram proxy URL: {exc}", status_code=400) from exc
        self._token = token
        self._timeout = timeout
        self._proxy_url = cleaned_proxy

    @property
    def uses_proxy(self) -> bool:
        return bool(self._proxy_url)

    def _call(self, method: str, payload: dict | None = None, *, timeout: int | None = None) -> Any:
        url = f"{TELEGRAM_API_BASE_URL}/bot{self._token}/{method}"
        proxies = {"https": _to_requests_proxy_url(self._proxy_url)} if self._proxy_url else None
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(
                    url,
                    json=payload or {},
                    timeout=timeout or self._timeout,
                    allow_redirects=False,
                    proxies=proxies,
                )
        except requests.exceptions.InvalidSchema as exc:
            if "socks" in str(exc).lower():
                raise TelegramAPIError(
                    "SOCKS5 proxy support requires the PySocks package.",
                    status_code=500,
                ) from exc
            raise TelegramAPIError(
                f"Telegram API proxy schema error: {redact_telegram_secrets(exc)}",
                status_code=400,
            ) from exc
        except requests.exceptions.ProxyError as exc:
            raise TelegramAPIError(
                f"Telegram API proxy error: {redact_telegram_secrets(exc)}",
                status_code=502,
            ) from exc
        except requests.Timeout as exc:
            raise TelegramAPIError("Telegram API request timed out.", status_code=504) from exc
        except requests.RequestException as exc:
            raise TelegramAPIError(
                f"Telegram API network error: {redact_telegram_secrets(exc)}",
                status_code=502,
            ) from exc

        if 300 <= response.status_code < 400:
            raise TelegramAPIError("Unexpected redirect from Telegram API.", status_code=502)

        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramAPIError(
                f"Invalid JSON response from Telegram API (HTTP {response.status_code}).",
                status_code=response.status_code,
            ) from exc

        if not response.ok or not data.get("ok"):
            params = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}
            retry_after = params.get("retry_after")
            try:
                retry_after = int(retry_after) if retry_after is not None else None
            except (TypeError, ValueError):
                retry_after = None
            raise TelegramAPIError(
                data.get("description") or f"Telegram API error (HTTP {response.status_code})",
                status_code=response.status_code,
                error_code=data.get("error_code"),
                retry_after=retry_after,
            )
        return data.get("result")

    def get_me(self) -> dict:
        result = self._call("getMe")
        return result if isinstance(result, dict) else {}

    def get_webhook_info(self) -> dict:
        result = self._call("getWebhookInfo")
        return result if isinstance(result, dict) else {}

    def set_webhook(
        self,
        *,
        url: str,
        secret_token: str,
        allowed_updates: list[str] | None = None,
        drop_pending_updates: bool = False,
    ) -> bool:
        payload = {
            "url": url,
            "secret_token": secret_token,
            "allowed_updates": allowed_updates or ["message"],
            "drop_pending_updates": drop_pending_updates,
        }
        return bool(self._call("setWebhook", payload))

    def delete_webhook(self, *, drop_pending_updates: bool = False) -> bool:
        return bool(self._call("deleteWebhook", {"drop_pending_updates": drop_pending_updates}))

    def get_updates(self, *, offset: int = 0, timeout: int = 0, limit: int = 50) -> list[dict]:
        payload = {
            "offset": max(0, int(offset)),
            "timeout": max(0, min(int(timeout), 30)),
            "limit": max(1, min(int(limit), 100)),
            "allowed_updates": ["message"],
        }
        result = self._call("getUpdates", payload, timeout=max(self._timeout, payload["timeout"] + 10))
        return result if isinstance(result, list) else []

    def send_message(
        self,
        *,
        chat_id: int,
        text: str,
        parse_mode: str = "HTML",
        disable_web_page_preview: bool = True,
        event_type: str = "",
        recipient_hint: dict[str, Any] | None = None,
    ) -> dict:
        payload: dict[str, Any] = {
            "chat_id": int(chat_id),
            "text": text,
            "disable_web_page_preview": disable_web_page_preview,
        }
        if len(text) > MAX_MESSAGE_LENGTH:
            # Never slice HTML mid-tag (causes Telegram 400 parse error); strip tags & send plain text
            plain = re.sub(r"<[^>]+>", "", text)
            payload["text"] = plain[: MAX_MESSAGE_LENGTH - 3] + "..."
        else:
            payload["parse_mode"] = parse_mode

        start = time.monotonic()
        try:
            result = self._call("sendMessage", payload)
        except TelegramAPIError as exc:
            duration_ms = max(0, int(round((time.monotonic() - start) * 1000)))
            from plane.notifications.delivery_logging import (
                is_telegram_verbose_logging_enabled,
                record_telegram_delivery_log,
            )

            if is_telegram_verbose_logging_enabled():
                record_telegram_delivery_log(
                    status="failed",
                    chat_id=int(chat_id),
                    message_text=str(payload["text"]),
                    event_type=event_type,
                    parse_mode=str(payload.get("parse_mode") or ""),
                    payload={
                        "chat_id": int(chat_id),
                        "parse_mode": payload.get("parse_mode") or "",
                        "disable_web_page_preview": bool(disable_web_page_preview),
                    },
                    http_status=exc.status_code or None,
                    error_code=exc.error_code,
                    error_message=exc.description,
                    proxy_used=self.uses_proxy,
                    duration_ms=duration_ms,
                    recipient_hint=recipient_hint,
                )
            raise

        duration_ms = max(0, int(round((time.monotonic() - start) * 1000)))
        result_dict = result if isinstance(result, dict) else {}
        from plane.notifications.delivery_logging import (
            is_telegram_verbose_logging_enabled,
            record_telegram_delivery_log,
        )

        if is_telegram_verbose_logging_enabled():
            record_telegram_delivery_log(
                status="sent",
                chat_id=int(chat_id),
                message_text=str(payload["text"]),
                event_type=event_type,
                parse_mode=str(payload.get("parse_mode") or ""),
                payload={
                    "chat_id": int(chat_id),
                    "parse_mode": payload.get("parse_mode") or "",
                    "disable_web_page_preview": bool(disable_web_page_preview),
                },
                telegram_message_id=result_dict.get("message_id"),
                http_status=200,
                proxy_used=self.uses_proxy,
                duration_ms=duration_ms,
                recipient_hint=recipient_hint,
            )
        return result_dict
