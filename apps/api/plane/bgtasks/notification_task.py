# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import json
import uuid
from uuid import UUID

# Django imports
from django.db.models import Subquery
from django.utils import timezone

# Third Party imports
from bs4 import BeautifulSoup
from celery import shared_task

# Module imports
from plane.db.models import (
    EmailNotificationLog,
    Issue,
    IssueActivity,
    IssueAssignee,
    IssueComment,
    IssueMention,
    IssueSubscriber,
    Notification,
    Project,
    ProjectMember,
    TelegramNotificationLog,
    User,
    UserTelegramLink,
    WorkspaceMember,
)
from plane.notifications.dispatcher import (
    build_issue_payload,
    classify_issue_activity_event,
    flush_immediate_notifications,
    route_issue_notification_for_recipient,
)
from plane.notifications.email_service import get_email_notification_policy
from plane.notifications.telegram_service import get_telegram_policy
from plane.utils.exception_logger import log_exception


# =========== Issue Description Html Parsing and notification Functions ======================


def update_mentions_for_issue(issue, project, new_mentions, removed_mention):
    aggregated_issue_mentions = []
    for mention_id in new_mentions:
        aggregated_issue_mentions.append(
            IssueMention(
                mention_id=mention_id,
                issue=issue,
                project=project,
                workspace_id=project.workspace_id,
            )
        )

    IssueMention.objects.bulk_create(aggregated_issue_mentions, batch_size=100)
    IssueMention.objects.filter(issue=issue, mention__in=removed_mention).delete()


def get_new_mentions(requested_instance, current_instance):
    mentions_older = extract_mentions(current_instance)
    mentions_newer = extract_mentions(requested_instance)
    return [mention for mention in mentions_newer if mention not in mentions_older]


def get_removed_mentions(requested_instance, current_instance):
    mentions_older = extract_mentions(current_instance)
    mentions_newer = extract_mentions(requested_instance)
    return [mention for mention in mentions_older if mention not in mentions_newer]


def extract_mentions_as_subscribers(project_id, issue_id, mentions):
    bulk_mention_subscribers = []

    for mention_id in mentions:
        if (
            not IssueSubscriber.objects.filter(
                issue_id=issue_id, subscriber_id=mention_id, project_id=project_id
            ).exists()
            and not IssueAssignee.objects.filter(
                project_id=project_id, issue_id=issue_id, assignee_id=mention_id
            ).exists()
            and not Issue.objects.filter(project_id=project_id, pk=issue_id, created_by_id=mention_id).exists()
            and ProjectMember.objects.filter(project_id=project_id, member_id=mention_id, is_active=True).exists()
        ):
            project = Project.objects.get(pk=project_id)

            bulk_mention_subscribers.append(
                IssueSubscriber(
                    workspace_id=project.workspace_id,
                    project_id=project_id,
                    issue_id=issue_id,
                    subscriber_id=mention_id,
                )
            )
    return bulk_mention_subscribers


def _parse_valid_uuids(raw_values) -> list[str]:
    cleaned = []
    seen = set()
    for val in raw_values:
        try:
            normalized = str(UUID(str(val)))
        except (ValueError, TypeError):
            continue
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    return cleaned


def extract_mentions(issue_instance):
    try:
        data = json.loads(issue_instance)
        html = data.get("description_html")
        if not html:
            return []
        soup = BeautifulSoup(html, "html.parser")
        mention_tags = soup.find_all("mention-component", attrs={"entity_name": "user_mention"})
        raw = [mention_tag.get("entity_identifier") for mention_tag in mention_tags if mention_tag.get("entity_identifier")]
        return _parse_valid_uuids(raw)
    except Exception:
        return []


# =========== Comment Parsing and notification Functions ======================


def extract_comment_mentions(comment_value):
    try:
        if not comment_value:
            return []
        soup = BeautifulSoup(comment_value, "html.parser")
        mentions_tags = soup.find_all("mention-component", attrs={"entity_name": "user_mention"})
        raw = [tag.get("entity_identifier") for tag in mentions_tags if tag.get("entity_identifier")]
        return _parse_valid_uuids(raw)
    except Exception:
        return []


def get_new_comment_mentions(new_value, old_value):
    mentions_newer = extract_comment_mentions(new_value)
    if old_value is None:
        return mentions_newer

    mentions_older = extract_comment_mentions(old_value)
    return [mention for mention in mentions_newer if mention not in mentions_older]


def create_mention_notification(project, notification_comment, issue, actor_id, mention_id, issue_id, activity):
    return Notification(
        workspace=project.workspace,
        sender="in_app:issue_activities:mentioned",
        triggered_by_id=actor_id,
        receiver_id=mention_id,
        entity_identifier=issue_id,
        entity_name="issue",
        project=project,
        message=notification_comment,
        data={
            "issue": {
                "id": str(issue_id),
                "name": str(issue.name),
                "identifier": str(issue.project.identifier),
                "sequence_id": issue.sequence_id,
                "state_name": issue.state.name if issue.state_id else "",
                "state_group": issue.state.group if issue.state_id else "",
            },
            "issue_activity": {
                "id": str(activity.get("id")),
                "verb": str(activity.get("verb")),
                "field": str(activity.get("field")),
                "actor": str(activity.get("actor_id")),
                "new_value": str(activity.get("new_value")),
                "old_value": str(activity.get("old_value")),
                "old_identifier": (str(activity.get("old_identifier")) if activity.get("old_identifier") else None),
                "new_identifier": (str(activity.get("new_identifier")) if activity.get("new_identifier") else None),
            },
        },
    )


IGNORED_NOTIFICATION_TYPES = {
    "cycle.activity.created",
    "cycle.activity.deleted",
    "module.activity.created",
    "module.activity.deleted",
    "issue_reaction.activity.created",
    "issue_reaction.activity.deleted",
    "comment_reaction.activity.created",
    "comment_reaction.activity.deleted",
    "issue_vote.activity.created",
    "issue_vote.activity.deleted",
    "issue_draft.activity.created",
    "issue_draft.activity.updated",
    "issue_draft.activity.deleted",
}


@shared_task
def notifications(
    type,
    issue_id,
    project_id,
    actor_id,
    subscriber,
    issue_activities_created,
    requested_data,
    current_instance,
):
    try:
        issue_activities_created = (
            json.loads(issue_activities_created) if issue_activities_created is not None else []
        )
        if type in IGNORED_NOTIFICATION_TYPES:
            return

        bulk_notifications = []
        bulk_email_logs = []
        immediate_email_logs = []
        bulk_telegram_logs = []
        immediate_telegram_logs = []

        project = Project.objects.select_related("workspace").get(pk=project_id)
        workspace_members = WorkspaceMember.objects.filter(
            workspace_id=project.workspace_id,
            is_active=True,
            role__gte=5,
            member__is_active=True,
        ).values("member_id")
        # Stale project memberships must not send private comments to clients or departed users.
        project_members = list(
            ProjectMember.objects.filter(
                project_id=project_id,
                is_active=True,
                member_id__in=workspace_members,
            ).values_list("member_id", flat=True)
        )
        project_member_id_strs = {str(member) for member in project_members}

        new_mentions = get_new_mentions(requested_instance=requested_data, current_instance=current_instance)
        new_mentions = list(set(new_mentions) & project_member_id_strs)
        removed_mention = get_removed_mentions(requested_instance=requested_data, current_instance=current_instance)

        comment_mentions = []
        all_comment_mentions = []

        requested_mentions = extract_mentions(issue_instance=requested_data)
        mention_subscribers = extract_mentions_as_subscribers(
            project_id=project_id, issue_id=issue_id, mentions=requested_mentions
        )

        newly_assigned_ids = set()
        for issue_activity in issue_activities_created:
            issue_comment = issue_activity.get("issue_comment")
            issue_comment_new_value = issue_activity.get("new_value")
            issue_comment_old_value = issue_activity.get("old_value")
            if issue_comment is not None:
                all_comment_mentions = all_comment_mentions + extract_comment_mentions(issue_comment_new_value)
                new_comment_mentions = get_new_comment_mentions(
                    old_value=issue_comment_old_value,
                    new_value=issue_comment_new_value,
                )
                for m in new_comment_mentions:
                    if str(m) in project_member_id_strs and m not in comment_mentions:
                        comment_mentions.append(m)
            if issue_activity.get("field") == "assignees" and issue_activity.get("new_identifier"):
                new_assignee = str(issue_activity.get("new_identifier"))
                if new_assignee in project_member_id_strs and new_assignee != str(actor_id):
                    newly_assigned_ids.add(UUID(new_assignee))

        comment_mention_subscribers = extract_mentions_as_subscribers(
            project_id=project_id, issue_id=issue_id, mentions=all_comment_mentions
        )

        excluded_from_sub = list(set(new_mentions + comment_mentions + [str(actor_id)]))
        issue_subscribers = list(
            IssueSubscriber.objects.filter(
                project_id=project_id,
                issue_id=issue_id,
                subscriber_id__in=project_members,
            )
            .exclude(subscriber_id__in=excluded_from_sub)
            .values_list("subscriber", flat=True)
        )

        # Ensure newly assigned users receive notifications even before they explicitly subscribe
        for assignee_uuid in newly_assigned_ids:
            if str(assignee_uuid) not in excluded_from_sub and assignee_uuid not in issue_subscribers:
                issue_subscribers.append(assignee_uuid)

        # A reply also reaches the parent author, even if they are no longer subscribed.
        if type == "comment.activity.created":
            comment_data = json.loads(requested_data) if isinstance(requested_data, str) else requested_data
            parent_id = (comment_data or {}).get("parent")
            parent_actor = (
                IssueComment.objects.filter(
                    pk=parent_id,
                    issue_id=issue_id,
                    project_id=project_id,
                    actor_id__in=project_members,
                )
                .values_list("actor_id", flat=True)
                .first()
                if parent_id
                else None
            )
            if parent_actor and str(parent_actor) not in excluded_from_sub:
                issue_subscribers = list(set(issue_subscribers) | {parent_actor})

        issue = Issue.objects.select_related("project__workspace", "state").filter(pk=issue_id).first()
        if issue is None:
            return

        if subscriber:
            try:
                IssueSubscriber.objects.get_or_create(
                    project_id=project_id, issue_id=issue_id, subscriber_id=actor_id
                )
            except Exception:
                pass

        issue_assignees = set(
            IssueAssignee.objects.filter(
                issue_id=issue_id,
                project_id=project_id,
                assignee_id__in=project_members,
            ).values_list("assignee", flat=True)
        )

        actor_uuid = uuid.UUID(str(actor_id))
        issue_subscribers = list(set(issue_subscribers) - {actor_uuid})

        actor = User.objects.filter(pk=actor_id).first()
        actor_name = (actor.display_name or actor.first_name or actor.email) if actor else ""

        # Preload instance policies, recipient timezones, and active Telegram links once per task
        email_policy = get_email_notification_policy()
        telegram_policy = get_telegram_policy()

        all_recipient_ids = (
            set(issue_subscribers)
            | {UUID(m) for m in comment_mentions if str(m) != str(actor_id)}
            | {UUID(m) for m in new_mentions if str(m) != str(actor_id)}
        )
        user_timezones = {
            str(uid): (tz or "UTC")
            for uid, tz in User.objects.filter(pk__in=all_recipient_ids).values_list("id", "user_timezone")
        }
        linked_telegram_user_ids = (
            {
                str(uid)
                for uid in UserTelegramLink.objects.filter(
                    user_id__in=all_recipient_ids, is_active=True
                ).values_list("user_id", flat=True)
            }
            if telegram_policy.get("active") and all_recipient_ids
            else set()
        )

        # Preload any referenced comments
        comment_ids = [
            act.get("issue_comment") for act in issue_activities_created if act.get("issue_comment")
        ]
        comments_by_id = (
            {
                str(c.id): c
                for c in IssueComment.objects.filter(
                    id__in=comment_ids,
                    issue_id=issue_id,
                    project_id=project_id,
                    workspace_id=project.workspace_id,
                )
            }
            if comment_ids
            else {}
        )

        for subscriber_id in issue_subscribers:
            if issue.created_by_id and issue.created_by_id == subscriber_id:
                sender = "in_app:issue_activities:created"
                relation = "created"
            elif subscriber_id in issue_assignees and issue.created_by_id not in issue_assignees:
                sender = "in_app:issue_activities:assigned"
                relation = "assigned"
            elif subscriber_id in issue_assignees:
                sender = "in_app:issue_activities:assigned"
                relation = "assigned"
            else:
                sender = "in_app:issue_activities:subscribed"
                relation = "subscribed"

            for issue_activity in issue_activities_created:
                issue_detail = issue_activity.get("issue_detail") or {}
                if str(issue_detail.get("id")) != str(issue_id):
                    continue

                if issue_activity.get("field") == "description":
                    continue

                issue_comment = comments_by_id.get(str(issue_activity.get("issue_comment"))) if issue_activity.get("issue_comment") else None
                comment_stripped = issue_comment.comment_stripped if issue_comment is not None else ""

                event_type, is_completed_state = classify_issue_activity_event(
                    field=issue_activity.get("field"),
                    new_identifier=issue_activity.get("new_identifier"),
                    project_id=project_id,
                    recipient_id=subscriber_id,
                    is_mention=False,
                )
                effective_relation = "assigned" if event_type == "assigned" else relation

                bulk_notifications.append(
                    Notification(
                        workspace=project.workspace,
                        sender=sender,
                        triggered_by_id=actor_id,
                        receiver_id=subscriber_id,
                        entity_identifier=issue_id,
                        entity_name="issue",
                        project=project,
                        title=issue_activity.get("comment") or "",
                        data={
                            "issue": {
                                "id": str(issue_id),
                                "name": str(issue.name),
                                "identifier": str(project.identifier),
                                "sequence_id": issue.sequence_id,
                                "state_name": issue.state.name if issue.state_id else "",
                                "state_group": issue.state.group if issue.state_id else "",
                            },
                            "issue_activity": {
                                "id": str(issue_activity.get("id")),
                                "verb": str(issue_activity.get("verb")),
                                "field": str(issue_activity.get("field")),
                                "actor": str(issue_activity.get("actor_id")),
                                "new_value": str(issue_activity.get("new_value")),
                                "old_value": str(issue_activity.get("old_value")),
                                "issue_comment": str(comment_stripped),
                                "old_identifier": (
                                    str(issue_activity.get("old_identifier"))
                                    if issue_activity.get("old_identifier")
                                    else None
                                ),
                                "new_identifier": (
                                    str(issue_activity.get("new_identifier"))
                                    if issue_activity.get("new_identifier")
                                    else None
                                ),
                            },
                        },
                    )
                )

                payload = build_issue_payload(
                    issue=issue,
                    project=project,
                    activity=issue_activity,
                    actor_name=actor_name,
                    comment_stripped=comment_stripped,
                    event_type=event_type,
                )
                route_issue_notification_for_recipient(
                    recipient_id=subscriber_id,
                    actor_id=actor_id,
                    issue=issue,
                    project=project,
                    event_type=event_type,
                    is_completed_state=is_completed_state,
                    relation=effective_relation,
                    payload=payload,
                    email_policy=email_policy,
                    telegram_policy=telegram_policy,
                    linked_telegram_user_ids=linked_telegram_user_ids,
                    user_timezones=user_timezones,
                    email_logs_out=bulk_email_logs,
                    immediate_email_logs_out=immediate_email_logs,
                    telegram_logs_out=bulk_telegram_logs,
                    immediate_telegram_logs_out=immediate_telegram_logs,
                )

        # Add Mentioned as Issue Subscribers
        IssueSubscriber.objects.bulk_create(
            mention_subscribers + comment_mention_subscribers,
            batch_size=100,
            ignore_conflicts=True,
        )

        last_activity = IssueActivity.objects.filter(issue_id=issue_id).order_by("-created_at").first()

        # Comment mentions
        for mention_id in comment_mentions:
            if str(mention_id) == str(actor_id):
                continue
            for issue_activity in issue_activities_created:
                issue_comment = comments_by_id.get(str(issue_activity.get("issue_comment"))) if issue_activity.get("issue_comment") else None
                comment_stripped = issue_comment.comment_stripped if issue_comment is not None else ""
                notification = create_mention_notification(
                    project=project,
                    issue=issue,
                    notification_comment=f"{actor_name} has mentioned you in a comment in issue {issue.name}",
                    actor_id=actor_id,
                    mention_id=mention_id,
                    issue_id=issue_id,
                    activity=issue_activity,
                )
                bulk_notifications.append(notification)

                payload = build_issue_payload(
                    issue=issue,
                    project=project,
                    activity=issue_activity,
                    actor_name=actor_name,
                    comment_stripped=comment_stripped,
                    event_type="mention",
                    field_override="mention",
                )
                route_issue_notification_for_recipient(
                    recipient_id=mention_id,
                    actor_id=actor_id,
                    issue=issue,
                    project=project,
                    event_type="mention",
                    is_completed_state=False,
                    relation="mentioned",
                    payload=payload,
                    email_policy=email_policy,
                    telegram_policy=telegram_policy,
                    linked_telegram_user_ids=linked_telegram_user_ids,
                    user_timezones=user_timezones,
                    email_logs_out=bulk_email_logs,
                    immediate_email_logs_out=immediate_email_logs,
                    telegram_logs_out=bulk_telegram_logs,
                    immediate_telegram_logs_out=immediate_telegram_logs,
                )

        # Description mentions (fixed receiver_id=mention_id & safe activity dict)
        for mention_id in new_mentions:
            if str(mention_id) == str(actor_id):
                continue
            if (
                last_activity is not None
                and last_activity.field == "description"
                and str(actor_id) == str(last_activity.actor_id)
            ):
                desc_activity = {
                    "id": str(last_activity.id),
                    "verb": str(last_activity.verb),
                    "field": "description",
                    "actor_id": str(last_activity.actor_id),
                    "new_value": str(last_activity.new_value or ""),
                    "old_value": str(last_activity.old_value or ""),
                    "old_identifier": str(last_activity.old_identifier) if last_activity.old_identifier else None,
                    "new_identifier": str(last_activity.new_identifier) if last_activity.new_identifier else None,
                    "created_at": last_activity.created_at.isoformat(),
                }
                bulk_notifications.append(
                    create_mention_notification(
                        project=project,
                        issue=issue,
                        notification_comment=f"You have been mentioned in the issue {issue.name}",
                        actor_id=actor_id,
                        mention_id=mention_id,
                        issue_id=issue_id,
                        activity=desc_activity,
                    )
                )
                payload = build_issue_payload(
                    issue=issue,
                    project=project,
                    activity=desc_activity,
                    actor_name=actor_name,
                    event_type="mention",
                    field_override="mention",
                )
                route_issue_notification_for_recipient(
                    recipient_id=mention_id,
                    actor_id=actor_id,
                    issue=issue,
                    project=project,
                    event_type="mention",
                    is_completed_state=False,
                    relation="mentioned",
                    payload=payload,
                    email_policy=email_policy,
                    telegram_policy=telegram_policy,
                    linked_telegram_user_ids=linked_telegram_user_ids,
                    user_timezones=user_timezones,
                    email_logs_out=bulk_email_logs,
                    immediate_email_logs_out=immediate_email_logs,
                    telegram_logs_out=bulk_telegram_logs,
                    immediate_telegram_logs_out=immediate_telegram_logs,
                )
            else:
                for issue_activity in issue_activities_created:
                    bulk_notifications.append(
                        create_mention_notification(
                            project=project,
                            issue=issue,
                            notification_comment=f"You have been mentioned in the issue {issue.name}",
                            actor_id=actor_id,
                            mention_id=mention_id,
                            issue_id=issue_id,
                            activity=issue_activity,
                        )
                    )
                    payload = build_issue_payload(
                        issue=issue,
                        project=project,
                        activity=issue_activity,
                        actor_name=actor_name,
                        event_type="mention",
                        field_override="mention",
                    )
                    route_issue_notification_for_recipient(
                        recipient_id=mention_id,
                        actor_id=actor_id,
                        issue=issue,
                        project=project,
                        event_type="mention",
                        is_completed_state=False,
                        relation="mentioned",
                        payload=payload,
                        email_policy=email_policy,
                        telegram_policy=telegram_policy,
                        linked_telegram_user_ids=linked_telegram_user_ids,
                        user_timezones=user_timezones,
                        email_logs_out=bulk_email_logs,
                        immediate_email_logs_out=immediate_email_logs,
                        telegram_logs_out=bulk_telegram_logs,
                        immediate_telegram_logs_out=immediate_telegram_logs,
                    )

        update_mentions_for_issue(
            issue=issue,
            project=project,
            new_mentions=new_mentions,
            removed_mention=removed_mention,
        )

        if bulk_notifications:
            Notification.objects.bulk_create(bulk_notifications, batch_size=100)
        if bulk_email_logs:
            EmailNotificationLog.objects.bulk_create(bulk_email_logs, batch_size=100, ignore_conflicts=True)
        if bulk_telegram_logs:
            TelegramNotificationLog.objects.bulk_create(bulk_telegram_logs, batch_size=100, ignore_conflicts=True)

        flush_immediate_notifications(immediate_email_logs, immediate_telegram_logs)
        return
    except Exception as e:
        log_exception(e)
        return
