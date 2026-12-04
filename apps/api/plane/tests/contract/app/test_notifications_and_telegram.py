# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

from plane.db.models import (
    Issue,
    IssueAssignee,
    Project,
    ProjectMember,
    State,
    TelegramLinkToken,
    TelegramNotificationLog,
    User,
    UserNotificationPreference,
    UserTelegramLink,
    Workspace,
    WorkspaceMember,
)
from plane.license.api.serializers.configuration import MASKED_SECRET_VALUE
from plane.license.models import Instance, InstanceAdmin, InstanceConfiguration, TelegramSettings
from plane.license.utils.encryption import decrypt_data, encrypt_data
from plane.notifications.telegram_service import (
    ensure_webhook_secret,
    hash_link_token,
    invalidate_telegram_policy,
)


@pytest.mark.contract
@pytest.mark.django_db
def test_user_notification_preferences_defaults_and_mass_assignment_blocked(session_client, create_user):
    res = session_client.get("/api/users/me/notification-preferences/")
    assert res.status_code == 200
    data = res.json()
    # Email ON by default, Telegram OFF by default
    assert data["email_enabled"] is True
    assert data["telegram_enabled"] is False
    assert data["email_preferences"]["events"]["mention"] is True

    # Attempt mass-assignment of foreign user field -> must be rejected
    other_user = User.objects.create(email="other@gizmo.so", username="other_user")
    bad_res = session_client.patch(
        "/api/users/me/notification-preferences/",
        {"user": str(other_user.id), "email_enabled": False},
        format="json",
    )
    assert bad_res.status_code == 400

    # Valid flexible update syncs legacy fields
    ok_res = session_client.patch(
        "/api/users/me/notification-preferences/",
        {
            "email_preferences": {
                "events": {"comment": False, "assigned": True},
                "delivery_mode": "immediate",
                "quiet_hours": {"enabled": True, "start": "23:00", "end": "07:00", "mute": True},
            }
        },
        format="json",
    )
    assert ok_res.status_code == 200
    updated = ok_res.json()
    assert updated["comment"] is False
    assert updated["email_preferences"]["events"]["comment"] is False
    assert updated["email_preferences"]["delivery_mode"] == "immediate"


@pytest.mark.contract
@pytest.mark.django_db
def test_telegram_link_flow_webhook_auth_and_anti_hijack(session_client, create_user):
    tg = TelegramSettings.load()
    tg.enabled = True
    tg.bot_token_encrypted = encrypt_data("123456789:AAEhBOweik6ad9r_QXMENQjCr1234567890")
    tg.bot_username = "gizmo_test_bot"
    tg.delivery_mode = "webhook"
    tg.save()
    secret = ensure_webhook_secret(tg)
    invalidate_telegram_policy()

    # Generate link token
    link_res = session_client.post("/api/users/me/telegram/link/", {}, format="json")
    assert link_res.status_code == 201
    raw_token = link_res.json()["token"]
    assert link_res.json()["deep_link"] == f"https://t.me/gizmo_test_bot?start={raw_token}"
    # Only SHA-256 hash stored in DB
    db_token = TelegramLinkToken.objects.get(user=create_user)
    assert db_token.token_hash == hash_link_token(raw_token)
    assert raw_token not in db_token.token_hash

    anon = APIClient()
    # Webhook with missing/wrong secret -> 403
    bad_wh = anon.post(
        "/api/integrations/telegram/webhook/",
        {"message": {"chat": {"id": 9001, "type": "private"}, "from": {"id": 9001}, "text": f"/start {raw_token}"}},
        format="json",
        HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="wrong-secret",
    )
    assert bad_wh.status_code == 403
    assert not UserTelegramLink.objects.filter(user=create_user).exists()

    # Group chat update is ignored even with valid secret
    with patch("plane.notifications.telegram_service.get_bot_client", return_value=None):
        group_wh = anon.post(
            "/api/integrations/telegram/webhook/",
            {"message": {"chat": {"id": -1001, "type": "group"}, "from": {"id": 9001}, "text": f"/start {raw_token}"}},
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret,
        )
        assert group_wh.status_code == 200
        assert not UserTelegramLink.objects.filter(user=create_user).exists()

    # Valid private chat links account and keeps telegram_enabled=False by default
    with patch("plane.notifications.telegram_client.TelegramBotClient.send_message", return_value={"message_id": 1}):
        ok_wh = anon.post(
            "/api/integrations/telegram/webhook/",
            {
                "message": {
                    "chat": {"id": 9001, "type": "private"},
                    "from": {"id": 9001, "username": "alice_tg", "first_name": "Alice"},
                    "text": f"/start {raw_token}",
                }
            },
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret,
        )
    assert ok_wh.status_code == 200
    link = UserTelegramLink.objects.get(user=create_user)
    assert link.telegram_user_id == 9001
    assert link.telegram_username == "alice_tg"
    pref = UserNotificationPreference.objects.get(user=create_user)
    assert pref.telegram_enabled is False

    # Reusing the same token must fail (single-use) and another user cannot hijack telegram_user_id 9001
    other_user = User.objects.create(email="bob@gizmo.so", username="bob_user")
    other_client = APIClient()
    other_client.force_authenticate(user=other_user)
    bob_token = other_client.post("/api/users/me/telegram/link/", {}, format="json").json()["token"]
    with patch("plane.notifications.telegram_client.TelegramBotClient.send_message", return_value={"message_id": 2}):
        hijack_wh = anon.post(
            "/api/integrations/telegram/webhook/",
            {
                "message": {
                    "chat": {"id": 9001, "type": "private"},
                    "from": {"id": 9001, "username": "alice_tg"},
                    "text": f"/start {bob_token}",
                }
            },
            format="json",
            HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN=secret,
        )
    assert hijack_wh.status_code == 200
    assert not UserTelegramLink.objects.filter(user=other_user).exists()

    # Unlink removes binding and disables telegram_enabled
    pref.telegram_enabled = True
    pref.save(update_fields=["telegram_enabled"])
    with patch("plane.notifications.telegram_client.TelegramBotClient.send_message", return_value={"message_id": 3}):
        del_res = session_client.delete("/api/users/me/telegram/")
    assert del_res.status_code == 200
    assert not UserTelegramLink.objects.filter(user=create_user).exists()
    pref.refresh_from_db()
    assert pref.telegram_enabled is False


@pytest.mark.contract
@pytest.mark.django_db
def test_instance_configuration_masks_encrypted_secrets(create_user):
    instance = Instance.objects.create(instance_name="Test", instance_id="inst-1", current_version="1.2.3")
    InstanceAdmin.objects.create(instance=instance, user=create_user, role=20)
    cfg = InstanceConfiguration.objects.create(
        key="EMAIL_HOST_PASSWORD",
        value=encrypt_data("super-secret-smtp-pass"),
        category="SMTP",
        is_encrypted=True,
    )

    client = APIClient()
    client.force_authenticate(user=create_user)
    res = client.get("/api/instances/configurations/")
    assert res.status_code == 200
    assert res["Cache-Control"] == "no-store"
    item = next(row for row in res.json() if row["key"] == "EMAIL_HOST_PASSWORD")
    assert item["value"] == MASKED_SECRET_VALUE
    assert item["is_secret_set"] is True
    assert "super-secret-smtp-pass" not in res.content.decode()

    # Submitting masked placeholder preserves existing ciphertext
    patch_res = client.patch(
        "/api/instances/configurations/",
        {"EMAIL_HOST_PASSWORD": MASKED_SECRET_VALUE},
        format="json",
    )
    assert patch_res.status_code == 200
    cfg.refresh_from_db()

    assert decrypt_data(cfg.value) == "super-secret-smtp-pass"


@pytest.mark.contract
@pytest.mark.django_db
def test_god_mode_telegram_proxy_settings_and_verify(create_user):
    instance = Instance.objects.create(instance_name="Test", instance_id="inst-tg-proxy", current_version="1.2.3")
    InstanceAdmin.objects.create(instance=instance, user=create_user, role=20)

    admin_client = APIClient()
    admin_client.force_authenticate(user=create_user)

    token = "123456789:AAEhBOweik6ad9r_QXMENQjCr1234567890"
    proxy = "socks5://proxy_user:proxy_secret_pw@127.0.0.1:1080"

    # Invalid proxy scheme is rejected with 400
    bad_res = admin_client.patch(
        "/api/instances/telegram/",
        {"proxy_url": "ftp://127.0.0.1:21"},
        format="json",
    )
    assert bad_res.status_code == 400

    # Save bot_token + proxy_url together: verification uses the supplied proxy_url
    init_calls = []

    def fake_get_me(self):
        init_calls.append(self._proxy_url)
        return {"id": 42, "username": "gizmo_proxy_bot", "first_name": "Gizmo Proxy Bot", "can_join_groups": False}

    with (
        patch("plane.notifications.telegram_client.TelegramBotClient.get_me", autospec=True, side_effect=fake_get_me),
        patch(
            "plane.notifications.telegram_client.TelegramBotClient.get_webhook_info",
            return_value={"url": "", "pending_update_count": 0, "last_error_message": ""},
        ),
    ):
        save_res = admin_client.patch(
            "/api/instances/telegram/",
            {"bot_token": token, "proxy_url": proxy, "enabled": True},
            format="json",
        )
        assert save_res.status_code == 200
        assert init_calls == [proxy]
        body = save_res.json()
        assert body["settings"]["has_proxy"] is True
        assert body["settings"]["proxy_url_masked"] == "socks5://••••••@127.0.0.1:1080"
        assert "proxy_secret_pw" not in save_res.content.decode()

        tg = TelegramSettings.load()
        assert decrypt_data(tg.proxy_url_encrypted) == proxy

        # Verify endpoint supports candidate proxy_url and reports proxy_used=True
        candidate_proxy = "https://cand_u:cand_pw@proxy.example.com:8443"
        verify_res = admin_client.post(
            "/api/instances/telegram/verify/",
            {"proxy_url": candidate_proxy},
            format="json",
        )
        assert verify_res.status_code == 200
        assert verify_res.json()["proxy_used"] is True
        assert init_calls[-1] == candidate_proxy
        assert "cand_pw" not in verify_res.content.decode()

    # Clear proxy_url removes encrypted proxy from DB
    clear_res = admin_client.patch(
        "/api/instances/telegram/",
        {"clear_proxy_url": True},
        format="json",
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["settings"]["has_proxy"] is False
    assert clear_res.json()["settings"]["proxy_url_masked"] == ""
    tg.refresh_from_db()
    assert tg.proxy_url_encrypted == ""


@pytest.mark.contract
@pytest.mark.django_db
def test_cloudflare_worker_mode_admin_setup_and_bot_actions(create_user):
    instance = Instance.objects.create(instance_name="Test", instance_id="inst-tg-cf", current_version="1.2.3")
    InstanceAdmin.objects.create(instance=instance, user=create_user, role=20)

    admin_client = APIClient()
    admin_client.force_authenticate(user=create_user)

    # 1. Generate Worker secrets (returned once, stored encrypted)
    sec_res = admin_client.post("/api/instances/telegram/worker-secrets/", {}, format="json")
    assert sec_res.status_code == 200
    sec_data = sec_res.json()
    api_key = sec_data["tracker_api_key"]
    assert len(api_key) == 64
    assert len(sec_data["tracker_hmac_secret"]) == 64

    # 2. Enable cloudflare_worker mode without bot_token
    enable_res = admin_client.patch(
        "/api/instances/telegram/",
        {
            "delivery_mode": "cloudflare_worker",
            "worker_url": "https://gizmo-bot.example.workers.dev",
            "bot_username": "gizmo_cf_bot",
            "enabled": True,
        },
        format="json",
    )
    assert enable_res.status_code == 200
    assert enable_res.json()["active"] is True
    assert enable_res.json()["settings"]["delivery_mode"] == "cloudflare_worker"
    assert enable_res.json()["settings"]["has_bot_token"] is False

    # 3. Verify via Worker (mocked CloudflareWorkerClient)
    with (
        patch("plane.license.api.views.notifications.CloudflareWorkerClient.check_health", return_value={"ok": True}),
        patch(
            "plane.license.api.views.notifications.CloudflareWorkerClient.verify_bot",
            return_value={
                "ok": True,
                "bot": {"id": 999, "username": "gizmo_cf_bot", "first_name": "Gizmo CF", "can_join_groups": False},
                "webhook": {"url": "https://gizmo-bot.example.workers.dev/webhooks/telegram", "pending_update_count": 0, "last_error_message": ""},
            },
        ),
    ):
        v_res = admin_client.post("/api/instances/telegram/verify/", {}, format="json")
        assert v_res.status_code == 200
        assert v_res.json()["via_worker"] is True
        assert v_res.json()["bot"]["username"] == "gizmo_cf_bot"

    # 4. Worker action endpoint requires valid Bearer key & chat_id == telegram_user_id
    worker_client = APIClient()
    unauth = worker_client.post(
        "/internal/bot/action",
        {"telegram_user_id": 5001, "chat_id": 5001, "update_id": 1, "action": "list_issues"},
        format="json",
    )
    assert unauth.status_code == 401

    mismatch = worker_client.post(
        "/internal/bot/action",
        {"telegram_user_id": 5001, "chat_id": 9999, "update_id": 2, "action": "list_issues"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
    )
    assert mismatch.status_code == 400

    # 5. Link flow with Idempotency-Key + conflict detection
    user_client = APIClient()
    user_client.force_authenticate(user=create_user)
    token_res = user_client.post("/api/users/me/telegram/link/", {}, format="json")
    assert token_res.status_code == 201
    link_code = token_res.json()["token"]
    assert len(link_code) == 43

    link_payload = {
        "telegram_user_id": 5001,
        "chat_id": 5001,
        "update_id": 10,
        "action": "link",
        "code": link_code,
    }
    res_link1 = worker_client.post(
        "/internal/bot/action",
        link_payload,
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
        HTTP_IDEMPOTENCY_KEY="tg:10",
    )
    assert res_link1.status_code == 200
    assert res_link1.json() == {"kind": "linked"}

    # Replay same Idempotency-Key & payload returns identical cached response
    res_link_replay = worker_client.post(
        "/internal/bot/action",
        link_payload,
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
        HTTP_IDEMPOTENCY_KEY="tg:10",
    )
    assert res_link_replay.status_code == 200
    assert res_link_replay.json() == {"kind": "linked"}

    # Reusing same Idempotency-Key with different parameters returns 409
    res_conflict = worker_client.post(
        "/internal/bot/action",
        {**link_payload, "action": "unlink"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
        HTTP_IDEMPOTENCY_KEY="tg:10",
    )
    assert res_conflict.status_code == 409

    # 6. ACL isolation on list_issues and get_issue
    ws = Workspace.objects.create(name="WS", slug="ws-cf", owner=create_user)
    WorkspaceMember.objects.create(workspace=ws, member=create_user, role=15, is_active=True)
    proj_allowed = Project.objects.create(name="Allowed", identifier="ALW", workspace=ws, created_by=create_user)
    ProjectMember.objects.create(workspace=ws, project=proj_allowed, member=create_user, role=15, is_active=True)
    state = State.objects.create(name="Todo", group="unstarted", workspace=ws, project=proj_allowed)
    allowed_issue = Issue.objects.create(name="Visible task", workspace=ws, project=proj_allowed, state=state, created_by=create_user)
    IssueAssignee.objects.create(workspace=ws, project=proj_allowed, issue=allowed_issue, assignee=create_user)

    proj_hidden = Project.objects.create(name="Hidden", identifier="HID", workspace=ws, created_by=create_user)
    hidden_state = State.objects.create(name="Todo", group="unstarted", workspace=ws, project=proj_hidden)
    Issue.objects.create(name="Secret task", workspace=ws, project=proj_hidden, state=hidden_state, created_by=create_user)

    list_res = worker_client.post(
        "/api/integrations/telegram/worker/action/",
        {"telegram_user_id": 5001, "chat_id": 5001, "update_id": 11, "action": "list_issues"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
    )
    assert list_res.status_code == 200
    assert len(list_res.json()["issues"]) == 1
    assert list_res.json()["issues"][0]["key"] == f"ALW-{allowed_issue.sequence_id}"

    forbidden_res = worker_client.post(
        "/internal/bot/action",
        {"telegram_user_id": 5001, "chat_id": 5001, "update_id": 12, "action": "get_issue", "issue_key": "HID-1"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
    )
    assert forbidden_res.status_code == 200
    assert forbidden_res.json() == {"kind": "not_found"}

    # 7. Unlink cancels pending outbox entries
    pending_log = TelegramNotificationLog.objects.create(receiver=create_user, state="pending", event_type="comment")
    unlink_res = worker_client.post(
        "/internal/bot/action",
        {"telegram_user_id": 5001, "chat_id": 5001, "update_id": 13, "action": "unlink"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {api_key}",
        HTTP_IDEMPOTENCY_KEY="tg:13",
    )
    assert unlink_res.status_code == 200
    assert unlink_res.json() == {"kind": "unlinked"}
    pending_log.refresh_from_db()
    assert pending_log.state == "cancelled"
    assert not UserTelegramLink.objects.filter(user=create_user).exists()
