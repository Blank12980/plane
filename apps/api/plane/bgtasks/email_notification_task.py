# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from datetime import datetime, timedelta
import logging
import uuid
from urllib.parse import urlparse

# Third party imports
from bs4 import BeautifulSoup
from celery import shared_task
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone
import nh3

# Module imports
from plane.db.models import EmailNotificationLog, Issue, Project, ProjectMember, User, WorkspaceMember
from plane.notifications.email_service import (
    build_smtp_connection,
    check_email_rate_limit,
    get_email_notification_policy,
    resolve_base_url,
    sanitize_header_value,
    send_time_budget_email,
)
from plane.settings.redis import redis_instance
from plane.utils.email import generate_plain_text_from_html
from plane.utils.exception_logger import log_exception

logger = logging.getLogger("plane.worker")

EMAIL_SAFE_HTML_TAGS = {
    "p",
    "br",
    "b",
    "strong",
    "i",
    "em",
    "u",
    "s",
    "del",
    "code",
    "pre",
    "blockquote",
    "ul",
    "ol",
    "li",
    "a",
    "span",
}
EMAIL_SAFE_HTML_ATTRS = {"a": {"href", "title"}}
EMAIL_SAFE_URL_SCHEMES = {"http", "https", "mailto"}
MAX_EMAIL_BATCH_ROWS = 2000


def remove_unwanted_characters(input_text):
    return sanitize_header_value(input_text)


def acquire_lock(lock_id, expire_time=300):
    redis_client = redis_instance()
    return redis_client.set(lock_id, "true", nx=True, ex=expire_time)


def release_lock(lock_id):
    try:
        redis_client = redis_instance()
        redis_client.delete(lock_id)
    except Exception:
        pass


def _is_safe_http_url(url: str | None) -> bool:
    if not url or not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _recipient_still_has_access(receiver: User, project: Project | None) -> bool:
    if not receiver or not receiver.is_active or not receiver.email:
        return False
    if project is None:
        return True
    if project.deleted_at is not None or project.workspace.deleted_at is not None:
        return False
    ws_member = (
        WorkspaceMember.objects.filter(
            workspace_id=project.workspace_id,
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
    # Active Workspace Admins (role 20) have access to all workspace projects (e.g. time budget alerts)
    if role == 20 and not is_hidden_admin:
        return True
    return ProjectMember.objects.filter(
        project_id=project.id,
        member_id=receiver.id,
        is_active=True,
    ).exists()


@shared_task
def stack_email_notification():
    policy = get_email_notification_policy()
    if not policy.get("active"):
        return

    now = timezone.now()
    interval_min = max(1, int(policy.get("batch_interval_minutes", 5)))
    # Honor configured batch_interval_minutes by flushing batched rows once they reach the window age
    # (or deferred quiet-hours rows whose deliver_after has passed).
    batch_cutoff = now - timedelta(minutes=interval_min)

    email_notifications = list(
        EmailNotificationLog.objects.filter(processed_at__isnull=True)
        .filter(
            Q(deliver_after__isnull=False, deliver_after__lte=now)
            | Q(deliver_after__isnull=True, created_at__lte=batch_cutoff)
        )
        .order_by("receiver", "created_at")
        .values()[:MAX_EMAIL_BATCH_ROWS]
    )
    if not email_notifications:
        return

    processed_notifications = []
    grouped: dict[tuple[str, str, str], list[dict]] = {}
    for row in email_notifications:
        key = (
            str(row.get("receiver_id")),
            str(row.get("entity_name") or "issue"),
            str(row.get("entity_identifier") or ""),
        )
        grouped.setdefault(key, []).append(row)
        processed_notifications.append(row.get("id"))

    EmailNotificationLog.objects.filter(pk__in=processed_notifications).update(processed_at=now)

    for (receiver_id, entity_name, entity_id), rows in grouped.items():
        log_ids = [str(r.get("id")) for r in rows]
        if entity_name == "issue" and entity_id:
            notification_data: dict[str, list[dict]] = {}
            for r in rows:
                actor_key = str(r.get("triggered_by_id") or "")
                if r.get("data"):
                    notification_data.setdefault(actor_key, []).append(r["data"])
            send_email_notification.delay(
                issue_id=entity_id,
                notification_data=notification_data,
                receiver_id=receiver_id,
                email_notification_ids=log_ids,
            )
        else:
            send_immediate_email_notifications.delay(
                receiver_id=receiver_id,
                entity_id=entity_id,
                email_notification_ids=log_ids,
            )


@shared_task
def send_immediate_email_notifications(receiver_id, entity_id, email_notification_ids):
    """Send immediate (or non-issue such as time_budget) email notifications for the given log IDs."""
    policy = get_email_notification_policy()
    if not policy.get("active"):
        return

    rows = list(
        EmailNotificationLog.objects.filter(
            pk__in=email_notification_ids,
            receiver_id=receiver_id,
            sent_at__isnull=True,
        ).order_by("created_at")
    )
    if not rows:
        return

    first = rows[0]
    if first.entity_name == "issue" and entity_id:
        notification_data: dict[str, list[dict]] = {}
        for row in rows:
            actor_key = str(row.triggered_by_id or "")
            if row.data:
                notification_data.setdefault(actor_key, []).append(row.data)
        send_email_notification(
            issue_id=entity_id,
            notification_data=notification_data,
            receiver_id=receiver_id,
            email_notification_ids=[str(r.id) for r in rows],
        )
        return

    try:
        receiver = User.objects.get(pk=receiver_id)
    except User.DoesNotExist:
        return

    if not check_email_rate_limit(receiver_id, policy.get("rate_limit_per_user_per_hour", 60)):
        EmailNotificationLog.objects.filter(pk__in=[r.id for r in rows]).update(
            error_message="Hourly per-user email rate limit reached"
        )
        return

    data = first.data or {}
    project_id = data.get("project_id")
    project = Project.objects.select_related("workspace").filter(pk=project_id).first() if project_id else None
    if not _recipient_still_has_access(receiver, project):
        return

    base_url = resolve_base_url()
    try:
        sent = send_time_budget_email(
            receiver_email=receiver.email,
            title=data.get("title") or "Уведомление Gizmo",
            data=data,
            workspace_slug=data.get("workspace_slug") or (project.workspace.slug if project else ""),
            project_id=str(project.id) if project else str(project_id or ""),
            project_name=data.get("project_name") or (project.name if project else ""),
            base_url=base_url,
        )
        if sent:
            EmailNotificationLog.objects.filter(pk__in=[r.id for r in rows]).update(sent_at=timezone.now())
    except Exception as exc:
        log_exception(exc)
        EmailNotificationLog.objects.filter(pk__in=[r.id for r in rows]).update(
            error_message=str(exc)[:500]
        )


def create_payload(notification_data, *, include_comment_body: bool = True):
    data = {}
    for actor_id, changes in notification_data.items():
        if not actor_id:
            continue
        for change in changes:
            issue_activity = (change or {}).get("issue_activity")
            if not issue_activity:
                continue
            field = issue_activity.get("field") or "property"
            old_value = str(issue_activity.get("old_value") or "")
            new_value = str(issue_activity.get("new_value") or "")
            if not include_comment_body and field in ("comment", "mention"):
                old_value = ""
                new_value = "(текст комментария скрыт политикой экземпляра)"
            # Prevent javascript:/data: links in email template links section
            if field == "link":
                old_value = old_value if _is_safe_http_url(old_value) else ""
                new_value = new_value if _is_safe_http_url(new_value) else ""

            actor_bucket = data.setdefault(actor_id, {})
            field_bucket = actor_bucket.setdefault(field, {})

            if old_value:
                old_list = field_bucket.setdefault("old_value", [])
                if old_value not in old_list:
                    old_list.append(old_value)

            if new_value:
                new_list = field_bucket.setdefault("new_value", [])
                if new_value not in new_list:
                    new_list.append(new_value)

            if not actor_bucket.get("activity_time"):
                raw_time = issue_activity.get("activity_time")
                try:
                    parsed = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
                    actor_bucket["activity_time"] = parsed.strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    actor_bucket["activity_time"] = timezone.now().strftime("%Y-%m-%d %H:%M:%S")

    return data


def process_mention(mention_component, *, workspace_id=None):
    """Replace <mention-component> tags (UUID & workspace-scoped) and strictly sanitize HTML for email."""
    soup = BeautifulSoup(str(mention_component), "html.parser")
    mentions = soup.find_all("mention-component")
    for mention in mentions:
        raw_uid = mention.get("entity_identifier")
        user_name = None
        if raw_uid:
            try:
                parsed_uid = uuid.UUID(str(raw_uid))
            except (ValueError, TypeError):
                parsed_uid = None
            if parsed_uid is not None:
                qs = User.objects.filter(pk=parsed_uid, is_active=True)
                if workspace_id is not None:
                    qs = qs.filter(
                        member_workspace__workspace_id=workspace_id,
                        member_workspace__is_active=True,
                    )
                user_name = qs.values_list("display_name", flat=True).first()
        mention.replace_with(f"@{user_name}" if user_name else "@user")

    return nh3.clean(
        str(soup),
        tags=EMAIL_SAFE_HTML_TAGS,
        attributes=EMAIL_SAFE_HTML_ATTRS,
        url_schemes=EMAIL_SAFE_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )


def process_html_content(content, *, workspace_id=None):
    if content is None:
        return None
    return [process_mention(html_content, workspace_id=workspace_id) for html_content in content]


@shared_task
def send_email_notification(issue_id, notification_data, receiver_id, email_notification_ids):
    policy = get_email_notification_policy()
    if not policy.get("active"):
        return

    sorted_ids = sorted(str(i) for i in (email_notification_ids or []))
    ids_str = "_".join(sorted_ids)[:120]
    lock_id = f"send_email_notif_{issue_id}_{receiver_id}_{ids_str}"

    if not acquire_lock(lock_id=lock_id):
        logger.info("Duplicate email received skipping")
        return

    try:
        receiver = User.objects.get(pk=receiver_id)
        issue = Issue.objects.select_related("project__workspace").get(pk=issue_id)

        if not _recipient_still_has_access(receiver, issue.project):
            return

        if not check_email_rate_limit(receiver_id, policy.get("rate_limit_per_user_per_hour", 60)):
            EmailNotificationLog.objects.filter(pk__in=email_notification_ids).update(
                error_message="Hourly per-user email rate limit reached"
            )
            return

        connection, email_from = build_smtp_connection()
        if connection is None:
            return

        base_api = resolve_base_url(issue_id=issue_id)
        data = create_payload(
            notification_data=notification_data,
            include_comment_body=policy.get("include_comment_body", True),
        )
        if not data:
            return

        ws_id = issue.project.workspace_id
        template_data = []
        comments = []
        actors_involved = []
        for actor_id, changes in data.items():
            try:
                uuid.UUID(str(actor_id))
            except (ValueError, TypeError):
                continue
            actor = User.objects.filter(pk=actor_id).first()
            if actor is None:
                continue
            comment = changes.pop("comment", False)
            mention = changes.pop("mention", False)
            actors_involved.append(actor_id)
            avatar_url = f"{base_api}{actor.avatar_url}" if (base_api and actor.avatar_url) else ""

            if comment:
                comment["new_value"] = process_html_content(comment.get("new_value"), workspace_id=ws_id)
                comment["old_value"] = process_html_content(comment.get("old_value"), workspace_id=ws_id)
                comments.append(
                    {
                        "actor_comments": comment,
                        "actor_detail": {
                            "avatar_url": avatar_url,
                            "first_name": actor.first_name,
                            "last_name": actor.last_name,
                        },
                    }
                )
            if mention:
                mention["new_value"] = process_html_content(mention.get("new_value"), workspace_id=ws_id)
                mention["old_value"] = process_html_content(mention.get("old_value"), workspace_id=ws_id)
                comments.append(
                    {
                        "actor_comments": mention,
                        "actor_detail": {
                            "avatar_url": avatar_url,
                            "first_name": actor.first_name,
                            "last_name": actor.last_name,
                        },
                    }
                )

            activity_time = changes.pop("activity_time", timezone.now().strftime("%Y-%m-%d %H:%M:%S"))
            try:
                formatted_time = datetime.strptime(activity_time, "%Y-%m-%d %H:%M:%S").strftime("%H:%M")
            except Exception:
                formatted_time = activity_time

            if changes:
                template_data.append(
                    {
                        "actor_detail": {
                            "avatar_url": avatar_url,
                            "first_name": actor.first_name,
                            "last_name": actor.last_name,
                        },
                        "changes": changes,
                        "issue_details": {
                            "name": issue.name,
                            "identifier": f"{issue.project.identifier}-{issue.sequence_id}",
                        },
                        "activity_time": str(formatted_time),
                    }
                )

        if not template_data and not comments:
            return

        issue_url = (
            f"{base_api}/{issue.project.workspace.slug}/projects/{issue.project.id}/issues/{issue.id}"
            if base_api
            else ""
        )
        project_url = (
            f"{base_api}/{issue.project.workspace.slug}/projects/{issue.project.id}/issues/"
            if base_api
            else ""
        )
        prefs_url = f"{base_api}/settings/profile/notifications" if base_api else ""

        subject = sanitize_header_value(f"{issue.project.identifier}-{issue.sequence_id} {issue.name}")
        context = {
            "data": template_data,
            "summary": "Обновления по задаче от",
            "actors_involved": len(set(actors_involved)),
            "issue": {
                "issue_identifier": f"{issue.project.identifier}-{issue.sequence_id}",
                "name": issue.name,
                "issue_url": issue_url,
            },
            "receiver": {"email": receiver.email},
            "issue_url": issue_url,
            "project_url": project_url,
            "workspace": str(issue.project.workspace.slug),
            "project": str(issue.project.name),
            "user_preference": prefs_url,
            "comments": comments,
            "entity_type": "issue",
        }
        html_content = render_to_string("emails/notifications/issue-updates.html", context)
        text_content = generate_plain_text_from_html(html_content)

        msg = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=email_from,
            to=[receiver.email],
            connection=connection,
        )
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)
        logger.info("Email notification sent successfully")

        EmailNotificationLog.objects.filter(pk__in=email_notification_ids).update(
            sent_at=timezone.now(),
            error_message="",
        )
    except (Issue.DoesNotExist, User.DoesNotExist):
        return
    except Exception as exc:
        log_exception(exc)
        try:
            EmailNotificationLog.objects.filter(pk__in=email_notification_ids).update(
                error_message=str(exc)[:500]
            )
        except Exception:
            pass
    finally:
        release_lock(lock_id=lock_id)
