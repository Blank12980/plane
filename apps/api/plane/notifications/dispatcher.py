# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unified notification channel router for Email (SMTP) and Telegram."""

# Python imports
import logging

# Django imports
from django.utils import timezone

# Module imports
from plane.db.models import EmailNotificationLog, State, TelegramNotificationLog, User, UserTelegramLink
from plane.notifications.email_service import get_email_notification_policy
from plane.notifications.preferences import evaluate_channel_delivery, get_or_create_preference
from plane.notifications.telegram_service import get_telegram_policy

logger = logging.getLogger("plane.worker")


def classify_issue_activity_event(
    *,
    field: str | None,
    new_identifier=None,
    project_id=None,
    recipient_id=None,
    is_mention: bool = False,
) -> tuple[str, bool]:
    """Return (event_type, is_completed_state) for an issue activity."""
    if is_mention or field == "mention":
        return "mention", False
    if field == "comment":
        return "comment", False
    if field == "state":
        is_completed = False
        if new_identifier and project_id:
            is_completed = State.objects.filter(
                project_id=project_id,
                pk=new_identifier,
                group="completed",
            ).exists()
        return "state_change", is_completed
    if field == "assignees":
        if recipient_id and new_identifier and str(new_identifier) == str(recipient_id):
            return "assigned", False
        return "property_change", False
    return "property_change", False


def build_issue_payload(*, issue, project, activity: dict, actor_name: str = "", comment_stripped: str = "", event_type: str = "", field_override: str | None = None) -> dict:
    return {
        "event_type": event_type,
        "actor_name": actor_name,
        "issue": {
            "id": str(issue.id),
            "name": str(issue.name),
            "identifier": str(project.identifier),
            "project_id": str(project.id),
            "project_name": str(project.name),
            "workspace_id": str(project.workspace_id),
            "workspace_slug": str(project.workspace.slug),
            "sequence_id": issue.sequence_id,
            "state_name": issue.state.name if issue.state_id else "",
            "state_group": issue.state.group if issue.state_id else "",
        },
        "issue_activity": {
            "id": str(activity.get("id") or ""),
            "verb": str(activity.get("verb") or ""),
            "field": str(field_override or activity.get("field") or ""),
            "actor": str(activity.get("actor_id") or ""),
            "new_value": str(activity.get("new_value") if activity.get("new_value") is not None else ""),
            "old_value": str(activity.get("old_value") if activity.get("old_value") is not None else ""),
            "issue_comment": str(comment_stripped or ""),
            "old_identifier": str(activity["old_identifier"]) if activity.get("old_identifier") else None,
            "new_identifier": str(activity["new_identifier"]) if activity.get("new_identifier") else None,
            "activity_time": str(activity.get("created_at") or timezone.now().isoformat()),
        },
    }


def route_issue_notification_for_recipient(
    *,
    recipient_id,
    actor_id,
    issue,
    project,
    event_type: str,
    is_completed_state: bool,
    relation: str,
    payload: dict,
    email_policy: dict,
    telegram_policy: dict,
    linked_telegram_user_ids: set[str],
    user_timezones: dict[str, str],
    email_logs_out: list,
    immediate_email_logs_out: list,
    telegram_logs_out: list,
    immediate_telegram_logs_out: list,
):
    """Evaluate Email and Telegram preferences for a single recipient and append log entries."""
    rec_key = str(recipient_id)
    pref = get_or_create_preference(recipient_id)
    tz_name = user_timezones.get(rec_key, "UTC")

    if email_policy.get("active"):
        send_email, deliver_after, mode = evaluate_channel_delivery(
            pref,
            channel="email",
            event_type=event_type,
            relation=relation,
            workspace_id=project.workspace_id,
            project_id=project.id,
            user_timezone=tz_name,
            is_completed_state=is_completed_state,
            allow_immediate=email_policy.get("allow_immediate_delivery", True),
        )
        if send_email:
            log_obj = EmailNotificationLog(
                triggered_by_id=actor_id,
                receiver_id=recipient_id,
                entity_identifier=issue.id,
                entity_name="issue",
                event_type=event_type,
                delivery_mode=mode,
                deliver_after=deliver_after,
                data=payload,
            )
            email_logs_out.append(log_obj)
            if mode == "immediate" and deliver_after is None:
                immediate_email_logs_out.append(log_obj)

    if telegram_policy.get("active") and rec_key in linked_telegram_user_ids:
        send_tg, deliver_after, mode = evaluate_channel_delivery(
            pref,
            channel="telegram",
            event_type=event_type,
            relation=relation,
            workspace_id=project.workspace_id,
            project_id=project.id,
            user_timezone=tz_name,
            is_completed_state=is_completed_state,
            allow_immediate=telegram_policy.get("allow_immediate_delivery", True),
        )
        if send_tg:
            tg_log = TelegramNotificationLog(
                triggered_by_id=actor_id,
                receiver_id=recipient_id,
                workspace_id=project.workspace_id,
                project_id=project.id,
                entity_identifier=issue.id,
                entity_name="issue",
                event_type=event_type,
                delivery_mode=mode,
                deliver_after=deliver_after,
                data=payload,
            )
            telegram_logs_out.append(tg_log)
            if mode == "immediate" and deliver_after is None:
                immediate_telegram_logs_out.append(tg_log)


def flush_immediate_notifications(immediate_email_logs: list, immediate_telegram_logs: list):
    """Trigger immediate Celery tasks; only mark processed_at if broker enqueue succeeds (no silent loss)."""
    now = timezone.now()

    if immediate_email_logs:
        from plane.bgtasks.email_notification_task import send_immediate_email_notifications

        grouped_email: dict[tuple[str, str], list[str]] = {}
        for row in immediate_email_logs:
            key = (str(row.receiver_id), str(row.entity_identifier))
            grouped_email.setdefault(key, []).append(str(row.id))
        for (receiver_id, entity_id), log_ids in grouped_email.items():
            EmailNotificationLog.objects.filter(pk__in=log_ids).update(processed_at=now)
            try:
                send_immediate_email_notifications.delay(
                    receiver_id=receiver_id,
                    entity_id=entity_id,
                    email_notification_ids=log_ids,
                )
            except Exception as exc:
                # Revert processed_at so the periodic beat task picks it up on recovery
                EmailNotificationLog.objects.filter(pk__in=log_ids).update(processed_at=None)
                logger.warning("Failed to enqueue immediate email task: %s", exc)

    if immediate_telegram_logs:
        from plane.bgtasks.telegram_notification_task import send_telegram_notification_batch

        grouped_tg: dict[tuple[str, str], list[str]] = {}
        for row in immediate_telegram_logs:
            key = (str(row.receiver_id), str(row.entity_identifier or ""))
            grouped_tg.setdefault(key, []).append(str(row.id))
        for (receiver_id, _entity_id), log_ids in grouped_tg.items():
            TelegramNotificationLog.objects.filter(pk__in=log_ids).update(processed_at=now)
            try:
                send_telegram_notification_batch.delay(
                    receiver_id=receiver_id,
                    telegram_notification_ids=log_ids,
                )
            except Exception as exc:
                TelegramNotificationLog.objects.filter(pk__in=log_ids).update(processed_at=None)
                logger.warning("Failed to enqueue immediate Telegram task: %s", exc)


def enqueue_time_budget_notifications(*, project, entity_name: str, entity_id, title: str, data: dict, recipient_ids: list):
    """Enqueue Email and Telegram notifications for a project/module time budget alert."""
    if not recipient_ids:
        return

    email_policy = get_email_notification_policy()
    telegram_policy = get_telegram_policy()
    if not email_policy.get("active") and not telegram_policy.get("active"):
        return

    user_tzs = dict(
        User.objects.filter(pk__in=recipient_ids).values_list("id", "user_timezone")
    )
    user_timezones = {str(uid): (tz or "UTC") for uid, tz in user_tzs.items()}
    linked_tg_ids = (
        {
            str(uid)
            for uid in UserTelegramLink.objects.filter(
                user_id__in=recipient_ids, is_active=True
            ).values_list("user_id", flat=True)
        }
        if telegram_policy.get("active")
        else set()
    )

    payload = {
        **(data or {}),
        "title": title,
        "event_type": "time_budget",
        "workspace_id": str(project.workspace_id),
        "workspace_slug": str(project.workspace.slug),
        "project_id": str(project.id),
        "project_name": str(project.name),
    }

    email_logs = []
    immediate_email_logs = []
    tg_logs = []
    immediate_tg_logs = []

    for rec_id in recipient_ids:
        rec_key = str(rec_id)
        pref = get_or_create_preference(rec_id)
        tz_name = user_timezones.get(rec_key, "UTC")

        if email_policy.get("active"):
            should_send, deliver_after, mode = evaluate_channel_delivery(
                pref,
                channel="email",
                event_type="time_budget",
                relation=None,
                workspace_id=project.workspace_id,
                project_id=project.id,
                user_timezone=tz_name,
                allow_immediate=email_policy.get("allow_immediate_delivery", True),
            )
            if should_send:
                row = EmailNotificationLog(
                    triggered_by=None,
                    receiver_id=rec_id,
                    entity_identifier=entity_id,
                    entity_name=entity_name,
                    event_type="time_budget",
                    delivery_mode=mode,
                    deliver_after=deliver_after,
                    data=payload,
                )
                email_logs.append(row)
                if mode == "immediate" and deliver_after is None:
                    immediate_email_logs.append(row)

        if telegram_policy.get("active") and rec_key in linked_tg_ids:
            should_send, deliver_after, mode = evaluate_channel_delivery(
                pref,
                channel="telegram",
                event_type="time_budget",
                relation=None,
                workspace_id=project.workspace_id,
                project_id=project.id,
                user_timezone=tz_name,
                allow_immediate=telegram_policy.get("allow_immediate_delivery", True),
            )
            if should_send:
                row = TelegramNotificationLog(
                    triggered_by=None,
                    receiver_id=rec_id,
                    workspace_id=project.workspace_id,
                    project_id=project.id,
                    entity_identifier=entity_id,
                    entity_name=entity_name,
                    event_type="time_budget",
                    delivery_mode=mode,
                    deliver_after=deliver_after,
                    data=payload,
                )
                tg_logs.append(row)
                if mode == "immediate" and deliver_after is None:
                    immediate_tg_logs.append(row)

    if email_logs:
        EmailNotificationLog.objects.bulk_create(email_logs, batch_size=100)
    if tg_logs:
        TelegramNotificationLog.objects.bulk_create(tg_logs, batch_size=100)

    flush_immediate_notifications(immediate_email_logs, immediate_tg_logs)
