# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from smtplib import SMTPAuthenticationError, SMTPRecipientsRefused
from unittest.mock import MagicMock, patch

import pytest
from django.core.mail import EmailMultiAlternatives
from rest_framework.test import APIClient

from plane.db.models import User, UserTelegramLink
from plane.license.models import (
    EmailNotificationSettings,
    Instance,
    InstanceAdmin,
    SmtpDeliveryLog,
    TelegramDeliveryLog,
    TelegramSettings,
)
from plane.notifications.cloudflare_worker_client import CloudflareWorkerClient
from plane.notifications.email_service import invalidate_email_notification_policy
from plane.notifications.smtp_logging_backend import LoggingSMTPEmailBackend
from plane.notifications.telegram_client import TelegramAPIError, TelegramBotClient
from plane.notifications.telegram_service import invalidate_telegram_policy


def _make_email_message(*, source: str = ""):
    msg = EmailMultiAlternatives(
        subject="[Gizmo] Тестовое уведомление задачи",
        body="Plain text body",
        from_email="Gizmo <noreply@gizmo.example>",
        to=["alice@gizmo.example"],
        cc=["bob@gizmo.example"],
        bcc=["audit@gizmo.example"],
        reply_to=["support@gizmo.example"],
    )
    msg.attach_alternative("<p>HTML <b>body</b></p>", "text/html")
    msg.attach("report.txt", b"hello-bytes", "text/plain")
    if source:
        msg._gizmo_source = source
    return msg


def _make_superadmin_client(user: User) -> APIClient:
    instance = Instance.objects.create(instance_name="Test", instance_id="inst-verbose-logs", current_version="1.2.3")
    InstanceAdmin.objects.create(instance=instance, user=user, role=20)
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.mark.contract
@pytest.mark.django_db
def test_smtp_logging_backend_disabled_logs_nothing():
    row = EmailNotificationSettings.load()
    row.verbose_logging_enabled = False
    row.save()
    invalidate_email_notification_policy()

    backend = LoggingSMTPEmailBackend(host="smtp.example.com", port=587, use_tls=True)
    msg = _make_email_message()

    with (
        patch.object(backend, "open", return_value=True),
        patch.object(backend, "_send", return_value=True),
        patch.object(backend, "close"),
    ):
        backend.connection = object()
        sent = backend.send_messages([msg])

    assert sent == 1
    assert SmtpDeliveryLog.objects.count() == 0


@pytest.mark.contract
@pytest.mark.django_db
def test_smtp_logging_backend_records_full_message_and_scrubs_secrets():
    row = EmailNotificationSettings.load()
    row.verbose_logging_enabled = True
    row.save()
    invalidate_email_notification_policy()

    backend = LoggingSMTPEmailBackend(
        host="smtp.example.com",
        port=587,
        username="mailer",
        password="super-secret-smtp-password",
        use_tls=True,
    )
    msg = _make_email_message(source="notification")

    # 1. Successful delivery records full sender, recipients, text, HTML, attachments, and metadata
    with (
        patch.object(backend, "open", return_value=True),
        patch.object(backend, "_send", return_value=True),
        patch.object(backend, "close"),
    ):
        backend.connection = object()
        sent = backend.send_messages([msg])

    assert sent == 1
    log = SmtpDeliveryLog.objects.get()
    assert log.status == "sent"
    assert log.from_email == "Gizmo <noreply@gizmo.example>"
    assert log.to_emails == ["alice@gizmo.example"]
    assert log.cc_emails == ["bob@gizmo.example"]
    assert log.bcc_emails == ["audit@gizmo.example"]
    assert log.reply_to == ["support@gizmo.example"]
    assert log.body_text == "Plain text body"
    assert log.body_html == "<p>HTML <b>body</b></p>"
    assert log.attachments == [{"filename": "report.txt", "content_type": "text/plain", "size_bytes": 11}]
    assert log.source == "notification"
    assert log.smtp_host == "smtp.example.com"
    assert log.smtp_port == 587
    assert log.use_tls is True
    assert log.use_ssl is False
    assert log.duration_ms is not None

    # 2. Per-message SMTP error records failed status and scrubs password
    with (
        patch.object(backend, "open", return_value=True),
        patch.object(
            backend,
            "_send",
            side_effect=SMTPRecipientsRefused({"alice@gizmo.example": (550, b"bad super-secret-smtp-password")}),
        ),
        patch.object(backend, "close"),
    ):
        backend.connection = object()
        with pytest.raises(SMTPRecipientsRefused):
            backend.send_messages([msg])

    failed_log = SmtpDeliveryLog.objects.order_by("-created_at").first()
    assert failed_log is not None
    assert failed_log.status == "failed"
    assert "super-secret-smtp-password" not in failed_log.error_message
    assert "[REDACTED]" in failed_log.error_message

    # 3. Connection/auth error logs failure for every message in the batch
    msg2 = _make_email_message(source="auth")
    with patch.object(
        backend,
        "open",
        side_effect=SMTPAuthenticationError(535, b"auth failed for super-secret-smtp-password"),
    ):
        with pytest.raises(SMTPAuthenticationError):
            backend.send_messages([msg, msg2])

    assert SmtpDeliveryLog.objects.count() == 4
    for entry in SmtpDeliveryLog.objects.order_by("-created_at")[:2]:
        assert entry.status == "failed"
        assert "super-secret-smtp-password" not in entry.error_message

    # 4. Logging DB failure must never break SMTP delivery
    with (
        patch.object(backend, "open", return_value=True),
        patch.object(backend, "_send", return_value=True),
        patch.object(backend, "close"),
        patch("plane.license.models.SmtpDeliveryLog.objects.create", side_effect=RuntimeError("db down")),
    ):
        backend.connection = object()
        assert backend.send_messages([msg]) == 1


@pytest.mark.contract
@pytest.mark.django_db
def test_telegram_direct_and_worker_logging(create_user):
    token = "123456789:AAEhBOweik6ad9r_QXMENQjCr1234567890"
    proxy = "https://proxy_user:proxy_pass@proxy.example.com:8443"
    tg_settings = TelegramSettings.load()
    tg_settings.bot_username = "gizmo_log_bot"
    tg_settings.delivery_mode = "webhook"
    tg_settings.verbose_logging_enabled = False
    tg_settings.save()
    invalidate_telegram_policy()

    UserTelegramLink.objects.create(
        user=create_user,
        telegram_user_id=777001,
        telegram_chat_id=777001,
        telegram_username="alice_tg",
        first_name="Alice",
        is_active=True,
    )

    client = TelegramBotClient(token, proxy_url=proxy)

    # Disabled -> zero logs
    with patch.object(client, "_call", return_value={"message_id": 10}):
        client.send_message(chat_id=777001, text="<b>Hello</b>", event_type="system.test")
    assert TelegramDeliveryLog.objects.count() == 0

    # Enable verbose logging
    tg_settings.verbose_logging_enabled = True
    tg_settings.save()
    invalidate_telegram_policy()

    # Direct send success
    with patch.object(client, "_call", return_value={"message_id": 42}):
        client.send_message(chat_id=777001, text="<b>Привет</b>, задача обновлена", event_type="state_change")

    sent_log = TelegramDeliveryLog.objects.get()
    assert sent_log.status == "sent"
    assert sent_log.bot_username == "gizmo_log_bot"
    assert sent_log.chat_id == 777001
    assert sent_log.recipient_email == create_user.email
    assert sent_log.recipient_username == "alice_tg"
    assert sent_log.event_type == "state_change"
    assert sent_log.telegram_message_id == 42
    assert sent_log.http_status == 200
    assert sent_log.proxy_used is True
    assert "Привет" in sent_log.message_text

    # Direct send error redacts bot token and proxy credentials
    err = TelegramAPIError(
        f"POST https://api.telegram.org/bot{token}/sendMessage via {proxy} failed",
        status_code=403,
        error_code=403,
    )
    with patch.object(client, "_call", side_effect=err):
        with pytest.raises(TelegramAPIError):
            client.send_message(chat_id=777001, text="Secret message", event_type="comment")

    failed_log = TelegramDeliveryLog.objects.order_by("-created_at").first()
    assert failed_log is not None
    assert failed_log.status == "failed"
    assert failed_log.http_status == 403
    assert failed_log.error_code == 403
    assert token not in failed_log.error_message
    assert "proxy_pass" not in failed_log.error_message

    # Cloudflare Worker outcomes: sent, retry, dead, auth_error
    worker = CloudflareWorkerClient("https://gizmo-bot.example.workers.dev", "hmac-super-secret-value")

    for http_code, body, expected_status in (
        (200, {"status": "sent"}, "sent"),
        (429, {"status": "retry"}, "retry"),
        (422, {"status": "blocked"}, "dead"),
        (401, {"error": "bad sig"}, "auth_error"),
    ):
        fake_response = MagicMock()
        fake_response.status_code = http_code
        fake_response.headers = {"Content-Type": "application/json"}
        fake_response.json.return_value = body
        with patch("plane.notifications.cloudflare_worker_client.requests.Session.post", return_value=fake_response):
            result = worker.send_event(
                delivery_id=f"dlv-{http_code}",
                event_type="issue.comment",
                chat_id=777001,
                issue_key="TRACKER-7",
                title="Verbose logs",
                details="Check message content",
            )
        assert result.outcome == expected_status

    worker_logs = list(TelegramDeliveryLog.objects.filter(delivery_mode="cloudflare_worker"))
    assert {entry.status for entry in worker_logs} == {"sent", "retry", "dead", "auth_error"}
    for entry in worker_logs:
        assert "TRACKER-7" in entry.message_text
        assert "hmac-super-secret-value" not in str(entry.payload)
        assert "hmac-super-secret-value" not in entry.error_message


@pytest.mark.contract
@pytest.mark.django_db
def test_god_mode_verbose_log_endpoints_permissions_filters_and_clear(create_user):
    non_admin = APIClient()
    non_admin.force_authenticate(user=create_user)
    assert non_admin.get("/api/instances/email-notifications/logs/").status_code == 403
    assert non_admin.delete("/api/instances/email-notifications/logs/").status_code == 403
    assert non_admin.get("/api/instances/telegram/logs/").status_code == 403
    assert non_admin.delete("/api/instances/telegram/logs/").status_code == 403

    super_user = User.objects.create(email="root@gizmo.example", username="root_admin")
    admin = _make_superadmin_client(super_user)

    # Toggle verbose logging via PATCH
    smtp_patch = admin.patch(
        "/api/instances/email-notifications/",
        {"verbose_logging_enabled": True},
        format="json",
    )
    assert smtp_patch.status_code == 200
    assert smtp_patch.json()["settings"]["verbose_logging_enabled"] is True

    tg_patch = admin.patch(
        "/api/instances/telegram/",
        {"verbose_logging_enabled": True},
        format="json",
    )
    assert tg_patch.status_code == 200
    assert tg_patch.json()["settings"]["verbose_logging_enabled"] is True

    smtp_sent = SmtpDeliveryLog.objects.create(
        status="sent",
        from_email="noreply@gizmo.example",
        to_emails=["alice@gizmo.example"],
        recipients_text="alice@gizmo.example",
        subject="Welcome Alice",
        body_text="Hello Alice!",
        body_html="<p>Hello Alice!</p>",
        source="auth",
    )
    SmtpDeliveryLog.objects.create(
        status="failed",
        from_email="noreply@gizmo.example",
        to_emails=["bob@gizmo.example"],
        recipients_text="bob@gizmo.example",
        subject="Broken mail",
        error_message="SMTP 550 rejected",
        source="notification",
    )

    list_res = admin.get("/api/instances/email-notifications/logs/?status=sent&q=Alice")
    assert list_res.status_code == 200
    assert list_res["Cache-Control"] == "no-store"
    body = list_res.json()
    assert body["verbose_logging_enabled"] is True
    assert body["counts"] == {"total": 2, "sent": 1, "failed": 1}
    assert body["total"] == 1
    assert body["results"][0]["id"] == str(smtp_sent.id)

    detail_res = admin.get(f"/api/instances/email-notifications/logs/{smtp_sent.id}/")
    assert detail_res.status_code == 200
    assert detail_res["Cache-Control"] == "no-store"
    assert detail_res.json()["body_html"] == "<p>Hello Alice!</p>"

    clear_res = admin.delete("/api/instances/email-notifications/logs/")
    assert clear_res.status_code == 200
    assert clear_res.json()["deleted"] == 2
    assert SmtpDeliveryLog.objects.count() == 0

    tg_entry = TelegramDeliveryLog.objects.create(
        status="retry",
        delivery_mode="cloudflare_worker",
        bot_username="gizmo_bot",
        chat_id=12345,
        recipient_email="alice@gizmo.example",
        recipient_username="alice_tg",
        event_type="issue.comment",
        message_text="Comment body preview",
        payload={"type": "issue.comment"},
        http_status=429,
        error_message="Rate limited",
    )
    tg_list = admin.get("/api/instances/telegram/logs/?status=retry&delivery_mode=cloudflare_worker&q=12345")
    assert tg_list.status_code == 200
    assert tg_list["Cache-Control"] == "no-store"
    tg_data = tg_list.json()
    assert tg_data["total"] == 1
    assert tg_data["counts"]["retry"] == 1
    assert tg_data["results"][0]["id"] == str(tg_entry.id)

    tg_detail = admin.get(f"/api/instances/telegram/logs/{tg_entry.id}/")
    assert tg_detail.status_code == 200
    assert tg_detail.json()["message_text"] == "Comment body preview"

    tg_clear = admin.delete("/api/instances/telegram/logs/")
    assert tg_clear.status_code == 200
    assert tg_clear.json()["deleted"] == 1
    assert TelegramDeliveryLog.objects.count() == 0
