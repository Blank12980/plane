# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import uuid

import pytest
import requests
from rest_framework import serializers

from plane.middleware.logger import _sanitize_body, _sanitize_headers
from plane.notifications.email_service import parse_smtp_port, sanitize_header_value
from plane.notifications.preferences import (
    evaluate_channel_delivery,
    evaluate_quiet_hours,
    normalize_channel_preferences,
    validate_and_merge_channel_preferences,
)
from plane.notifications.telegram_client import (
    TelegramAPIError,
    TelegramBotClient,
    is_valid_bot_token_format,
    mask_bot_token,
    mask_proxy_url,
    redact_bot_token,
    redact_proxy_credentials,
    redact_telegram_secrets,
    validate_proxy_url,
)
from plane.notifications.cloudflare_worker_client import (
    CloudflareWorkerClient,
    mask_secret_hint,
    sign_worker_request,
    validate_worker_url,
)
from plane.notifications.telegram_service import (
    build_worker_notification_payload,
    format_issue_telegram_message,
    validate_webhook_url,
)


def _pref(*, email_enabled=True, telegram_enabled=False, email_preferences=None, telegram_preferences=None, **legacy):
    return SimpleNamespace(
        email_enabled=email_enabled,
        telegram_enabled=telegram_enabled,
        email_preferences=email_preferences or {},
        telegram_preferences=telegram_preferences or {},
        property_change=legacy.get("property_change", True),
        state_change=legacy.get("state_change", True),
        comment=legacy.get("comment", True),
        mention=legacy.get("mention", True),
        issue_completed=legacy.get("issue_completed", True),
    )


@pytest.mark.unit
def test_state_and_comment_do_not_fall_through_to_property_change():
    """Fixes the legacy bug where disabling state_change/comment still triggered via property_change."""
    pref = _pref(
        email_enabled=True,
        property_change=True,
        state_change=False,
        issue_completed=False,
        comment=False,
    )
    send_state, _, _ = evaluate_channel_delivery(
        pref, "email", "state_change", "subscribed", is_completed_state=False
    )
    send_comment, _, _ = evaluate_channel_delivery(pref, "email", "comment", "subscribed")
    send_prop, _, _ = evaluate_channel_delivery(pref, "email", "property_change", "subscribed")

    assert send_state is False
    assert send_comment is False
    assert send_prop is True


@pytest.mark.unit
def test_issue_completed_override_fires_when_state_change_is_off():
    pref = _pref(email_enabled=True, state_change=False, issue_completed=True)
    send_normal, _, _ = evaluate_channel_delivery(
        pref, "email", "state_change", "assigned", is_completed_state=False
    )
    send_done, _, _ = evaluate_channel_delivery(
        pref, "email", "state_change", "assigned", is_completed_state=True
    )
    assert send_normal is False
    assert send_done is True


@pytest.mark.unit
def test_telegram_off_by_default_and_project_override_precedence():
    ws_id = str(uuid.uuid4())
    proj_id = str(uuid.uuid4())

    off_pref = _pref(telegram_enabled=False)
    send_off, _, _ = evaluate_channel_delivery(off_pref, "telegram", "mention", "mentioned", ws_id, proj_id)
    assert send_off is False

    on_pref = _pref(
        telegram_enabled=True,
        telegram_preferences={
            "events": {"property_change": False, "mention": True},
            "workspace_overrides": {ws_id: {"enabled": True, "events": {"mention": False}}},
            "project_overrides": {proj_id: {"enabled": True, "events": {"mention": True, "property_change": True}}},
        },
    )
    # Project override wins over workspace override
    send_proj, _, _ = evaluate_channel_delivery(on_pref, "telegram", "mention", "mentioned", ws_id, proj_id)
    send_ws_only, _, _ = evaluate_channel_delivery(on_pref, "telegram", "mention", "mentioned", ws_id, str(uuid.uuid4()))
    assert send_proj is True
    assert send_ws_only is False


@pytest.mark.unit
def test_quiet_hours_overnight_mute_and_defer():
    qh_mute = {"enabled": True, "start": "22:00", "end": "08:00", "mute": True}
    # 23:30 UTC -> inside quiet hours
    now_night = datetime(2026, 6, 1, 23, 30, tzinfo=dt_timezone.utc)
    active, end_utc = evaluate_quiet_hours(qh_mute, "UTC", now=now_night)
    assert active is True
    assert end_utc == datetime(2026, 6, 2, 8, 0, tzinfo=dt_timezone.utc)

    # Muted during quiet hours
    pref_mute = _pref(telegram_enabled=True, telegram_preferences={"quiet_hours": qh_mute})
    should_send, deliver_after, _ = evaluate_channel_delivery(
        pref_mute, "telegram", "mention", "mentioned", user_timezone="UTC", now=now_night
    )
    assert should_send is False
    assert deliver_after is None

    # Deferred until quiet hours end
    pref_defer = _pref(
        telegram_enabled=True,
        telegram_preferences={"quiet_hours": {**qh_mute, "mute": False}, "delivery_mode": "immediate"},
    )
    should_send, deliver_after, mode = evaluate_channel_delivery(
        pref_defer, "telegram", "mention", "mentioned", user_timezone="UTC", now=now_night
    )
    assert should_send is True
    assert deliver_after == datetime(2026, 6, 2, 8, 0, tzinfo=dt_timezone.utc)
    assert mode == "batched"


@pytest.mark.unit
def test_scope_override_rejects_unowned_workspace_ids():
    existing = normalize_channel_preferences({}, "telegram")
    allowed_ws = {str(uuid.uuid4())}
    foreign_ws = str(uuid.uuid4())
    with pytest.raises(serializers.ValidationError):
        validate_and_merge_channel_preferences(
            existing,
            {"muted_workspace_ids": [foreign_ws]},
            channel="telegram",
            allowed_workspace_ids=allowed_ws,
            allowed_project_ids=set(),
        )


@pytest.mark.unit
def test_telegram_security_helpers_and_html_escaping():
    token = "123456789:AAEhBOweik6ad9r_QXMENQjCr1234567890"
    assert is_valid_bot_token_format(token)
    assert not is_valid_bot_token_format("not-a-token")
    assert mask_bot_token(token) == "123456789:••••••7890"
    assert token not in redact_bot_token(f"POST https://api.telegram.org/bot{token}/sendMessage failed")

    # HTML injection payloads are escaped in Telegram messages
    msg = format_issue_telegram_message(
        entries=[
            {
                "event_type": "comment",
                "actor_name": "<b>Evil</b>",
                "issue": {
                    "id": "1",
                    "name": "<script>alert(1)</script>",
                    "identifier": "WEB",
                    "sequence_id": 42,
                    "workspace_slug": "acme",
                    "project_id": "2",
                },
                "issue_activity": {
                    "field": "comment",
                    "new_value": "<a href='javascript:evil'>click</a>",
                },
            }
        ],
        base_url="https://gizmo.example.com",
        include_comment_body=True,
        include_link=True,
    )
    assert "<script>" not in msg
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in msg
    assert "&lt;b&gt;Evil&lt;/b&gt;" in msg


@pytest.mark.unit
def test_webhook_url_ssrf_and_header_and_log_sanitization():
    for bad_url in (
        "http://example.com/api/integrations/telegram/webhook/",
        "https://localhost/api/integrations/telegram/webhook/",
        "https://127.0.0.1/api/integrations/telegram/webhook/",
        "https://169.254.169.254/api/integrations/telegram/webhook/",
        "https://example.com/wrong/path/",
    ):
        with pytest.raises(ValueError):
            validate_webhook_url(bad_url)

    assert sanitize_header_value("Hello\r\nBcc: evil@attacker.com") == "HelloBcc: evil@attacker.com"
    assert parse_smtp_port("587") == 587
    assert parse_smtp_port("0") is None
    assert parse_smtp_port("99999") is None
    assert parse_smtp_port("") is None

    # API log sanitization preserves X-Mcp-Tool while redacting secrets
    sanitized_hdrs = _sanitize_headers(
        {"X-Api-Key": "plane_api_secret", "X-Mcp-Tool": "update_smtp_settings", "Authorization": "Bearer xyz"}
    )
    assert "plane_api_secret" not in sanitized_hdrs
    assert "Bearer xyz" not in sanitized_hdrs
    assert "update_smtp_settings" in sanitized_hdrs

    sanitized_body = _sanitize_body(
        '{"email_host":"smtp.test","email_host_password":"s3cr3t","bot_token":"123:abc","proxy_url":"socks5h://u:p@1.2.3.4:1080"}'
    )
    assert "s3cr3t" not in sanitized_body
    assert "123:abc" not in sanitized_body
    assert "u:p" not in sanitized_body
    assert "smtp.test" in sanitized_body


@pytest.mark.unit
def test_telegram_proxy_validation_masking_and_redaction():
    # Valid HTTPS, HTTP, SOCKS5, and SOCKS5h URLs (including local/Docker sidecar proxies & IPv6)
    assert validate_proxy_url("HTTPS://user:pass@proxy.example.com:8443/") == "https://user:pass@proxy.example.com:8443"
    assert validate_proxy_url("http://127.0.0.1:8080") == "http://127.0.0.1:8080"
    assert validate_proxy_url("socks5://xray:1080") == "socks5://xray:1080"
    assert validate_proxy_url("socks5h://alice:s3cr3t@[::1]:1080") == "socks5h://alice:s3cr3t@[::1]:1080"

    # Invalid schemes, metadata endpoints, paths/queries, bad ports, or control chars are rejected
    for bad_proxy in (
        "",
        "ftp://proxy.example.com:21",
        "socks4://127.0.0.1:1080",
        "https://proxy.example.com/path",
        "https://proxy.example.com?a=1",
        "https://proxy.example.com#frag",
        "https://169.254.169.254:8080",
        "http://metadata.google.internal:8080",
        "http://proxy.example.com:0",
        "http://proxy.example.com:99999",
        "http://proxy.example.com\nX-Inject: 1",
    ):
        with pytest.raises(ValueError):
            validate_proxy_url(bad_proxy)

    assert mask_proxy_url("socks5h://alice:s3cr3t@proxy.example.com:1080") == "socks5h://••••••@proxy.example.com:1080"
    assert mask_proxy_url("https://proxy.example.com:8443") == "https://proxy.example.com:8443"
    assert mask_proxy_url("socks5://[::1]:1080") == "socks5://[::1]:1080"
    assert mask_proxy_url("") == ""

    raw_err = "ProxyError: socks5h://alice:top_secret@proxy.test:1080 failed for https://api.telegram.org/bot123456:AAEhBOweik6ad9r_QXMENQjCr1234567890/getMe"
    assert "top_secret" not in redact_proxy_credentials(raw_err)
    scrubbed = redact_telegram_secrets(raw_err)
    assert "top_secret" not in scrubbed
    assert "AAEhBOweik" not in scrubbed

    api_err = TelegramAPIError(raw_err, status_code=502)
    assert "top_secret" not in api_err.description
    assert "AAEhBOweik" not in api_err.description


@pytest.mark.unit
def test_telegram_bot_client_uses_isolated_per_client_proxy():
    token = "123456789:AAEhBOweik6ad9r_QXMENQjCr1234567890"
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.ok = True
    mock_resp.json.return_value = {"ok": True, "result": {"id": 1, "username": "gizmo_bot"}}

    mock_session = MagicMock()
    mock_session.__enter__.return_value = mock_session
    mock_session.__exit__.return_value = False
    mock_session.post.return_value = mock_resp

    # 1. SOCKS5 normalizes to socks5h:// (remote DNS) and sets trust_env=False
    with patch("plane.notifications.telegram_client.requests.Session", return_value=mock_session):
        client = TelegramBotClient(token, proxy_url="socks5://u:p@127.0.0.1:1080")
        assert client.uses_proxy is True
        me = client.get_me()
    assert me["username"] == "gizmo_bot"
    assert mock_session.trust_env is False
    assert mock_session.post.call_args.kwargs["proxies"] == {"https": "socks5h://u:p@127.0.0.1:1080"}
    assert mock_session.post.call_args.kwargs["allow_redirects"] is False

    # 2. HTTPS proxy passes as https://
    mock_session.reset_mock()
    with patch("plane.notifications.telegram_client.requests.Session", return_value=mock_session):
        client = TelegramBotClient(token, proxy_url="https://u:p@proxy.example.com:8443")
        client.get_me()
    assert mock_session.post.call_args.kwargs["proxies"] == {"https": "https://u:p@proxy.example.com:8443"}

    # 3. Direct mode passes proxies=None and still disables trust_env
    mock_session.reset_mock()
    with patch("plane.notifications.telegram_client.requests.Session", return_value=mock_session):
        client = TelegramBotClient(token)
        assert client.uses_proxy is False
        client.get_me()
    assert mock_session.post.call_args.kwargs["proxies"] is None

    # 4. ProxyError redacts credentials; InvalidSchema for socks gives clear PySocks error
    mock_session.post.side_effect = requests.exceptions.ProxyError("Cannot connect to socks5h://user:secretpass@127.0.0.1:1080")
    with patch("plane.notifications.telegram_client.requests.Session", return_value=mock_session):
        with pytest.raises(TelegramAPIError) as exc_info:
            TelegramBotClient(token, proxy_url="socks5://user:secretpass@127.0.0.1:1080").get_me()
    assert exc_info.value.status_code == 502
    assert "secretpass" not in exc_info.value.description

    mock_session.post.side_effect = requests.exceptions.InvalidSchema("Missing dependencies for SOCKS support.")
    with patch("plane.notifications.telegram_client.requests.Session", return_value=mock_session):
        with pytest.raises(TelegramAPIError) as socks_exc:
            TelegramBotClient(token, proxy_url="socks5://127.0.0.1:1080").get_me()
    assert socks_exc.value.status_code == 500
    assert "PySocks" in socks_exc.value.description


@pytest.mark.unit
def test_cloudflare_worker_url_validation_signing_and_redaction():
    assert validate_worker_url("https://gizmo-bot.example.workers.dev/") == "https://gizmo-bot.example.workers.dev"
    for bad_url in (
        "",
        "http://gizmo-bot.example.workers.dev",
        "https://user:pass@gizmo-bot.example.workers.dev",
        "https://gizmo-bot.example.workers.dev/path",
        "https://gizmo-bot.example.workers.dev?a=1",
        "https://localhost",
        "https://127.0.0.1",
        "https://10.0.0.5",
        "https://169.254.169.254",
        "https://metadata.google.internal",
    ):
        with pytest.raises(ValueError):
            validate_worker_url(bad_url)

    assert mask_secret_hint("abcdef1234567890") == "••••••7890"
    assert mask_secret_hint("short") == "••••••••"

    ts, sig = sign_worker_request("my-hmac-secret", b'{"a":1}', timestamp=1796371200)
    assert ts == "1796371200"
    assert sig.startswith("v1=") and len(sig) == 67

    headers = _sanitize_headers(
        {
            "Content-Type": "application/json",
            "X-Gizmo-Signature": "v1=" + ("a" * 64),
            "X-Telegram-Bot-Api-Secret-Token": "secret-token",
        }
    )
    assert "aaaa" not in headers
    assert "secret-token" not in headers


@pytest.mark.unit
def test_cloudflare_worker_client_response_mapping():
    client = CloudflareWorkerClient("https://worker.example.workers.dev", "super-hmac-secret")

    def _run_with_response(resp_or_exc):
        mock_session = MagicMock()
        mock_session.__enter__.return_value = mock_session
        mock_session.__exit__.return_value = False
        if isinstance(resp_or_exc, Exception):
            mock_session.post.side_effect = resp_or_exc
        else:
            mock_session.post.return_value = resp_or_exc
        with patch("plane.notifications.cloudflare_worker_client.requests.Session", return_value=mock_session):
            res = client.send_event(
                delivery_id=str(uuid.uuid4()),
                event_type="issue.assigned",
                chat_id=123456,
                issue_key="WEB-1",
                title="Test",
                status="Open",
            )
            assert mock_session.trust_env is False
            assert mock_session.post.call_args.kwargs["allow_redirects"] is False
            return res

    ok_resp = MagicMock(status_code=200, headers={"Content-Type": "application/json"})
    ok_resp.json.return_value = {"status": "sent"}
    assert _run_with_response(ok_resp).outcome == "sent"

    html_200 = MagicMock(status_code=200, headers={"Content-Type": "text/html"})
    assert _run_with_response(html_200).outcome == "retry"

    unauth = MagicMock(status_code=401, headers={"Content-Type": "application/json"})
    unauth.json.return_value = {"error": "request_failed"}
    assert _run_with_response(unauth).outcome == "auth_error"

    dead_422 = MagicMock(status_code=422, headers={"Content-Type": "application/json"})
    dead_422.json.return_value = {"status": "dead"}
    assert _run_with_response(dead_422).outcome == "dead"

    rate_429 = MagicMock(status_code=429, headers={"Content-Type": "application/json", "Retry-After": "42"})
    rate_429.json.return_value = {"error": "rate_limited"}
    res_429 = _run_with_response(rate_429)
    assert res_429.outcome == "retry"
    assert res_429.retry_after == 42

    assert _run_with_response(requests.Timeout("timed out")).outcome == "retry"


@pytest.mark.unit
def test_build_worker_notification_payload_respects_privacy():
    base_entry = {
        "event_type": "comment",
        "actor_name": "Alice",
        "issue": {
            "id": str(uuid.uuid4()),
            "name": "Fix bug",
            "identifier": "WEB",
            "project_id": str(uuid.uuid4()),
            "workspace_id": None,
            "workspace_slug": "ws",
            "sequence_id": 42,
            "state_name": "In Progress",
        },
        "issue_activity": {
            "field": "comment",
            "issue_comment": "Секретный текст комментария",
            "new_value": "<p>Секретный текст комментария</p>",
            "old_value": "",
        },
    }
    without_body = build_worker_notification_payload(
        entries=[base_entry],
        entity_name="issue",
        base_url="https://tracker.example.com",
        include_comment_body=False,
        include_link=True,
    )
    assert without_body["event_type"] == "issue.commented"
    assert without_body["issue_key"] == "WEB-42"
    assert "Секретный текст" not in (without_body["details"] or "")

    with_body = build_worker_notification_payload(
        entries=[base_entry],
        entity_name="issue",
        base_url="https://tracker.example.com",
        include_comment_body=True,
        include_link=False,
    )
    assert "Секретный текст" in (with_body["details"] or "")
    assert with_body["issue_url"] is None

    non_https = build_worker_notification_payload(
        entries=[base_entry],
        entity_name="issue",
        base_url="http://localhost:3000",
        include_comment_body=True,
        include_link=True,
    )
    assert non_https["issue_url"] is None

    tb = build_worker_notification_payload(
        entries=[{"title": "Лимит", "project_name": "Core", "time_budget": {"limit_minutes": 120, "total_minutes": 150, "month": "2026-12"}}],
        entity_name="project_time_budget",
        base_url="https://tracker.example.com",
        include_link=False,
    )
    assert tb["event_type"] == "time_budget.alert"
    assert tb["issue_key"] is None
