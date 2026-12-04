# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
import uuid

import pytest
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
    is_valid_bot_token_format,
    mask_bot_token,
    redact_bot_token,
)
from plane.notifications.telegram_service import (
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

    sanitized_body = _sanitize_body('{"email_host":"smtp.test","email_host_password":"s3cr3t","bot_token":"123:abc"}')
    assert "s3cr3t" not in sanitized_body
    assert "123:abc" not in sanitized_body
    assert "smtp.test" in sanitized_body
