# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Internal bot action handlers invoked by the Cloudflare Worker (`/internal/bot/action`)."""

# Python imports
from datetime import timedelta
import hashlib
import hmac
import json
import re

# Django imports
from django.db import IntegrityError, transaction
from django.db.models import Case, IntegerField, When
from django.utils import timezone

# Module imports
from plane.db.models import (
    Issue,
    TelegramBotIdempotency,
    TelegramLinkToken,
    TelegramNotificationLog,
    UserTelegramLink,
)
from plane.license.models import TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER, TelegramSettings
from plane.license.utils.encryption import decrypt_data
from plane.notifications.preferences import get_or_create_preference, normalize_channel_preferences
from plane.notifications.telegram_service import (
    _check_redis_rate_limit,
    get_telegram_policy,
    hash_link_token,
)
from plane.utils.project_access import projects_for_user

ALLOWED_BOT_ACTIONS = frozenset({"link", "unlink", "list_issues", "get_issue", "status", "pause", "resume"})
MUTATING_BOT_ACTIONS = frozenset({"link", "unlink", "pause", "resume"})
ISSUE_KEY_PATTERN = re.compile(r"^([A-Z][A-Z0-9_-]{0,23})-([0-9]{1,7})$")
IDEMPOTENCY_TTL_DAYS = 14


def verify_worker_api_key(auth_header: str | None) -> bool:
    """Constant-time validation of `Authorization: Bearer <TRACKER_API_KEY>`."""
    if not auth_header or not isinstance(auth_header, str):
        return False
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return False
    provided = parts[1].strip()
    if not provided or len(provided) > 512:
        return False

    row = TelegramSettings.load()
    if not row.enabled or row.delivery_mode != TELEGRAM_DELIVERY_MODE_CLOUDFLARE_WORKER:
        return False
    if not row.worker_api_key_encrypted:
        return False
    expected = decrypt_data(row.worker_api_key_encrypted)
    if not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _is_positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _compute_action_request_hash(payload: dict) -> str:
    canonical = {
        "telegram_user_id": payload.get("telegram_user_id"),
        "chat_id": payload.get("chat_id"),
        "update_id": payload.get("update_id"),
        "action": payload.get("action"),
    }
    if payload.get("action") == "link":
        # Never store or hash raw link code directly in idempotency payload
        canonical["code_hash"] = hash_link_token(str(payload.get("code") or "").strip())
    elif payload.get("action") == "get_issue":
        canonical["issue_key"] = str(payload.get("issue_key") or "").strip().upper()
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _format_issue_compact(issue: Issue) -> dict:
    ident = str(issue.project.identifier or "").upper()[:24]
    key = f"{ident}-{issue.sequence_id}"[:32]
    status_name = str(issue.state.name if issue.state_id else "Open")[:60]
    title = str(issue.name or "")[:160]
    return {
        "key": key,
        "title": title,
        "status": status_name,
    }


def _handle_link(payload: dict, tg_user_id: int, chat_id: int) -> dict:
    policy = get_telegram_policy()
    if not policy["active"] or not policy["allow_user_linking"]:
        return {"kind": "invalid_code"}

    raw_code = str(payload.get("code") or "").strip()
    if not raw_code or len(raw_code) > 128:
        return {"kind": "invalid_code"}

    token_digest = hash_link_token(raw_code)
    now = timezone.now()

    link_token = (
        TelegramLinkToken.objects.select_for_update()
        .select_related("user")
        .filter(token_hash=token_digest, used_at__isnull=True, expires_at__gt=now)
        .first()
    )
    if link_token is None:
        return {"kind": "invalid_code"}

    target_user = link_token.user
    if not target_user.is_active or target_user.is_bot:
        return {"kind": "invalid_code"}

    # Never allow hijacking an existing Telegram link owned by another Gizmo user
    existing_tg = (
        UserTelegramLink.objects.select_for_update()
        .filter(telegram_user_id=tg_user_id)
        .exclude(user_id=target_user.id)
        .first()
    )
    if existing_tg is not None:
        return {"kind": "invalid_code"}

    link_token.used_at = now
    link_token.save(update_fields=["used_at"])

    UserTelegramLink.objects.update_or_create(
        user=target_user,
        defaults={
            "telegram_user_id": tg_user_id,
            "telegram_chat_id": int(chat_id),
            "telegram_username": str(payload.get("telegram_username") or "")[:255],
            "first_name": str(payload.get("first_name") or "")[:255],
            "last_name": str(payload.get("last_name") or "")[:255],
            "language_code": str(payload.get("language_code") or "")[:16],
            "is_active": True,
            "linked_at": now,
            "last_error": "",
            "consecutive_failures": 0,
        },
    )
    get_or_create_preference(target_user)
    return {"kind": "linked"}


def _handle_unlink(tg_user_id: int) -> dict:
    link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
    if link is None:
        return {"kind": "not_linked"}

    user = link.user
    now = timezone.now()
    link.delete()
    pref = get_or_create_preference(user)
    if pref.telegram_enabled:
        pref.telegram_enabled = False
        pref.save(update_fields=["telegram_enabled", "updated_at"])
    TelegramNotificationLog.objects.filter(
        receiver=user,
        state="pending",
        sent_at__isnull=True,
    ).update(state="cancelled", processed_at=now, lease_until=None)
    return {"kind": "unlinked"}


def _get_active_linked_user(tg_user_id: int):
    link = UserTelegramLink.objects.select_related("user").filter(telegram_user_id=tg_user_id).first()
    if link is None or not link.user.is_active or link.user.is_bot:
        return None, None
    return link, link.user


def _handle_list_issues(tg_user_id: int) -> dict:
    link, user = _get_active_linked_user(tg_user_id)
    if link is None or user is None:
        return {"kind": "not_linked"}

    accessible_projects = projects_for_user(user).filter(
        archived_at__isnull=True,
        deleted_at__isnull=True,
    )
    issues = (
        Issue.objects.filter(
            project_id__in=accessible_projects.values("pk"),
            project__archived_at__isnull=True,
            project__deleted_at__isnull=True,
            workspace__deleted_at__isnull=True,
            archived_at__isnull=True,
            deleted_at__isnull=True,
            assignees=user,
        )
        .select_related("project", "state")
        .annotate(
            _state_rank=Case(
                When(state__group__in=["started", "unstarted", "backlog"], then=0),
                default=1,
                output_field=IntegerField(),
            )
        )
        .order_by("_state_rank", "-updated_at")
        .distinct()[:10]
    )
    return {"kind": "issues", "issues": [_format_issue_compact(issue) for issue in issues]}


def _handle_get_issue(payload: dict, tg_user_id: int) -> dict:
    link, user = _get_active_linked_user(tg_user_id)
    if link is None or user is None:
        return {"kind": "not_linked"}

    raw_key = str(payload.get("issue_key") or "").strip().upper()
    match = ISSUE_KEY_PATTERN.match(raw_key)
    if not match:
        return {"kind": "not_found"}
    identifier, seq_str = match.groups()
    try:
        seq_num = int(seq_str)
    except ValueError:
        return {"kind": "not_found"}

    accessible_projects = projects_for_user(user).filter(
        archived_at__isnull=True,
        deleted_at__isnull=True,
        identifier__iexact=identifier,
    )
    issue = (
        Issue.objects.filter(
            project_id__in=accessible_projects.values("pk"),
            project__archived_at__isnull=True,
            project__deleted_at__isnull=True,
            workspace__deleted_at__isnull=True,
            archived_at__isnull=True,
            deleted_at__isnull=True,
            sequence_id=seq_num,
        )
        .select_related("project", "state")
        .first()
    )
    if issue is None:
        return {"kind": "not_found"}
    return {"kind": "issue", "issue": _format_issue_compact(issue)}


def _handle_status(tg_user_id: int) -> dict:
    link, user = _get_active_linked_user(tg_user_id)
    if link is None or user is None:
        return {"kind": "not_linked"}

    pref = get_or_create_preference(user)
    tg_cfg = normalize_channel_preferences(pref.telegram_preferences, "telegram")
    enabled_events = [k for k, v in tg_cfg["events"].items() if v]
    return {
        "kind": "status",
        "account": (user.display_name or user.email or "")[:120],
        "enabled": bool(pref.telegram_enabled),
        "delivery_mode": tg_cfg["delivery_mode"],
        "active_events": enabled_events,
    }


def _handle_pause(tg_user_id: int) -> dict:
    link, user = _get_active_linked_user(tg_user_id)
    if link is None or user is None:
        return {"kind": "not_linked"}

    pref = get_or_create_preference(user)
    if pref.telegram_enabled:
        pref.telegram_enabled = False
        pref.save(update_fields=["telegram_enabled", "updated_at"])
    return {"kind": "paused"}


def _handle_resume(tg_user_id: int) -> dict:
    link, user = _get_active_linked_user(tg_user_id)
    if link is None or user is None:
        return {"kind": "not_linked"}

    pref = get_or_create_preference(user)
    if not pref.telegram_enabled:
        pref.telegram_enabled = True
        pref.save(update_fields=["telegram_enabled", "updated_at"])
    if not link.is_active:
        link.is_active = True
        link.last_error = ""
        link.consecutive_failures = 0
        link.save(update_fields=["is_active", "last_error", "consecutive_failures", "updated_at"])
    return {"kind": "resumed"}


def _dispatch_action(action: str, payload: dict, tg_user_id: int, chat_id: int) -> dict:
    if action == "link":
        return _handle_link(payload, tg_user_id, chat_id)
    if action == "unlink":
        return _handle_unlink(tg_user_id)
    if action == "list_issues":
        return _handle_list_issues(tg_user_id)
    if action == "get_issue":
        return _handle_get_issue(payload, tg_user_id)
    if action == "status":
        return _handle_status(tg_user_id)
    if action == "pause":
        return _handle_pause(tg_user_id)
    if action == "resume":
        return _handle_resume(tg_user_id)
    raise ValueError(f"Unsupported action: {action}")


def execute_worker_bot_action(payload: dict, idempotency_key: str | None) -> tuple[dict, int]:
    """Validate and execute a Worker bot action with end-user ACL and transactional idempotency."""
    if not isinstance(payload, dict):
        return {"error": "JSON object expected"}, 400

    tg_user_id = payload.get("telegram_user_id")
    chat_id = payload.get("chat_id")
    update_id = payload.get("update_id")
    action = payload.get("action")

    if (
        not _is_positive_int(tg_user_id)
        or not _is_positive_int(chat_id)
        or tg_user_id != chat_id
        or not isinstance(update_id, int)
        or isinstance(update_id, bool)
        or update_id < 0
        or not isinstance(action, str)
        or action not in ALLOWED_BOT_ACTIONS
    ):
        return {"error": "Invalid bot action payload"}, 400

    if not _check_redis_rate_limit(f"notif:tg:worker:user:{tg_user_id}", limit=30, window_seconds=60):
        return {"error": "Too many requests for user"}, 429

    if action not in MUTATING_BOT_ACTIONS:
        return _dispatch_action(action, payload, tg_user_id, chat_id), 200

    cleaned_key = (idempotency_key or "").strip()
    if not cleaned_key or len(cleaned_key) > 128:
        return {"error": "Idempotency-Key header is required for mutating actions"}, 400

    req_hash = _compute_action_request_hash(payload)
    now = timezone.now()

    try:
        with transaction.atomic():
            existing = (
                TelegramBotIdempotency.objects.select_for_update()
                .filter(idempotency_key=cleaned_key)
                .first()
            )
            if existing is not None:
                if existing.request_hash != req_hash:
                    return {"error": "Idempotency-Key reused with different parameters"}, 409
                return existing.result, 200

            result = _dispatch_action(action, payload, tg_user_id, chat_id)
            TelegramBotIdempotency.objects.create(
                idempotency_key=cleaned_key,
                request_hash=req_hash,
                result=result,
                expires_at=now + timedelta(days=IDEMPOTENCY_TTL_DAYS),
            )
            return result, 200
    except IntegrityError:
        existing = TelegramBotIdempotency.objects.filter(idempotency_key=cleaned_key).first()
        if existing is not None:
            if existing.request_hash != req_hash:
                return {"error": "Idempotency-Key reused with different parameters"}, 409
            return existing.result, 200
        raise
