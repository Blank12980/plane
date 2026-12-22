# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Signed HTTPS client for communicating with the Gizmo × Telegram Cloudflare Worker."""

# Python imports
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import time
from typing import Any
from urllib.parse import urlparse

# Third party imports
import requests

# Module imports
from plane.notifications.telegram_client import (
    BLOCKED_PROXY_HOSTNAMES,
    BLOCKED_PROXY_NETWORKS,
    TelegramAPIError,
)

WORKER_URL_MAX_LENGTH = 500
DEFAULT_WORKER_TIMEOUT_SECONDS = 20


def validate_worker_url(url: str) -> str:
    """Validate and normalize the Cloudflare Worker base URL (HTTPS, public, no path/query/credentials)."""
    if not isinstance(url, str):
        raise ValueError("Worker URL must be a string.")
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Worker URL is required.")
    if len(cleaned) > WORKER_URL_MAX_LENGTH:
        raise ValueError(f"Worker URL must be {WORKER_URL_MAX_LENGTH} characters or fewer.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError("Worker URL must not contain whitespace or control characters.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("Worker URL must use https://.")
    if parsed.username or parsed.password:
        raise ValueError("Worker URL must not include credentials.")
    if parsed.params or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Worker URL must be an origin without path, query parameters, or fragment.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("Worker URL must include a valid hostname.")
    if (
        hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
        or hostname in BLOCKED_PROXY_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or hostname.endswith(".localhost")
    ):
        raise ValueError("Worker URL cannot point to localhost or internal hostnames.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        candidates = [ip_literal]
        if isinstance(ip_literal, ipaddress.IPv6Address) and ip_literal.ipv4_mapped is not None:
            candidates.append(ip_literal.ipv4_mapped)
        for candidate in candidates:
            if (
                candidate.is_private
                or candidate.is_loopback
                or candidate.is_link_local
                or candidate.is_reserved
                or candidate.is_multicast
                or candidate.is_unspecified
                or any(candidate in net for net in BLOCKED_PROXY_NETWORKS)
            ):
                raise ValueError("Worker URL must use a public IP address or domain.")

    return cleaned.rstrip("/")


def mask_secret_hint(secret: str | None) -> str:
    """Return a non-sensitive masked display hint showing only the last 4 characters."""
    if not secret:
        return ""
    cleaned = secret.strip()
    if len(cleaned) <= 8:
        return "••••••••"
    return f"••••••{cleaned[-4:]}"


def sign_worker_request(secret: str, raw_body: bytes, timestamp: int | None = None) -> tuple[str, str]:
    """Compute (X-Gizmo-Timestamp, X-Gizmo-Signature) over ASCII(ts) || '.' || raw_body."""
    ts = str(int(time.time() if timestamp is None else timestamp))
    mac = hmac.new(
        secret.encode("utf-8"),
        ts.encode("ascii") + b"." + raw_body,
        hashlib.sha256,
    ).hexdigest()
    return ts, f"v1={mac}"


@dataclass(frozen=True)
class WorkerDeliveryResult:
    outcome: str  # "sent" | "retry" | "dead" | "auth_error"
    status_code: int
    retry_after: int | None = None
    error: str = ""


class CloudflareWorkerClient:
    """HTTPS + HMAC client for sending Outbox events and health/verify checks to the Worker."""

    def __init__(self, worker_url: str, hmac_secret: str, *, timeout: int = DEFAULT_WORKER_TIMEOUT_SECONDS):
        self._base_url = validate_worker_url(worker_url)
        cleaned_secret = (hmac_secret or "").strip()
        if not cleaned_secret:
            raise ValueError("Worker HMAC secret is required.")
        self._hmac_secret = cleaned_secret
        self._timeout = timeout

    @staticmethod
    def _parse_retry_after(header_value: str | None) -> int | None:
        if not header_value:
            return None
        try:
            parsed = int(str(header_value).strip())
            return parsed if parsed > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _is_json_response(response: requests.Response) -> bool:
        ctype = (response.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        return ctype == "application/json"

    def send_event(
        self,
        *,
        delivery_id: str,
        event_type: str,
        chat_id: int,
        issue_key: str | None = None,
        title: str | None = None,
        status: str | None = None,
        details: str | None = None,
        issue_url: str | None = None,
        recipient_hint: dict[str, Any] | None = None,
    ) -> WorkerDeliveryResult:
        payload: dict[str, Any] = {
            "delivery_id": str(delivery_id),
            "type": event_type,
            "chat_id": int(chat_id),
        }
        if issue_key:
            payload["issue_key"] = str(issue_key)[:32]
        if title:
            payload["title"] = str(title)[:160]
        if status:
            payload["status"] = str(status)[:60]
        if details:
            payload["details"] = str(details)[:1200]
        if issue_url:
            payload["issue_url"] = str(issue_url)[:500]

        raw_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ts, sig = sign_worker_request(self._hmac_secret, raw_body)
        start = time.monotonic()

        def _finalize(result: WorkerDeliveryResult) -> WorkerDeliveryResult:
            duration_ms = max(0, int(round((time.monotonic() - start) * 1000)))
            from plane.notifications.delivery_logging import (
                format_worker_event_preview,
                is_telegram_verbose_logging_enabled,
                record_telegram_delivery_log,
            )

            if is_telegram_verbose_logging_enabled():
                record_telegram_delivery_log(
                    status=result.outcome,
                    delivery_mode="cloudflare_worker",
                    chat_id=int(chat_id),
                    message_text=format_worker_event_preview(payload),
                    event_type=event_type,
                    delivery_id=str(delivery_id),
                    payload=payload,
                    http_status=result.status_code,
                    error_message=result.error,
                    proxy_used=False,
                    duration_ms=duration_ms,
                    recipient_hint=recipient_hint,
                )
            return result

        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(
                    f"{self._base_url}/webhooks/tracker",
                    data=raw_body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Gizmo-Timestamp": ts,
                        "X-Gizmo-Signature": sig,
                    },
                    timeout=self._timeout,
                    allow_redirects=False,
                )
        except requests.Timeout:
            return _finalize(
                WorkerDeliveryResult(outcome="retry", status_code=504, error="Worker request timed out.")
            )
        except requests.RequestException as exc:
            return _finalize(
                WorkerDeliveryResult(
                    outcome="retry",
                    status_code=502,
                    error=f"Worker network error: {type(exc).__name__}",
                )
            )

        code = response.status_code
        retry_after = self._parse_retry_after(response.headers.get("Retry-After"))
        is_json = self._is_json_response(response)
        body_json = None
        if is_json:
            try:
                body_json = response.json()
            except ValueError:
                body_json = None

        if code == 200:
            if isinstance(body_json, dict) and body_json.get("status") == "sent":
                return _finalize(WorkerDeliveryResult(outcome="sent", status_code=200))
            return _finalize(
                WorkerDeliveryResult(
                    outcome="retry",
                    status_code=200,
                    error="Unexpected 200 response from Worker (missing JSON status=sent).",
                )
            )

        if code in (401, 403):
            return _finalize(
                WorkerDeliveryResult(
                    outcome="auth_error",
                    status_code=code,
                    error=f"Worker rejected HMAC signature (HTTP {code}). Check secret and clock sync.",
                )
            )

        if code in (400, 413, 422):
            status_val = body_json.get("status") if isinstance(body_json, dict) else ""
            err_msg = f"Worker permanent failure (HTTP {code}" + (f", status={status_val})" if status_val else ")")
            return _finalize(WorkerDeliveryResult(outcome="dead", status_code=code, error=err_msg))

        if code == 429:
            return _finalize(
                WorkerDeliveryResult(
                    outcome="retry",
                    status_code=429,
                    retry_after=retry_after,
                    error="Rate limited by Worker/Telegram (HTTP 429).",
                )
            )

        return _finalize(
            WorkerDeliveryResult(
                outcome="retry",
                status_code=code,
                retry_after=retry_after,
                error=f"Worker temporary error (HTTP {code}).",
            )
        )

    def check_health(self) -> dict:
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.get(
                    f"{self._base_url}/health",
                    timeout=min(self._timeout, 10),
                    allow_redirects=False,
                )
        except requests.Timeout as exc:
            raise TelegramAPIError("Cloudflare Worker /health request timed out.", status_code=504) from exc
        except requests.RequestException as exc:
            raise TelegramAPIError(f"Cloudflare Worker /health network error: {type(exc).__name__}", status_code=502) from exc

        if response.status_code != 200 or not self._is_json_response(response):
            raise TelegramAPIError(
                f"Cloudflare Worker /health returned HTTP {response.status_code}.",
                status_code=response.status_code,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramAPIError("Invalid JSON from Cloudflare Worker /health.", status_code=502) from exc
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise TelegramAPIError("Cloudflare Worker /health did not return ok=true.", status_code=502)
        return data

    def _signed_post_json(self, path: str, label: str) -> dict:
        raw_body = b"{}"
        ts, sig = sign_worker_request(self._hmac_secret, raw_body)
        try:
            with requests.Session() as session:
                session.trust_env = False
                response = session.post(
                    f"{self._base_url}{path}",
                    data=raw_body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Gizmo-Timestamp": ts,
                        "X-Gizmo-Signature": sig,
                    },
                    timeout=self._timeout,
                    allow_redirects=False,
                )
        except requests.Timeout as exc:
            raise TelegramAPIError(f"Cloudflare Worker {path} timed out.", status_code=504) from exc
        except requests.RequestException as exc:
            raise TelegramAPIError(
                f"Cloudflare Worker {label} network error: {type(exc).__name__}",
                status_code=502,
            ) from exc

        if not self._is_json_response(response):
            raise TelegramAPIError(
                f"Unexpected non-JSON response from Worker {label} (HTTP {response.status_code}).",
                status_code=response.status_code,
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise TelegramAPIError(f"Invalid JSON from Worker {label}.", status_code=502) from exc

        if response.status_code != 200 or not isinstance(data, dict) or data.get("ok") is not True:
            err = data.get("error") if isinstance(data, dict) else None
            raise TelegramAPIError(
                f"Worker {label} failed (HTTP {response.status_code}" + (f": {err})" if err else ")"),
                status_code=response.status_code,
            )
        return data

    def verify_bot(self) -> dict:
        return self._signed_post_json("/webhooks/tracker/verify", "verify")

    def register_webhook(self) -> dict:
        return self._signed_post_json("/webhooks/tracker/register-webhook", "register-webhook")
