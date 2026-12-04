# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import base64
from unittest.mock import MagicMock, patch

import pytest

from plane.ai.endpoints import (
    INPUT_MODALITY_CHOICES,
    OUTPUT_MODALITY_CHOICES,
    normalize_input_modalities,
    normalize_output_modalities,
    resolve_model_endpoint,
)
from plane.ai.security import (
    decode_base64_image,
    mask_ai_proxy_url,
    pinned_http_post,
    redact_ai_secret,
    safe_fetch_remote_image,
    sanitize_ai_headers,
    sanitize_ai_payload,
    validate_ai_base_url,
    validate_ai_proxy_url,
    validate_api_secret,
    validate_default_headers,
    validate_endpoint_path,
    validate_image_bytes,
    validate_tags,
)

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestAISecurityValidation:
    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "ftp://api.openai.com/v1",
            "file:///etc/passwd",
            "https://user:pass@api.openai.com/v1",
            "http://169.254.169.254/latest/meta-data",
            "http://169.254.170.23/creds",
            "http://metadata.google.internal./computeMetadata/v1/",
            "http://[64:ff9b::169.254.169.254]/latest",
            "http://[2002:a9fe:a9fe::1]/latest",
            "http://127.0.0.1:8000/v1",
            "http://localhost.:11434/v1",
            "http://10.0.0.5:8000/v1",
            "http://[::1]:8000/v1",
            "https://api.openai.com/v1?foo=bar",
            "https://api.openai.com/v1#frag",
            "https://api.openai.com/v1\r\nX-Evil: 1",
        ],
    )
    def test_blocks_unsafe_base_urls(self, bad_url):
        with pytest.raises(ValueError):
            validate_ai_base_url(bad_url, resolve_dns=False)

    def test_allows_public_ip_and_public_https_without_dns(self):
        assert validate_ai_base_url("https://api.openai.com/v1/", resolve_dns=False) == "https://api.openai.com/v1"
        assert validate_ai_base_url("https://8.8.8.8/v1/", resolve_dns=False) == "https://8.8.8.8/v1"

    def test_metadata_ip_always_blocked_even_when_private_allowed(self, monkeypatch):
        monkeypatch.setenv("AI_ALLOW_PRIVATE_HOSTS", "1")
        assert validate_ai_base_url("http://127.0.0.1:11434/v1", resolve_dns=False) == "http://127.0.0.1:11434/v1"
        for blocked in (
            "http://169.254.169.254/latest/meta-data",
            "http://169.254.170.23/v1/credentials",
            "http://[fe80::1]/meta",
            "http://[64:ff9b::169.254.169.254]/meta",
            "http://[2002:a9fe:a9fe::1]/meta",
            "http://metadata.google.internal./",
        ):
            with pytest.raises(ValueError):
                validate_ai_base_url(blocked, resolve_dns=False)

    @pytest.mark.parametrize(
        "bad_path",
        [
            "https://evil.example/v1/chat",
            "//evil.example/chat",
            "/v1/../admin",
            "/v1/%2e%2e/admin",
            "/chat?key=1",
            "/chat#frag",
            "/chat\r\nInjected: yes",
            "/chat@evil.com",
        ],
    )
    def test_blocks_unsafe_manual_endpoint_paths(self, bad_path):
        with pytest.raises(ValueError):
            validate_endpoint_path(bad_path)

    def test_api_secret_validation_and_redaction(self):
        assert validate_api_secret("sk-proj-valid-secret-12345") == "sk-proj-valid-secret-12345"
        with pytest.raises(ValueError):
            validate_api_secret("sk-bad\r\nX-Injected: 1")
        with pytest.raises(ValueError):
            validate_api_secret("sk-bad-unicode-\u0410")
        assert "my-secret-key-999" not in redact_ai_secret("Upstream error: my-secret-key-999", raw_secret="my-secret-key-999")
        assert "[REDACTED]" in redact_ai_secret("Invalid Bearer sk-proj-1234567890abcdef12345")

    def test_normalizes_valid_endpoint_path(self):
        assert validate_endpoint_path("chat/completions") == "/chat/completions"
        assert validate_endpoint_path("/v1/images/generations") == "/v1/images/generations"

    def test_default_headers_blocks_secrets_and_crlf(self):
        with pytest.raises(ValueError):
            validate_default_headers({"Authorization": "Bearer secret"})
        with pytest.raises(ValueError):
            validate_default_headers({"X-Api-Key": "secret"})
        with pytest.raises(ValueError):
            validate_default_headers({"X-Custom": "ok\r\nEvil: 1"})
        assert validate_default_headers({"X-Title": "Gizmo"}) == {"X-Title": "Gizmo"}

    def test_sanitize_headers_and_payload(self):
        headers = sanitize_ai_headers({"Authorization": "Bearer sk-1234", "X-Api-Key": "k", "Content-Type": "application/json"})
        assert headers["Authorization"] == "[REDACTED]"
        assert headers["X-Api-Key"] == "[REDACTED]"
        assert headers["Content-Type"] == "application/json"

        payload = sanitize_ai_payload(
            {
                "api_key": "sk-secret",
                "b64_json": "A" * 200,
                "nested": {"note": "data:image/png;base64," + "A" * 80},
            }
        )
        assert payload["api_key"] == "[REDACTED]"
        assert payload["b64_json"].startswith("[IMAGE_BASE64:")
        assert "[IMAGE_DATA_URI_STORED_AS_ASSET]" in payload["nested"]["note"]

    def test_image_magic_byte_validation(self):
        raw, mime = validate_image_bytes(TINY_PNG)
        assert mime == "image/png"
        assert raw == TINY_PNG

        data_uri = "data:image/png;base64," + base64.b64encode(TINY_PNG).decode("ascii")
        decoded, decoded_mime = decode_base64_image(data_uri)
        assert decoded_mime == "image/png"
        assert decoded == TINY_PNG

        # Reject SVG / HTML / arbitrary binaries to prevent stored XSS
        with pytest.raises(ValueError):
            validate_image_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
        with pytest.raises(ValueError):
            validate_image_bytes(b"<html><body>not an image</body></html>")

    def test_tags_deduplication_and_limits(self):
        assert validate_tags(["Prod", "prod", "  Cloud  ", ""]) == ["Prod", "Cloud"]
        assert validate_tags("a, b, a") == ["a", "b"]


class TestAIModalitiesAndEndpoints:
    def test_all_documented_modalities_supported(self):
        assert normalize_input_modalities(list(INPUT_MODALITY_CHOICES)) == list(INPUT_MODALITY_CHOICES)
        assert normalize_output_modalities(list(OUTPUT_MODALITY_CHOICES)) == list(OUTPUT_MODALITY_CHOICES)
        # Accept common spelling alias Embendings -> Embeddings
        assert normalize_output_modalities(["Embendings"]) == ["Embeddings"]

        with pytest.raises(ValueError):
            normalize_input_modalities([])
        with pytest.raises(ValueError):
            normalize_output_modalities(["Unknown"])

    def test_auto_and_manual_endpoint_resolution(self):
        url, path, op = resolve_model_endpoint(
            provider_type="openai",
            base_url="https://api.openai.com/v1",
            output_modalities=["Text"],
            model_id="gpt-4o",
            endpoint_mode="auto",
        )
        assert (url, path, op) == ("https://api.openai.com/v1/chat/completions", "/chat/completions", "chat")

        url, path, op = resolve_model_endpoint(
            provider_type="openai",
            base_url="https://api.openai.com/v1",
            output_modalities=["Image"],
            model_id="dall-e-3",
            endpoint_mode="auto",
        )
        assert (url, path, op) == ("https://api.openai.com/v1/images/generations", "/images/generations", "image_generation")

        url, path, op = resolve_model_endpoint(
            provider_type="openai_compatible",
            base_url="https://api.example.com/v1",
            output_modalities=["Embeddings"],
            model_id="text-embedding-3-large",
            endpoint_mode="auto",
        )
        assert path == "/embeddings" and op == "embeddings"

        url, path, op = resolve_model_endpoint(
            provider_type="anthropic",
            base_url="https://api.anthropic.com",
            output_modalities=["Text"],
            model_id="claude-3-7-sonnet",
            endpoint_mode="auto",
        )
        assert url == "https://api.anthropic.com/v1/messages" and op == "anthropic_messages"

        url, path, op = resolve_model_endpoint(
            provider_type="google_gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta",
            output_modalities=["Text"],
            model_id="gemini-2.5-pro",
            endpoint_mode="auto",
        )
        assert url == "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro:generateContent"

        # Manual override
        url, path, _op = resolve_model_endpoint(
            provider_type="custom",
            base_url="https://ai.example.com",
            output_modalities=["Text"],
            model_id="custom-1",
            endpoint_mode="manual",
            endpoint_path="/v2/infer",
        )
        assert url == "https://ai.example.com/v2/infer" and path == "/v2/infer"


class TestAIProxySecurityAndTransport:
    def test_proxy_url_validation_masking_and_redaction(self):
        assert validate_ai_proxy_url("HTTPS://u:p@proxy.example.com:8443/") == "https://u:p@proxy.example.com:8443"
        assert validate_ai_proxy_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
        assert validate_ai_proxy_url("socks5://xray:1080") == "socks5://xray:1080"
        assert validate_ai_proxy_url("socks5h://u:p@[::1]:1080") == "socks5h://u:p@[::1]:1080"

        for bad in (
            "",
            "ftp://proxy.example.com:21",
            "socks4://127.0.0.1:1080",
            "https://proxy.example.com/path",
            "https://proxy.example.com?q=1",
            "https://proxy.example.com#frag",
            "https://169.254.169.254:8080",
            "http://metadata.google.internal:8080",
            "http://proxy.example.com:0",
            "http://proxy.example.com:70000",
            "http://proxy.example.com\nX: 1",
        ):
            with pytest.raises(ValueError):
                validate_ai_proxy_url(bad)

        assert mask_ai_proxy_url("socks5://alice:s3cr3t@proxy.example.com:1080") == "socks5://••••••@proxy.example.com:1080"
        assert mask_ai_proxy_url("https://proxy.example.com:8443") == "https://proxy.example.com:8443"
        assert mask_ai_proxy_url("socks5h://[::1]:1080") == "socks5h://[::1]:1080"
        assert mask_ai_proxy_url("") == ""

        err = redact_ai_secret(
            "ProxyError: socks5h://alice:topsecret@proxy.test:1080 failed with sk-secret-1234567890",
            raw_secret="sk-secret-1234567890",
        )
        assert "topsecret" not in err
        assert "sk-secret-1234567890" not in err
        assert "socks5h://[REDACTED]@proxy.test:1080" in err

        sanitized = sanitize_ai_payload({"proxy_url": "https://alice:topsecret@proxy.test:8443"})
        assert sanitized["proxy_url"] == "[REDACTED]"

    def test_pinned_http_post_and_image_fetch_with_proxy(self):
        mock_resp = MagicMock(status_code=200)
        mock_sess = MagicMock()
        mock_sess.post.return_value = mock_resp

        # SOCKS5 normalizes to socks5h://, keeps real hostname (no IP rewrite / no local DNS lookup), trust_env=False
        with (
            patch("plane.ai.security.socket.getaddrinfo", side_effect=AssertionError("must not resolve DNS locally")),
            patch("plane.ai.security.requests.Session", return_value=mock_sess),
        ):
            resp = pinned_http_post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": "Bearer sk-123"},
                json_payload={"model": "gpt-4o"},
                proxy_url="socks5://u:p@127.0.0.1:1080",
            )
        assert resp is mock_resp
        assert mock_sess.trust_env is False
        assert mock_sess.post.call_args.args[0] == "https://api.openai.com/v1/chat/completions"
        assert mock_sess.post.call_args.kwargs["proxies"] == {
            "http": "socks5h://u:p@127.0.0.1:1080",
            "https": "socks5h://u:p@127.0.0.1:1080",
        }
        assert mock_sess.post.call_args.kwargs["allow_redirects"] is False

        # HTTPS proxy works and still blocks metadata upstream target
        mock_sess.reset_mock()
        with patch("plane.ai.security.requests.Session", return_value=mock_sess):
            pinned_http_post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": "k"},
                json_payload={"model": "claude"},
                proxy_url="https://u:p@proxy.example.com:8443",
            )
        assert mock_sess.post.call_args.kwargs["proxies"] == {
            "http": "https://u:p@proxy.example.com:8443",
            "https": "https://u:p@proxy.example.com:8443",
        }

        with pytest.raises(ValueError):
            pinned_http_post(
                "http://169.254.169.254/latest/meta-data",
                headers={},
                json_payload={},
                proxy_url="https://proxy.example.com:8443",
            )

        # Remote output image fetch uses proxy when provided
        img_resp = MagicMock(status_code=200)
        img_resp.iter_content.return_value = [TINY_PNG]
        img_sess = MagicMock()
        img_sess.get.return_value = img_resp
        with (
            patch("plane.ai.security.socket.getaddrinfo", side_effect=AssertionError("must not resolve DNS locally")),
            patch("plane.ai.security.requests.Session", return_value=img_sess),
        ):
            raw_bytes, mime = safe_fetch_remote_image(
                "https://oaidalleapiprodscus.blob.core.windows.net/img.png",
                proxy_url="socks5://u:p@127.0.0.1:1080",
            )
        assert raw_bytes == TINY_PNG
        assert mime == "image/png"
        assert img_sess.trust_env is False
        assert img_sess.get.call_args.kwargs["proxies"] == {"https": "socks5h://u:p@127.0.0.1:1080"}
