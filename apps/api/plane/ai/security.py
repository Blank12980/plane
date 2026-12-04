# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Security helpers for AI providers, keys, endpoints, DNS-pinned HTTP, payload redaction, and image validation."""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import re
import socket
import time
from typing import Any
from urllib.parse import unquote, urlparse, urlunparse

import requests
from requests.adapters import HTTPAdapter

MAX_AI_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MiB per image
MAX_TOTAL_INPUT_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MiB combined across all input images per call
MAX_AI_RESPONSE_BYTES = 25 * 1024 * 1024  # 25 MiB response cap
MAX_AI_INPUT_IMAGES = 4
MAX_AI_OUTPUT_IMAGES = 4
MAX_SANITIZED_PAYLOAD_BYTES = 65536

ALLOWED_IMAGE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})
ALLOWED_AI_PROXY_SCHEMES = ("https", "http", "socks5", "socks5h")
AI_PROXY_URL_MAX_LENGTH = 512
URL_CREDENTIALS_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^@\s/]+)@")

BLOCKED_DEFAULT_HEADER_NAMES = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "x-goog-api-key",
        "x-auth-token",
        "x-access-token",
        "x-secret-key",
        "anthropic-api-key",
        "x-openai-api-key",
        "host",
        "cookie",
        "set-cookie",
        "content-length",
        "transfer-encoding",
        "connection",
        "te",
        "trailer",
        "upgrade",
    }
)

SENSITIVE_KEY_FRAGMENTS = (
    "authorization",
    "api_key",
    "apikey",
    "x-api-key",
    "x-goog-api-key",
    "secret",
    "password",
    "token",
    "cookie",
    "bearer",
    "private_key",
    "credential",
    "proxy_url",
)

HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
CONTROL_OR_NON_ASCII_RE = re.compile(r"[\x00-\x1F\x7F-\xFF]|[^\x20-\x7E]")
DATA_URI_IMAGE_RE = re.compile(r"^data:(image/[A-Za-z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)
INLINE_DATA_URI_RE = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]{32,}", re.IGNORECASE)
KNOWN_SECRET_PATTERNS_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/=-]{8,}"
    r"|sk-(?:proj-|ant-|or-v1-)?[A-Za-z0-9_-]{16,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|gsk_[A-Za-z0-9_-]{16,}"
    r"|xai-[A-Za-z0-9_-]{16,}"
    r"|plane_(?:api|oauth|wh)_[A-Za-z0-9_-]+)",
    re.IGNORECASE,
)

# Link-local / cloud metadata / NAT64 ranges that are NEVER permitted even when AI_ALLOW_PRIVATE_HOSTS=1
ALWAYS_BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("::ffff:0:0/96"),
)
ALWAYS_BLOCKED_HOSTNAMES = frozenset(
    {
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)


def _allow_private_ai_hosts() -> bool:
    return os.environ.get("AI_ALLOW_PRIVATE_HOSTS", "0") == "1"


def _allowed_internal_hostnames() -> set[str]:
    raw = os.environ.get("AI_ALLOWED_INTERNAL_HOSTS", "")
    return {item.strip().lower().rstrip(".") for item in raw.split(",") if item.strip()}


def _unwrap_embedded_ips(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Extract all embedded IPv4 addresses (ipv4-mapped, 6to4, teredo, NAT64) for exhaustive SSRF checks."""
    ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [ip_obj]
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ips.append(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None:
            ips.append(ip_obj.sixtofour)
        if ip_obj.teredo is not None:
            server_ip, client_ip = ip_obj.teredo
            ips.append(server_ip)
            ips.append(client_ip)
        # Well-known NAT64 prefix 64:ff9b::/96 embeds IPv4 in lowest 32 bits
        if ip_obj in ipaddress.ip_network("64:ff9b::/96"):
            ips.append(ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF))
    return ips


def _is_always_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    for candidate in _unwrap_embedded_ips(ip_obj):
        if candidate.is_unspecified or candidate.is_multicast:
            return True
        if any(candidate in net for net in ALWAYS_BLOCKED_NETWORKS):
            return True
    return False


def is_public_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for candidate in _unwrap_embedded_ips(ip_obj):
        if _is_always_blocked_ip(candidate):
            return False
        if (
            candidate.is_private
            or candidate.is_loopback
            or candidate.is_link_local
            or candidate.is_multicast
            or candidate.is_reserved
            or candidate.is_unspecified
            or not candidate.is_global
        ):
            return False
        if isinstance(candidate, ipaddress.IPv4Address) and candidate in ipaddress.ip_network("100.64.0.0/10"):
            return False
    return True


def resolve_and_validate_ai_url(
    url: str,
    *,
    resolve_dns: bool = True,
    allow_private_override: bool = True,
    https_only: bool = False,
    allow_query: bool = False,
) -> tuple[str, str, list[str]]:
    """
    Validate an AI URL against SSRF, scheme abuse, embedded credentials, trailing-dot bypasses,
    link-local/metadata networks, and IPv6-embedded addresses.

    Returns (cleaned_url, normalized_hostname, validated_ip_list).
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL is required.")
    if len(cleaned) > 1000:
        raise ValueError("URL must be 1000 characters or fewer.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError("URL must not contain whitespace or control characters.")

    parsed = urlparse(cleaned)
    scheme = parsed.scheme.lower()
    allowed_schemes = ("https",) if https_only else ("http", "https")
    if scheme not in allowed_schemes:
        raise ValueError(f"URL must use {'https://' if https_only else 'http:// or https://'}.")
    if parsed.username or parsed.password:
        raise ValueError("URL must not contain embedded credentials.")
    if parsed.fragment:
        raise ValueError("URL must not contain a URL fragment.")
    if not allow_query and parsed.query:
        raise ValueError("Base URL must not contain query parameters.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")
    if (
        hostname in ALWAYS_BLOCKED_HOSTNAMES
        or hostname.endswith(".metadata.google.internal")
        or hostname.endswith(".internal.metadata")
    ):
        raise ValueError("Metadata hostnames are not allowed.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid port in URL.") from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Port in URL must be between 1 and 65535.")

    allow_private = allow_private_override and (
        _allow_private_ai_hosts() or hostname in _allowed_internal_hostnames()
    )

    validated_ips: list[str] = []
    # Check IP literal first
    try:
        ip_literal = ipaddress.ip_address(hostname)
        if _is_always_blocked_ip(ip_literal):
            raise ValueError("Link-local, metadata, or reserved IP addresses are not allowed.")
        if not allow_private and not is_public_ip(str(ip_literal)):
            raise ValueError(
                "Private or loopback IP addresses are blocked by default. "
                "Set AI_ALLOW_PRIVATE_HOSTS=1 or AI_ALLOWED_INTERNAL_HOSTS to allow local providers."
            )
        validated_ips.append(str(ip_literal))
    except ValueError as exc:
        if "not allowed" in str(exc) or "blocked" in str(exc):
            raise
        if not allow_private and (hostname == "localhost" or hostname.endswith(".localhost")):
            raise ValueError(
                "Localhost is blocked by default. Set AI_ALLOW_PRIVATE_HOSTS=1 or AI_ALLOWED_INTERNAL_HOSTS for local providers."
            )
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(
                    hostname,
                    port or (443 if scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
            except socket.gaierror as dns_exc:
                raise ValueError(f"Could not resolve hostname '{hostname}'.") from dns_exc
            if not infos:
                raise ValueError(f"Could not resolve hostname '{hostname}'.")
            for info in infos:
                ip_str = info[4][0]
                try:
                    ip_obj = ipaddress.ip_address(ip_str)
                except ValueError as parse_exc:
                    raise ValueError(f"Resolved invalid IP address for '{hostname}'.") from parse_exc
                if _is_always_blocked_ip(ip_obj):
                    raise ValueError("Hostname resolves to a blocked link-local or metadata address.")
                if not allow_private and not is_public_ip(ip_str):
                    raise ValueError(
                        f"Hostname '{hostname}' resolves to a private/internal address. "
                        "Set AI_ALLOW_PRIVATE_HOSTS=1 or AI_ALLOWED_INTERNAL_HOSTS to allow internal providers."
                    )
                if ip_str not in validated_ips:
                    validated_ips.append(ip_str)

    normalized_url = cleaned.rstrip("/") if not allow_query else cleaned
    return normalized_url, hostname, validated_ips


def validate_ai_base_url(url: str, *, resolve_dns: bool = True, allow_private_override: bool = True) -> str:
    """Validate an AI provider base URL against SSRF, scheme abuse, and embedded credentials."""
    clean_url, _host, _ips = resolve_and_validate_ai_url(
        url,
        resolve_dns=resolve_dns,
        allow_private_override=allow_private_override,
        https_only=False,
        allow_query=False,
    )
    return clean_url


class _PinnedHostTLSAdapter(HTTPAdapter):
    """HTTPAdapter that forces TLS SNI and certificate hostname verification against the original hostname
    even when the socket connects directly to a pre-validated IP address (eliminating DNS rebinding TOCTOU)."""

    def __init__(self, target_hostname: str, **kwargs):
        self._target_hostname = target_hostname
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        kwargs["assert_hostname"] = self._target_hostname
        kwargs["server_hostname"] = self._target_hostname
        return super().init_poolmanager(*args, **kwargs)


def _rewrite_url_to_pinned_ip(url: str, pinned_ip: str) -> tuple[str, str]:
    parsed = urlparse(url)
    original_host = (parsed.hostname or "").strip().rstrip(".")
    port = parsed.port
    default_port = 443 if parsed.scheme.lower() == "https" else 80
    host_header = f"{original_host}:{port}" if (port and port != default_port) else original_host

    ip_literal = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
    pinned_netloc = f"{ip_literal}:{port}" if port else ip_literal
    pinned_url = urlunparse(
        (parsed.scheme, pinned_netloc, parsed.path, parsed.params, parsed.query, "")
    )
    return pinned_url, host_header


def build_pinned_ai_session(hostname: str) -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # Never honor HTTP_PROXY/HTTPS_PROXY to bypass IP validation
    adapter = _PinnedHostTLSAdapter(hostname)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def validate_ai_proxy_url(proxy_url: str) -> str:
    """Validate and normalize an optional HTTPS/HTTP/SOCKS5 proxy URL for AI model requests.

    Allows loopback and private/Docker addresses for local sidecar proxies while blocking
    cloud metadata/link-local addresses, control characters, query strings, and unsupported schemes.
    """
    if not isinstance(proxy_url, str):
        raise ValueError("Proxy URL must be a string.")
    cleaned = proxy_url.strip()
    if not cleaned:
        raise ValueError("Proxy URL is required.")
    if len(cleaned) > AI_PROXY_URL_MAX_LENGTH:
        raise ValueError(f"Proxy URL must be {AI_PROXY_URL_MAX_LENGTH} characters or fewer.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError("Proxy URL must not contain whitespace or control characters.")

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_AI_PROXY_SCHEMES:
        raise ValueError("Proxy URL must use https://, http://, socks5://, or socks5h://.")
    if parsed.params or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Proxy URL must not contain a path, query parameters, or fragment.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("Proxy URL must include a valid hostname.")
    if (
        hostname in ALWAYS_BLOCKED_HOSTNAMES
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

    if ip_literal is not None and _is_always_blocked_ip(ip_literal):
        raise ValueError("Link-local, metadata, multicast, or unspecified IP addresses are not allowed for proxy.")

    normalized = scheme + cleaned[len(parsed.scheme) :]
    if parsed.path == "/" and normalized.endswith("/"):
        normalized = normalized[:-1]
    return normalized


def mask_ai_proxy_url(proxy_url: str | None) -> str:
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


def redact_proxy_credentials(text: str) -> str:
    """Strip embedded userinfo credentials (user:pass@) from proxy URLs in error messages or logs."""
    return URL_CREDENTIALS_RE.sub(r"\1[REDACTED]@", str(text or ""))


def _to_requests_proxy_url(proxy_url: str) -> str:
    """Force remote DNS resolution (socks5h://) for SOCKS5 proxies."""
    if proxy_url.lower().startswith("socks5://"):
        return "socks5h://" + proxy_url[len("socks5://") :]
    return proxy_url


def pinned_http_post(
    url: str,
    *,
    headers: dict[str, str],
    json_payload: dict[str, Any],
    timeout: tuple[int, int] | int = (10, 60),
    allow_private_override: bool = True,
    proxy_url: str | None = None,
) -> requests.Response:
    """POST to an upstream AI provider URL with DNS pinning (direct) or isolated per-request proxy."""
    cleaned_proxy = (proxy_url or "").strip() if isinstance(proxy_url, str) else ""
    if cleaned_proxy:
        validated_proxy = validate_ai_proxy_url(cleaned_proxy)
        clean_url, _hostname, _ips = resolve_and_validate_ai_url(
            url,
            resolve_dns=False,
            allow_private_override=allow_private_override,
            https_only=False,
            allow_query=True,
        )
        transport_proxy = _to_requests_proxy_url(validated_proxy)
        session = requests.Session()
        session.trust_env = False
        proxies = {"http": transport_proxy, "https": transport_proxy}
        try:
            return session.post(
                clean_url,
                headers=dict(headers),
                json=json_payload,
                timeout=timeout,
                stream=True,
                allow_redirects=False,
                proxies=proxies,
            )
        except Exception:
            session.close()
            raise

    clean_url, hostname, validated_ips = resolve_and_validate_ai_url(
        url,
        resolve_dns=True,
        allow_private_override=allow_private_override,
        https_only=False,
        allow_query=True,
    )
    if not validated_ips:
        raise ValueError("No valid IP addresses resolved for upstream provider.")

    pinned_url, host_header = _rewrite_url_to_pinned_ip(clean_url, validated_ips[0])
    req_headers = dict(headers)
    req_headers["Host"] = host_header

    session = build_pinned_ai_session(hostname)
    try:
        return session.post(
            pinned_url,
            headers=req_headers,
            json=json_payload,
            timeout=timeout,
            stream=True,
            allow_redirects=False,
        )
    except Exception:
        session.close()
        raise


def validate_api_secret(raw_secret: str) -> str:
    """Reject control characters, CR/LF, and non-ASCII chars in API secrets to prevent header injection/InvalidHeader leaks."""
    raw = raw_secret or ""
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("api_secret must not contain line breaks or null bytes.")
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if len(cleaned) > 4096:
        raise ValueError("api_secret must be 4096 characters or fewer.")
    if CONTROL_OR_NON_ASCII_RE.search(cleaned):
        raise ValueError("api_secret must contain only printable ASCII characters without line breaks.")
    return cleaned


def redact_ai_secret(text: str, raw_secret: str | None = None) -> str:
    """Remove any exact occurrence of raw_secret, proxy credentials, and common AI API key / Bearer patterns."""
    if not text:
        return ""
    out = str(text)
    if raw_secret and len(raw_secret) >= 6:
        out = out.replace(raw_secret, "[REDACTED]")
    out = redact_proxy_credentials(out)
    out = KNOWN_SECRET_PATTERNS_RE.sub("[REDACTED]", out)
    return out


def validate_endpoint_path(path: str) -> str:
    """Validate a manual endpoint path so it can only append a safe relative path under the provider's base URL."""
    cleaned = (path or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) > 500:
        raise ValueError("Endpoint path must be 500 characters or fewer.")
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", " ", "\t", "\\", "@", "?", "#", "%")):
        raise ValueError("Endpoint path contains invalid characters (spaces, ?, #, %, @, or control chars are disallowed).")
    if "://" in cleaned or cleaned.startswith("//"):
        raise ValueError("Manual endpoint must be a relative path (e.g. /chat/completions), not a full URL.")
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    decoded_check = unquote(unquote(cleaned))
    segments = [seg for seg in decoded_check.split("/") if seg]
    if any(seg in (".", "..") for seg in segments):
        raise ValueError("Endpoint path must not contain path traversal segments.")
    return cleaned


def validate_default_headers(headers: Any) -> dict[str, str]:
    if headers is None or headers == "":
        return {}
    if not isinstance(headers, dict):
        raise ValueError("default_headers must be a JSON object.")
    if len(headers) > 20:
        raise ValueError("At most 20 custom headers are allowed.")
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in headers.items():
        key = str(raw_key).strip()
        val = str(raw_val).strip()
        if not HEADER_NAME_RE.match(key):
            raise ValueError(f"Invalid header name: {key!r}")
        k_lower = key.lower()
        if k_lower in BLOCKED_DEFAULT_HEADER_NAMES or any(frag in k_lower for frag in SENSITIVE_KEY_FRAGMENTS):
            raise ValueError(f"Header '{key}' cannot be set in default_headers; store credentials in API keys.")
        if any(ch in val for ch in ("\r", "\n", "\x00")) or len(val) > 512:
            raise ValueError(f"Invalid header value for '{key}'.")
        cleaned[key] = val
    return cleaned


def validate_tags(tags: Any, *, max_tags: int = 25, max_len: int = 48) -> list[str]:
    if tags is None or tags == "":
        return []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if not isinstance(tags, list):
        raise ValueError("tags must be a list of strings.")
    result: list[str] = []
    seen: set[str] = set()
    for item in tags:
        text = str(item).strip()
        if not text:
            continue
        if len(text) > max_len:
            raise ValueError(f"Each tag must be at most {max_len} characters.")
        key = text.lower()
        if key not in seen:
            seen.add(key)
            result.append(text)
        if len(result) > max_tags:
            raise ValueError(f"At most {max_tags} tags are allowed.")
    return result


def sanitize_ai_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    if not headers or not isinstance(headers, dict):
        return {}
    sanitized: dict[str, str] = {}
    for key, val in headers.items():
        k_str = str(key)
        k_lower = k_str.lower()
        if k_lower in BLOCKED_DEFAULT_HEADER_NAMES or any(frag in k_lower for frag in SENSITIVE_KEY_FRAGMENTS):
            sanitized[k_str] = "[REDACTED]"
        else:
            sanitized[k_str] = redact_ai_secret(str(val))[:512]
    return sanitized


def _sanitize_recursive(value: Any, *, raw_secret: str | None, depth: int, max_str_len: int) -> Any:
    if depth > 8:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for idx, (k, v) in enumerate(value.items()):
            if idx >= 100:
                out["__truncated__"] = True
                break
            k_str = str(k)
            k_lower = k_str.lower()
            if any(frag in k_lower for frag in SENSITIVE_KEY_FRAGMENTS):
                out[k_str] = "[REDACTED]" if v not in (None, "") else v
            elif k_lower == "b64_json" and isinstance(v, str) and len(v) > 64:
                out[k_str] = f"[IMAGE_BASE64:{len(v)} chars]"
            else:
                out[k_str] = _sanitize_recursive(v, raw_secret=raw_secret, depth=depth + 1, max_str_len=max_str_len)
        return out
    if isinstance(value, list):
        return [_sanitize_recursive(item, raw_secret=raw_secret, depth=depth + 1, max_str_len=max_str_len) for item in value[:100]]
    if isinstance(value, str):
        scrubbed = INLINE_DATA_URI_RE.sub("[IMAGE_DATA_URI_STORED_AS_ASSET]", value)
        scrubbed = redact_ai_secret(scrubbed, raw_secret=raw_secret)
        if len(scrubbed) > max_str_len:
            return scrubbed[:max_str_len] + "...[TRUNCATED]"
        return scrubbed
    return value


def sanitize_ai_payload(
    value: Any,
    *,
    raw_secret: str | None = None,
    depth: int = 0,
    max_str_len: int = 4000,
    max_total_bytes: int = MAX_SANITIZED_PAYLOAD_BYTES,
) -> Any:
    """Recursively redact secrets/base64 blobs and enforce a global serialized byte cap."""
    cleaned = _sanitize_recursive(value, raw_secret=raw_secret, depth=depth, max_str_len=max_str_len)
    try:
        encoded = json.dumps(cleaned, ensure_ascii=False).encode("utf-8")
        if len(encoded) > max_total_bytes:
            if isinstance(cleaned, list):
                return cleaned[:10] + [{"__truncated__": f"Payload exceeded {max_total_bytes} bytes"}]
            if isinstance(cleaned, dict):
                return {"__truncated__": f"Payload exceeded {max_total_bytes} bytes", "keys": list(cleaned.keys())[:30]}
            return str(cleaned)[:4000] + "...[TRUNCATED]"
    except Exception:
        return "[UNSERIALIZABLE]"
    return cleaned


def detect_image_mime(data: bytes) -> str | None:
    """Detect canonical raster image MIME type strictly from magic bytes (blocks SVG/HTML/executables)."""
    if len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def validate_image_bytes(data: bytes) -> tuple[bytes, str]:
    if not data:
        raise ValueError("Image data is empty.")
    if len(data) > MAX_AI_IMAGE_BYTES:
        raise ValueError(f"Image exceeds maximum allowed size of {MAX_AI_IMAGE_BYTES // (1024 * 1024)} MB.")
    mime = detect_image_mime(data)
    if mime not in ALLOWED_IMAGE_MIMES:
        raise ValueError("Unsupported image format. Only PNG, JPEG, WEBP, and GIF raster images are allowed.")
    return data, mime


def decode_base64_image(raw_value: str) -> tuple[bytes, str]:
    text = (raw_value or "").strip()
    if not text:
        raise ValueError("Empty image payload.")
    match = DATA_URI_IMAGE_RE.match(text)
    b64_part = match.group(2) if match else text
    if len(b64_part) > int(MAX_AI_IMAGE_BYTES * 1.4) + 1024:
        raise ValueError("Encoded image payload exceeds maximum allowed size.")
    try:
        decoded = base64.b64decode(b64_part, validate=True)
    except Exception as exc:
        raise ValueError("Invalid base64 image payload.") from exc
    return validate_image_bytes(decoded)


def safe_fetch_remote_image(url: str, *, timeout: int = 15, proxy_url: str | None = None) -> tuple[bytes, str]:
    """Fetch an HTTPS remote image (e.g., DALL-E temporary URL) with no redirects, no env proxies,
    hard wall-clock deadline, size cap, and raster magic-byte validation (via DNS pinning or explicit proxy)."""
    cleaned_proxy = (proxy_url or "").strip() if isinstance(proxy_url, str) else ""
    if cleaned_proxy:
        validated_proxy = validate_ai_proxy_url(cleaned_proxy)
        clean_url, _hostname, _ips = resolve_and_validate_ai_url(
            url,
            resolve_dns=False,
            allow_private_override=False,
            https_only=True,
            allow_query=True,
        )
        session = requests.Session()
        session.trust_env = False
        req_url = clean_url
        req_headers = {"Accept": "image/*"}
        req_proxies: dict[str, str] | None = {"https": _to_requests_proxy_url(validated_proxy)}
    else:
        clean_url, hostname, validated_ips = resolve_and_validate_ai_url(
            url,
            resolve_dns=True,
            allow_private_override=False,
            https_only=True,
            allow_query=True,
        )
        if not validated_ips:
            raise ValueError("Could not resolve public IP for remote image.")
        req_url, host_header = _rewrite_url_to_pinned_ip(clean_url, validated_ips[0])
        session = build_pinned_ai_session(hostname)
        req_headers = {"Host": host_header, "Accept": "image/*"}
        req_proxies = None

    deadline = time.monotonic() + timeout
    try:
        response = session.get(
            req_url,
            headers=req_headers,
            timeout=(min(10, timeout), timeout),
            stream=True,
            allow_redirects=False,
            proxies=req_proxies,
        )
        try:
            if 300 <= response.status_code < 400:
                raise ValueError("Redirects are not allowed when fetching AI images.")
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_content(chunk_size=65536):
                if time.monotonic() > deadline:
                    raise TimeoutError("Remote image download exceeded wall-clock deadline.")
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_AI_IMAGE_BYTES:
                    raise ValueError("Remote image exceeds maximum allowed size.")
                chunks.append(chunk)
            return validate_image_bytes(b"".join(chunks))
        finally:
            response.close()
    finally:
        session.close()
