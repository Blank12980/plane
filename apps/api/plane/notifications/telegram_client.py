# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Minimal, hardened Telegram Bot API HTTP client.

- Always pins requests to https://api.telegram.org (never configurable to arbitrary hosts).
- Never follows redirects (prevents leaking bot token in URL across redirects).
- Redacts bot tokens from all exception messages and error descriptions.
"""

# Python imports
import re
from typing import Any

# Third party imports
import requests

TELEGRAM_API_BASE_URL = "https://api.telegram.org"
BOT_TOKEN_PATTERN = re.compile(r"^\d{5,20}:[A-Za-z0-9_-]{20,128}$")
BOT_TOKEN_IN_URL_PATTERN = re.compile(r"bot\d+:[A-Za-z0-9_-]+")
DEFAULT_TIMEOUT_SECONDS = 15
MAX_MESSAGE_LENGTH = 4096


def redact_bot_token(text: Any) -> str:
    """Strip Telegram bot tokens from URLs or error strings before logging or returning to callers."""
    return BOT_TOKEN_IN_URL_PATTERN.sub("bot[REDACTED]", str(text or ""))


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
    """Sanitized error from Telegram Bot API (never contains the bot token)."""

    def __init__(
        self,
        description: str,
        *,
        status_code: int = 0,
        error_code: int | None = None,
        retry_after: int | None = None,
    ):
        safe_desc = redact_bot_token(description)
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

    def __init__(self, bot_token: str, *, timeout: int = DEFAULT_TIMEOUT_SECONDS):
        token = (bot_token or "").strip()
        if not is_valid_bot_token_format(token):
            raise TelegramAPIError("Invalid Telegram bot token format.", status_code=400)
        self._token = token
        self._timeout = timeout

    def _call(self, method: str, payload: dict | None = None, *, timeout: int | None = None) -> Any:
        url = f"{TELEGRAM_API_BASE_URL}/bot{self._token}/{method}"
        try:
            response = requests.post(
                url,
                json=payload or {},
                timeout=timeout or self._timeout,
                allow_redirects=False,
            )
        except requests.Timeout as exc:
            raise TelegramAPIError("Telegram API request timed out.", status_code=504) from exc
        except requests.RequestException as exc:
            raise TelegramAPIError(f"Telegram API network error: {redact_bot_token(exc)}", status_code=502) from exc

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
        result = self._call("sendMessage", payload)
        return result if isinstance(result, dict) else {}
