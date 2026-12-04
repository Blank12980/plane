# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import hashlib
import json
import logging
import re
import time
from urllib.parse import parse_qsl, urlencode

# Django imports
from django.http import HttpRequest
from django.utils import timezone

# Third party imports
from rest_framework.request import Request

# Module imports
from plane.bgtasks.logger_task import log_to_postgres, process_logs
from plane.settings.mongo import MongoConnection
from plane.utils.exception_logger import log_exception
from plane.utils.ip_address import get_client_ip

api_logger = logging.getLogger("plane.api.request")

# Strict allowlist of non-sensitive headers persisted in APIActivityLog
SAFE_LOGGED_HEADER_KEYS = frozenset(
    {
        "host",
        "accept",
        "content-type",
        "content-length",
        "user-agent",
        "x-mcp-tool",
        "x-workspace-slug",
        "x-request-id",
    }
)

SENSITIVE_HEADER_KEYS = frozenset(
    {
        "x-api-key",
        "api-key",
        "x-goog-api-key",
        "x-auth-token",
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-csrf-token",
        "x-csrftoken",
        "x-telegram-bot-api-secret-token",
        "x-gizmo-signature",
    }
)

SENSITIVE_BODY_KEY_FRAGMENTS = (
    "password",
    "secret",
    "bot_token",
    "proxy_url",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "id_token",
    "token",
    "deep_link",
    "command",
    "private_key",
    "authorization",
    "credential",
)

SECRET_PATTERN_RE = re.compile(
    r"(?:plane_(?:api|oauth|wh)_[A-Za-z0-9_-]+"
    r"|bot\d+:[A-Za-z0-9_-]+"
    r"|\d{5,20}:[A-Za-z0-9_-]{20,128}"
    r"|sk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|Bearer\s+[A-Za-z0-9._~+/=-]{12,})",
    re.IGNORECASE,
)


def _is_sensitive_key(key: str) -> bool:
    key_lower = str(key).lower()
    return any(frag in key_lower for frag in SENSITIVE_BODY_KEY_FRAGMENTS)


def _redact_text_secrets(text: str) -> str:
    return SECRET_PATTERN_RE.sub("[REDACTED]", text)


def _redact_json_value(value, depth: int = 0):
    if depth > 8:
        return "[REDACTED]"
    if isinstance(value, dict):
        sanitized = {}
        for k, v in value.items():
            if _is_sensitive_key(k):
                sanitized[k] = "[REDACTED]" if v not in (None, "") else v
            else:
                sanitized[k] = _redact_json_value(v, depth + 1)
        return sanitized
    if isinstance(value, list):
        return [_redact_json_value(item, depth + 1) for item in value[:200]]
    if isinstance(value, str):
        return _redact_text_secrets(value)
    return value


def _sanitize_headers(headers) -> str:
    """Persist only allowlisted, bounded, secret-scrubbed headers (max 4 KB)."""
    sanitized = {}
    for k, v in headers.items():
        k_lower = str(k).lower()
        if k_lower in SENSITIVE_HEADER_KEYS:
            sanitized[k] = "[REDACTED]"
        elif k_lower in SAFE_LOGGED_HEADER_KEYS:
            sanitized[k] = _redact_text_secrets(str(v))[:512]
    return json.dumps(sanitized, ensure_ascii=False)[:4096]


def _sanitize_query_string(qs: str | None) -> str:
    if not qs:
        return ""
    pairs = parse_qsl(qs[:4096], keep_blank_values=True)
    redacted = [
        (k, "[REDACTED]" if _is_sensitive_key(k) else _redact_text_secrets(v))
        for k, v in pairs[:100]
    ]
    return urlencode(redacted)[:2048]


def _sanitize_body(text: str | None, *, path: str = "") -> str | None:
    if not text:
        return text
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        # Never persist unparsed non-JSON / multipart bodies that could carry form credentials
        return "[NON-JSON BODY OMITTED]"
    try:
        return json.dumps(_redact_json_value(parsed), ensure_ascii=False)[:10000]
    except Exception:
        return "[REDACTED]"


class RequestLoggerMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def _should_log_route(self, request: Request | HttpRequest) -> bool:
        if request.path == "/" and request.method == "GET":
            return False
        return True

    def __call__(self, request):
        start_time = time.time()
        response = self.get_response(request)
        duration = time.time() - start_time

        if not self._should_log_route(request=request):
            return response

        user_id = (
            request.user.id if getattr(request, "user") and getattr(request.user, "is_authenticated", False) else None
        )

        user_agent = request.META.get("HTTP_USER_AGENT", "")
        safe_qs = _sanitize_query_string(request.META.get("QUERY_STRING", ""))
        safe_full_path = f"{request.path}?{safe_qs}" if safe_qs else request.path

        api_logger.info(
            f"{request.method} {safe_full_path} {response.status_code}",
            extra={
                "path": request.path,
                "method": request.method,
                "status_code": response.status_code,
                "duration_ms": int(duration * 1000),
                "remote_addr": get_client_ip(request),
                "user_agent": user_agent,
                "user_id": user_id,
            },
        )

        return response


class APITokenLogMiddleware:
    """
    Middleware to log authenticated External API (/api/v1/) requests with secret redaction.

    Never captures non-/api/v1/ routes (such as /auth/ or session views) and never performs
    synchronous PostgreSQL writes or MCP classification for unauthenticated/forged keys.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not (request.path or "").startswith("/api/v1/"):
            return self.get_response(request)

        start_time = time.monotonic()
        try:
            request_body = request.body
        except Exception:
            request_body = b""
        response = self.get_response(request)
        duration_ms = max(0, int((time.monotonic() - start_time) * 1000))
        self.process_request(request, response, request_body, duration_ms=duration_ms)
        return response

    def _safe_decode_body(self, content, *, path: str = ""):
        if content is None or content == b"":
            return None
        if content.startswith(b"\x89PNG") or content.startswith(b"\xff\xd8\xff") or content.startswith(b"%PDF"):
            return "[Binary Content]"
        try:
            return _sanitize_body(content.decode("utf-8"), path=path)
        except UnicodeDecodeError:
            return "[Could not decode content]"

    def process_request(self, request, response, request_body, *, duration_ms: int | None = None):
        api_key = request.headers.get("X-Api-Key")
        if not api_key:
            return

        # Require a validated APIToken so unauthenticated attackers sending forged X-Api-Key + X-Mcp-Tool
        # headers cannot flood PostgreSQL synchronously or poison God Mode MCP metrics.
        api_token = getattr(request, "api_token", None)
        if api_token is None:
            return

        try:
            token_fingerprint = "sha256:" + hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:24]
            resp_body = (
                "[Streaming Content]"
                if getattr(response, "streaming", False)
                else (
                    self._safe_decode_body(response.content, path=request.path)
                    if getattr(response, "content", None)
                    else None
                )
            )
            raw_mcp_tool = (request.headers.get("X-Mcp-Tool") or "").strip()
            mcp_tool = re.sub(r"[^A-Za-z0-9_.:-]", "", raw_mcp_tool)[:128] or None
            token_source = getattr(api_token, "source", None)
            is_mcp_call = bool(mcp_tool) or token_source in ("mcp", "oauth")

            auth_user_id = getattr(request, "api_auth_user_id", None) or getattr(api_token, "user_id", None)
            user_id_str = str(auth_user_id) if auth_user_id is not None else None

            log_data = {
                "token_identifier": token_fingerprint,
                "path": (request.path or "")[:255],
                "method": (request.method or "")[:10],
                "query_params": _sanitize_query_string(request.META.get("QUERY_STRING", "")),
                "headers": _sanitize_headers(request.headers),
                "body": self._safe_decode_body(request_body, path=request.path) if request_body else None,
                "response_body": resp_body,
                "response_code": response.status_code,
                "ip_address": get_client_ip(request=request),
                "user_agent": (request.META.get("HTTP_USER_AGENT") or "")[:512] or None,
                "mcp_tool": mcp_tool,
                "token_source": token_source[:16] if isinstance(token_source, str) else None,
                "duration_ms": duration_ms,
                "created_by_id": auth_user_id,
                "updated_by_id": auth_user_id,
            }
            mongo_log = {
                **{k: v for k, v in log_data.items() if k not in ("created_by_id", "updated_by_id")},
                "created_at": timezone.now(),
                "updated_at": timezone.now(),
                "created_by": user_id_str,
                "updated_by": user_id_str,
            }

            if is_mcp_call:
                # Authenticated MCP call: write directly to PostgreSQL so God Mode journal & 24h metrics
                # update immediately and reliably regardless of Celery worker lag or MongoDB configuration.
                log_to_postgres(log_data)
                if MongoConnection.is_configured():
                    try:
                        process_logs.delay(log_data=log_data, mongo_log=mongo_log, is_mcp=True, skip_postgres=True)
                    except Exception as e:
                        log_exception(e)
            else:
                try:
                    process_logs.delay(log_data=log_data, mongo_log=mongo_log)
                except Exception as e:
                    log_exception(e)
                    log_to_postgres(log_data)

        except Exception as e:
            log_exception(e)

        return None
