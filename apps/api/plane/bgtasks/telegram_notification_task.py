# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Celery tasks for Telegram notification delivery, batching, polling, and log cleanup."""

# Python imports
import logging
import os
from datetime import timedelta

# Third party imports
from celery import shared_task
from django.db.models import Q
from django.utils import timezone

# Module imports
from plane.db.models import Project, ProjectMember, TelegramNotificationLog, User, UserTelegramLink, Workspace, WorkspaceMember
from plane.license.models import TELEGRAM_DELIVERY_MODE_POLLING, TelegramSettings
from plane.notifications.email_service import resolve_base_url
from plane.notifications.preferences import get_or_create_preference, normalize_channel_preferences
from plane.notifications.telegram_client import TelegramAPIError, redact_bot_token
from plane.notifications.telegram_service import (
    check_telegram_rate_limit,
    format_issue_telegram_message,
    format_time_budget_telegram_message,
    get_bot_client,
    get_telegram_policy,
    handle_telegram_update,
)
from plane.settings.redis import redis_instance
from plane.utils.exception_logger import log_exception

logger = logging.getLogger("plane.worker")

MAX_CONSECUTIVE_FAILURES_BEFORE_DEACTIVATE = 5


def _acquire_lock(lock_id: str, expire_time: int = 120) -> bool:
    try:
        return bool(redis_instance().set(lock_id, "true", nx=True, ex=expire_time))
    except Exception:
        return True


def _release_lock(lock_id: str) -> None:
    try:
        redis_instance().delete(lock_id)
    except Exception:
        pass


def _recipient_still_has_access(receiver: User, workspace_id, project_id) -> bool:
    if not receiver or not receiver.is_active:
        return False
    is_ws_admin = False
    if workspace_id:
        if not Workspace.objects.filter(pk=workspace_id, deleted_at__isnull=True).exists():
            return False
        ws_member = (
            WorkspaceMember.objects.filter(
                workspace_id=workspace_id,
                member_id=receiver.id,
                is_active=True,
                role__gte=5,
            )
            .values_list("role", "is_instance_admin_access")
            .first()
        )
        if ws_member is None:
            return False
        role, is_hidden_admin = ws_member
        is_ws_admin = role == 20 and not is_hidden_admin
    if project_id:
        if not Project.objects.filter(pk=project_id, deleted_at__isnull=True).exists():
            return False
        if is_ws_admin:
            return True
        return ProjectMember.objects.filter(
            project_id=project_id,
            member_id=receiver.id,
            is_active=True,
        ).exists()
    return True


@shared_task
def stack_telegram_notification():
    """Every 5 minutes: batch pending Telegram notifications per (receiver, entity) and dispatch."""
    policy = get_telegram_policy()
    if not policy.get("active"):
        return

    now = timezone.now()
    rows = list(
        TelegramNotificationLog.objects.filter(processed_at__isnull=True)
        .filter(Q(deliver_after__isnull=True) | Q(deliver_after__lte=now))
        .order_by("receiver_id", "created_at")
        .values("id", "receiver_id", "entity_name", "entity_identifier")[:2000]
    )
    if not rows:
        return

    all_ids = [r["id"] for r in rows]
    TelegramNotificationLog.objects.filter(pk__in=all_ids).update(processed_at=now)

    grouped: dict[tuple[str, str, str], list[str]] = {}
    for row in rows:
        key = (
            str(row["receiver_id"]),
            str(row["entity_name"] or "issue"),
            str(row["entity_identifier"] or ""),
        )
        grouped.setdefault(key, []).append(str(row["id"]))

    for (receiver_id, _entity_name, _entity_id), log_ids in grouped.items():
        send_telegram_notification_batch.delay(
            receiver_id=receiver_id,
            telegram_notification_ids=log_ids,
        )


@shared_task(bind=True, max_retries=3)
def send_telegram_notification_batch(self, receiver_id, telegram_notification_ids):
    """Deliver a group of TelegramNotificationLog entries for a single receiver/entity."""
    policy = get_telegram_policy()
    if not policy.get("active"):
        return

    sorted_ids = sorted(str(i) for i in (telegram_notification_ids or []))
    if not sorted_ids:
        return
    lock_id = f"send_tg_notif_{receiver_id}_{'_'.join(sorted_ids)[:120]}"
    if not _acquire_lock(lock_id):
        return

    try:
        rows = list(
            TelegramNotificationLog.objects.filter(
                pk__in=sorted_ids,
                receiver_id=receiver_id,
                sent_at__isnull=True,
            ).order_by("created_at")
        )
        if not rows:
            return

        receiver = User.objects.filter(pk=receiver_id).first()
        link = UserTelegramLink.objects.filter(user_id=receiver_id, is_active=True).first()
        if receiver is None or link is None:
            return

        pref = get_or_create_preference(receiver_id)
        if not pref.telegram_enabled:
            return

        # Filter out entries whose workspace/project access has been revoked since enqueue
        valid_rows = [
            row for row in rows if _recipient_still_has_access(receiver, row.workspace_id, row.project_id)
        ]
        if not valid_rows:
            return

        if not check_telegram_rate_limit(receiver_id, policy.get("rate_limit_per_user_per_minute", 20)):
            TelegramNotificationLog.objects.filter(pk__in=[r.id for r in valid_rows]).update(
                error_message="Per-user Telegram rate limit reached"
            )
            return

        client = get_bot_client()
        if client is None:
            return

        tg_cfg = normalize_channel_preferences(pref.telegram_preferences, "telegram")
        include_comment_body = bool(
            policy.get("include_comment_body_allowed", True) and tg_cfg.get("include_comment_body", True)
        )
        include_link = bool(tg_cfg.get("include_link", True))

        first = valid_rows[0]
        base_url = resolve_base_url(
            issue_id=first.entity_identifier if first.entity_name == "issue" else None
        )

        if first.entity_name == "issue":
            message_html = format_issue_telegram_message(
                entries=[r.data or {} for r in valid_rows],
                base_url=base_url,
                include_comment_body=include_comment_body,
                include_link=include_link,
            )
        else:
            message_html = format_time_budget_telegram_message(
                data=first.data or {},
                base_url=base_url,
                include_link=include_link,
            )

        try:
            client.send_message(
                chat_id=link.telegram_chat_id,
                text=message_html,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except TelegramAPIError as exc:
            safe_error = redact_bot_token(exc.description)[:500]
            if exc.error_code == 429 and exc.retry_after:
                countdown = min(max(int(exc.retry_after), 1), 120)
                _release_lock(lock_id)
                raise self.retry(exc=exc, countdown=countdown)

            if exc.is_blocked_or_unreachable_chat:
                link.is_active = False
                link.last_error = safe_error
                link.consecutive_failures = min(link.consecutive_failures + 1, 100)
                link.save(update_fields=["is_active", "last_error", "consecutive_failures", "updated_at"])
            else:
                link.consecutive_failures = min(link.consecutive_failures + 1, 100)
                link.last_error = safe_error
                if link.consecutive_failures >= MAX_CONSECUTIVE_FAILURES_BEFORE_DEACTIVATE:
                    link.is_active = False
                link.save(update_fields=["is_active", "last_error", "consecutive_failures", "updated_at"])

            TelegramNotificationLog.objects.filter(pk__in=[r.id for r in valid_rows]).update(
                error_message=safe_error
            )
            return

        now = timezone.now()
        TelegramNotificationLog.objects.filter(pk__in=[r.id for r in valid_rows]).update(
            sent_at=now,
            error_message="",
        )
        link.last_notified_at = now
        link.last_error = ""
        link.consecutive_failures = 0
        link.save(update_fields=["last_notified_at", "last_error", "consecutive_failures", "updated_at"])
    except Exception as exc:
        if getattr(exc, "__class__", None).__name__ == "Retry":
            raise
        log_exception(exc)
    finally:
        _release_lock(lock_id)


@shared_task
def poll_telegram_updates():
    """Periodic poller (for local / LAN instances where Telegram Webhook cannot reach HTTPS)."""
    row = TelegramSettings.load()
    if not row.enabled or row.delivery_mode != TELEGRAM_DELIVERY_MODE_POLLING:
        return

    lock_id = "telegram_bot_poll_lock"
    if not _acquire_lock(lock_id, expire_time=55):
        return

    try:
        client = get_bot_client()
        if client is None:
            return
        updates = client.get_updates(offset=row.last_polling_offset, timeout=0, limit=50)
        if not updates:
            return
        for upd in updates:
            upd_id = upd.get("update_id")
            if isinstance(upd_id, int) and upd_id + 1 > row.last_polling_offset:
                row.last_polling_offset = upd_id + 1
                row.save(update_fields=["last_polling_offset", "updated_at"])
            try:
                handle_telegram_update(upd)
            except Exception as exc:
                logger.warning("Error processing polled Telegram update: %s", redact_bot_token(exc))
    except TelegramAPIError as exc:
        logger.warning("Telegram getUpdates failed: %s", redact_bot_token(exc))
    except Exception as exc:
        log_exception(exc)
    finally:
        _release_lock(lock_id)


@shared_task
def delete_telegram_notification_logs():
    """Daily cleanup of old Telegram notification logs."""
    days = int(os.environ.get("HARD_DELETE_AFTER_DAYS", 30))
    cutoff = timezone.now() - timedelta(days=days)
    TelegramNotificationLog.objects.filter(
        Q(sent_at__lte=cutoff) | Q(sent_at__isnull=True, created_at__lte=cutoff)
    ).delete()
