# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Flexible per-channel notification preference normalization, validation, and delivery evaluation."""

# Python imports
import copy
import re
import uuid
from datetime import datetime, time, timedelta

# Third party imports
import pytz
from django.utils import timezone
from rest_framework import serializers

# Module imports
from plane.db.models import ProjectMember, UserNotificationPreference, WorkspaceMember
from plane.db.models.notification import default_email_preferences, default_telegram_preferences

NOTIFICATION_EVENT_KEYS = (
    "property_change",
    "state_change",
    "issue_completed",
    "comment",
    "mention",
    "assigned",
    "time_budget",
)

LEGACY_EMAIL_EVENT_FIELDS = (
    "property_change",
    "state_change",
    "comment",
    "mention",
    "issue_completed",
)

NOTIFICATION_RELATION_KEYS = (
    "created",
    "assigned",
    "subscribed",
    "mentioned",
)

NOTIFICATION_DELIVERY_MODES = ("immediate", "batched")

HHMM_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
MAX_SCOPE_OVERRIDES = 200


def _channel_defaults(channel: str) -> dict:
    if channel == "telegram":
        return copy.deepcopy(default_telegram_preferences())
    return copy.deepcopy(default_email_preferences())


def get_or_create_preference(user_or_id) -> UserNotificationPreference:
    """Return the user's global notification preference row, safely avoiding duplicate creation under races."""
    from django.db import IntegrityError

    user_id = getattr(user_or_id, "id", user_or_id)
    pref = (
        UserNotificationPreference.objects.filter(
            user_id=user_id, workspace__isnull=True, project__isnull=True
        )
        .order_by("created_at")
        .first()
    )
    if pref is None:
        pref = (
            UserNotificationPreference.objects.filter(user_id=user_id)
            .order_by("created_at")
            .first()
        )
    if pref is not None:
        return pref

    email_enabled = True
    telegram_enabled = False
    try:
        from plane.license.models import EmailNotificationSettings, TelegramSettings

        email_enabled = EmailNotificationSettings.load().default_user_enabled
        telegram_enabled = TelegramSettings.load().default_user_enabled
    except Exception:
        pass

    try:
        pref, _ = UserNotificationPreference.objects.get_or_create(
            user_id=user_id,
            workspace=None,
            project=None,
            defaults={
                "property_change": True,
                "state_change": True,
                "comment": True,
                "mention": True,
                "issue_completed": True,
                "email_enabled": email_enabled,
                "telegram_enabled": telegram_enabled,
            },
        )
        return pref
    except IntegrityError:
        return (
            UserNotificationPreference.objects.filter(user_id=user_id)
            .order_by("created_at")
            .first()
        )


def normalize_channel_preferences(raw: dict | None, channel: str, legacy_pref: UserNotificationPreference | None = None) -> dict:
    """Merge stored JSON with canonical defaults, syncing legacy email booleans if needed."""
    defaults = _channel_defaults(channel)
    raw = raw if isinstance(raw, dict) else {}

    events = dict(defaults["events"])
    if channel == "email" and legacy_pref is not None:
        for field in LEGACY_EMAIL_EVENT_FIELDS:
            events[field] = bool(getattr(legacy_pref, field, True))
    raw_events = raw.get("events")
    if isinstance(raw_events, dict):
        for key in NOTIFICATION_EVENT_KEYS:
            if key in raw_events and isinstance(raw_events[key], bool):
                events[key] = raw_events[key]
    # Legacy booleans always stay authoritative for email if raw_events wasn't set for a key
    if channel == "email" and legacy_pref is not None and not isinstance(raw_events, dict):
        for field in LEGACY_EMAIL_EVENT_FIELDS:
            events[field] = bool(getattr(legacy_pref, field, True))

    relations = dict(defaults["relations"])
    raw_relations = raw.get("relations")
    if isinstance(raw_relations, dict):
        for key in NOTIFICATION_RELATION_KEYS:
            if key in raw_relations and isinstance(raw_relations[key], bool):
                relations[key] = raw_relations[key]

    delivery_mode = raw.get("delivery_mode")
    if delivery_mode not in NOTIFICATION_DELIVERY_MODES:
        delivery_mode = defaults["delivery_mode"]

    quiet_defaults = defaults["quiet_hours"]
    raw_quiet = raw.get("quiet_hours") if isinstance(raw.get("quiet_hours"), dict) else {}
    start_str = raw_quiet.get("start") if isinstance(raw_quiet.get("start"), str) and HHMM_PATTERN.match(raw_quiet["start"]) else quiet_defaults["start"]
    end_str = raw_quiet.get("end") if isinstance(raw_quiet.get("end"), str) and HHMM_PATTERN.match(raw_quiet["end"]) else quiet_defaults["end"]
    quiet_hours = {
        "enabled": bool(raw_quiet.get("enabled", quiet_defaults["enabled"])),
        "start": start_str,
        "end": end_str,
        "mute": bool(raw_quiet.get("mute", quiet_defaults["mute"])),
    }

    muted_ws = _clean_uuid_list(raw.get("muted_workspace_ids"))
    muted_proj = _clean_uuid_list(raw.get("muted_project_ids"))
    ws_overrides = _clean_overrides(raw.get("workspace_overrides"))
    proj_overrides = _clean_overrides(raw.get("project_overrides"))

    result = {
        "events": events,
        "relations": relations,
        "delivery_mode": delivery_mode,
        "quiet_hours": quiet_hours,
        "muted_workspace_ids": muted_ws,
        "muted_project_ids": muted_proj,
        "workspace_overrides": ws_overrides,
        "project_overrides": proj_overrides,
    }
    if channel == "telegram":
        result["include_comment_body"] = bool(raw.get("include_comment_body", defaults.get("include_comment_body", True)))
        result["include_link"] = bool(raw.get("include_link", defaults.get("include_link", True)))
    return result


def _clean_uuid_list(values) -> list[str]:
    if not isinstance(values, list):
        return []
    seen = set()
    cleaned = []
    for item in values[:MAX_SCOPE_OVERRIDES]:
        try:
            normalized = str(uuid.UUID(str(item)))
        except (ValueError, TypeError):
            continue
        if normalized not in seen:
            seen.add(normalized)
            cleaned.append(normalized)
    return cleaned


def _clean_overrides(values) -> dict:
    if not isinstance(values, dict):
        return {}
    cleaned = {}
    for idx, (scope_id, entry) in enumerate(values.items()):
        if idx >= MAX_SCOPE_OVERRIDES:
            break
        try:
            normalized_id = str(uuid.UUID(str(scope_id)))
        except (ValueError, TypeError):
            continue
        if not isinstance(entry, dict):
            continue
        override = {"enabled": bool(entry.get("enabled", True))}
        if isinstance(entry.get("events"), dict):
            ev = {}
            for key, val in entry["events"].items():
                if key in NOTIFICATION_EVENT_KEYS and isinstance(val, bool):
                    ev[key] = val
            if ev:
                override["events"] = ev
        cleaned[normalized_id] = override
    return cleaned


def user_accessible_scope_ids(user, *, restricted_workspace_id=None) -> tuple[set[str], set[str]]:
    """Return (workspace_ids, project_ids) that the user actively belongs to (optionally narrowed to one workspace)."""
    ws_qs = WorkspaceMember.objects.filter(member_id=user.id, is_active=True, role__gte=5)
    if restricted_workspace_id is not None:
        ws_qs = ws_qs.filter(workspace_id=restricted_workspace_id)
    ws_ids = {str(wid) for wid in ws_qs.values_list("workspace_id", flat=True)}
    proj_ids = {
        str(pid)
        for pid in ProjectMember.objects.filter(
            member_id=user.id, is_active=True, workspace_id__in=ws_ids
        ).values_list("project_id", flat=True)
    }
    return ws_ids, proj_ids


def validate_and_merge_channel_preferences(
    existing: dict,
    incoming: dict,
    channel: str,
    allowed_workspace_ids: set[str] | None = None,
    allowed_project_ids: set[str] | None = None,
) -> dict:
    """Strictly validate incoming partial channel preferences and merge onto normalized existing config."""
    if not isinstance(incoming, dict):
        raise serializers.ValidationError("Channel preferences must be a JSON object.")

    allowed_top_keys = {
        "events",
        "relations",
        "delivery_mode",
        "quiet_hours",
        "muted_workspace_ids",
        "muted_project_ids",
        "workspace_overrides",
        "project_overrides",
    }
    if channel == "telegram":
        allowed_top_keys |= {"include_comment_body", "include_link"}

    unknown_top = set(incoming.keys()) - allowed_top_keys
    if unknown_top:
        raise serializers.ValidationError(f"Unknown keys: {', '.join(sorted(unknown_top))}")

    merged = copy.deepcopy(existing)

    if "events" in incoming:
        if not isinstance(incoming["events"], dict):
            raise serializers.ValidationError({"events": "Must be an object."})
        for key, value in incoming["events"].items():
            if key not in NOTIFICATION_EVENT_KEYS:
                raise serializers.ValidationError({"events": f"Unknown event key: {key}"})
            if not isinstance(value, bool):
                raise serializers.ValidationError({"events": f"Event '{key}' must be a boolean."})
            merged["events"][key] = value

    if "relations" in incoming:
        if not isinstance(incoming["relations"], dict):
            raise serializers.ValidationError({"relations": "Must be an object."})
        for key, value in incoming["relations"].items():
            if key not in NOTIFICATION_RELATION_KEYS:
                raise serializers.ValidationError({"relations": f"Unknown relation key: {key}"})
            if not isinstance(value, bool):
                raise serializers.ValidationError({"relations": f"Relation '{key}' must be a boolean."})
            merged["relations"][key] = value

    if "delivery_mode" in incoming:
        mode = incoming["delivery_mode"]
        if mode not in NOTIFICATION_DELIVERY_MODES:
            raise serializers.ValidationError(
                {"delivery_mode": f"Must be one of: {', '.join(NOTIFICATION_DELIVERY_MODES)}"}
            )
        merged["delivery_mode"] = mode

    if "quiet_hours" in incoming:
        qh = incoming["quiet_hours"]
        if not isinstance(qh, dict):
            raise serializers.ValidationError({"quiet_hours": "Must be an object."})
        unknown_qh = set(qh.keys()) - {"enabled", "start", "end", "mute"}
        if unknown_qh:
            raise serializers.ValidationError({"quiet_hours": f"Unknown keys: {', '.join(sorted(unknown_qh))}"})
        if "enabled" in qh:
            if not isinstance(qh["enabled"], bool):
                raise serializers.ValidationError({"quiet_hours": "'enabled' must be a boolean."})
            merged["quiet_hours"]["enabled"] = qh["enabled"]
        if "mute" in qh:
            if not isinstance(qh["mute"], bool):
                raise serializers.ValidationError({"quiet_hours": "'mute' must be a boolean."})
            merged["quiet_hours"]["mute"] = qh["mute"]
        for bound in ("start", "end"):
            if bound in qh:
                val = qh[bound]
                if not isinstance(val, str) or not HHMM_PATTERN.match(val):
                    raise serializers.ValidationError({"quiet_hours": f"'{bound}' must use HH:MM 24-hour format."})
                merged["quiet_hours"][bound] = val

    if channel == "telegram":
        for flag in ("include_comment_body", "include_link"):
            if flag in incoming:
                if not isinstance(incoming[flag], bool):
                    raise serializers.ValidationError({flag: "Must be a boolean."})
                merged[flag] = incoming[flag]

    if "muted_workspace_ids" in incoming:
        merged["muted_workspace_ids"] = _validate_uuid_list(
            incoming["muted_workspace_ids"],
            "muted_workspace_ids",
            allowed_workspace_ids,
            previously_stored=set(existing.get("muted_workspace_ids") or []),
        )

    if "muted_project_ids" in incoming:
        merged["muted_project_ids"] = _validate_uuid_list(
            incoming["muted_project_ids"],
            "muted_project_ids",
            allowed_project_ids,
            previously_stored=set(existing.get("muted_project_ids") or []),
        )

    if "workspace_overrides" in incoming:
        merged["workspace_overrides"] = _validate_overrides(
            incoming["workspace_overrides"],
            "workspace_overrides",
            allowed_workspace_ids,
            previously_stored=set((existing.get("workspace_overrides") or {}).keys()),
        )

    if "project_overrides" in incoming:
        merged["project_overrides"] = _validate_overrides(
            incoming["project_overrides"],
            "project_overrides",
            allowed_project_ids,
            previously_stored=set((existing.get("project_overrides") or {}).keys()),
        )

    return merged


def _validate_uuid_list(
    raw, field_name: str, allowed_ids: set[str] | None, *, previously_stored: set[str] | None = None
) -> list[str]:
    if not isinstance(raw, list):
        raise serializers.ValidationError({field_name: "Must be a list of UUIDs."})
    if len(raw) > MAX_SCOPE_OVERRIDES:
        raise serializers.ValidationError({field_name: f"At most {MAX_SCOPE_OVERRIDES} items are allowed."})
    prev = previously_stored or set()
    result = []
    seen = set()
    for item in raw:
        try:
            normalized = str(uuid.UUID(str(item)))
        except (ValueError, TypeError):
            raise serializers.ValidationError({field_name: f"Invalid UUID: {item}"})
        if allowed_ids is not None and normalized not in allowed_ids:
            # Silently prune stale IDs the user previously saved before leaving a project/workspace
            if normalized in prev:
                continue
            raise serializers.ValidationError({field_name: f"Scope {normalized} is not accessible."})
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _validate_overrides(
    raw, field_name: str, allowed_ids: set[str] | None, *, previously_stored: set[str] | None = None
) -> dict:
    if not isinstance(raw, dict):
        raise serializers.ValidationError({field_name: "Must be an object keyed by UUID."})
    if len(raw) > MAX_SCOPE_OVERRIDES:
        raise serializers.ValidationError({field_name: f"At most {MAX_SCOPE_OVERRIDES} overrides are allowed."})
    prev = previously_stored or set()
    result = {}
    for scope_id, entry in raw.items():
        try:
            normalized_id = str(uuid.UUID(str(scope_id)))
        except (ValueError, TypeError):
            raise serializers.ValidationError({field_name: f"Invalid UUID key: {scope_id}"})
        if allowed_ids is not None and normalized_id not in allowed_ids:
            if normalized_id in prev:
                continue
            raise serializers.ValidationError({field_name: f"Scope {normalized_id} is not accessible."})
        if not isinstance(entry, dict):
            raise serializers.ValidationError({field_name: f"Override for {normalized_id} must be an object."})
        unknown = set(entry.keys()) - {"enabled", "events"}
        if unknown:
            raise serializers.ValidationError({field_name: f"Unknown keys in override: {', '.join(sorted(unknown))}"})
        enabled = entry.get("enabled", True)
        if not isinstance(enabled, bool):
            raise serializers.ValidationError({field_name: "'enabled' must be a boolean."})
        clean_entry = {"enabled": enabled}
        if "events" in entry:
            if not isinstance(entry["events"], dict):
                raise serializers.ValidationError({field_name: "'events' must be an object."})
            ev = {}
            for key, val in entry["events"].items():
                if key not in NOTIFICATION_EVENT_KEYS:
                    raise serializers.ValidationError({field_name: f"Unknown event key: {key}"})
                if not isinstance(val, bool):
                    raise serializers.ValidationError({field_name: f"Event '{key}' must be a boolean."})
                ev[key] = val
            if ev:
                clean_entry["events"] = ev
        result[normalized_id] = clean_entry
    return result


def _parse_hhmm(value: str) -> time:
    match = HHMM_PATTERN.match(value or "")
    if not match:
        return time(0, 0)
    return time(int(match.group(1)), int(match.group(2)))


def evaluate_quiet_hours(quiet_hours: dict, user_timezone: str | None, now: datetime | None = None) -> tuple[bool, datetime | None]:
    """Return (is_active, quiet_hours_end_utc) for the user's local timezone."""
    if not isinstance(quiet_hours, dict) or not quiet_hours.get("enabled"):
        return False, None

    now = now or timezone.now()
    try:
        tz = pytz.timezone(user_timezone or "UTC")
    except Exception:
        tz = pytz.UTC

    local_now = now.astimezone(tz)
    start_t = _parse_hhmm(quiet_hours.get("start", "22:00"))
    end_t = _parse_hhmm(quiet_hours.get("end", "08:00"))
    current_t = local_now.time()

    if start_t == end_t:
        return False, None

    if start_t < end_t:
        in_window = start_t <= current_t < end_t
        if not in_window:
            return False, None
        end_local = tz.localize(datetime.combine(local_now.date(), end_t))
        return True, end_local.astimezone(pytz.UTC)

    # Overnight span (e.g. 22:00 -> 08:00)
    if current_t >= start_t:
        end_local = tz.localize(datetime.combine(local_now.date() + timedelta(days=1), end_t))
        return True, end_local.astimezone(pytz.UTC)
    if current_t < end_t:
        end_local = tz.localize(datetime.combine(local_now.date(), end_t))
        return True, end_local.astimezone(pytz.UTC)
    return False, None


def evaluate_channel_delivery(
    pref: UserNotificationPreference,
    channel: str,
    event_type: str,
    relation: str | None,
    workspace_id=None,
    project_id=None,
    user_timezone: str | None = None,
    now: datetime | None = None,
    is_completed_state: bool = False,
    allow_immediate: bool = True,
) -> tuple[bool, datetime | None, str]:
    """Evaluate whether a notification should be delivered on `channel` ("email" | "telegram").

    Returns (should_deliver, deliver_after_utc, effective_delivery_mode).
    """
    if channel == "email":
        if not pref.email_enabled:
            return False, None, "batched"
        cfg = normalize_channel_preferences(pref.email_preferences, "email", legacy_pref=pref)
    elif channel == "telegram":
        if not pref.telegram_enabled:
            return False, None, "immediate"
        cfg = normalize_channel_preferences(pref.telegram_preferences, "telegram")
    else:
        return False, None, "batched"

    ws_key = str(workspace_id) if workspace_id else None
    proj_key = str(project_id) if project_id else None

    if ws_key and ws_key in cfg["muted_workspace_ids"]:
        return False, None, cfg["delivery_mode"]
    if proj_key and proj_key in cfg["muted_project_ids"]:
        return False, None, cfg["delivery_mode"]

    # Resolve scoped overrides: project override takes precedence over workspace override
    effective_events = dict(cfg["events"])
    proj_ov = cfg["project_overrides"].get(proj_key) if proj_key else None
    ws_ov = cfg["workspace_overrides"].get(ws_key) if ws_key else None

    if proj_ov is not None:
        if not proj_ov.get("enabled", True):
            return False, None, cfg["delivery_mode"]
        if ws_ov is not None:
            effective_events.update(ws_ov.get("events", {}))
        effective_events.update(proj_ov.get("events", {}))
    elif ws_ov is not None:
        if not ws_ov.get("enabled", True):
            return False, None, cfg["delivery_mode"]
        effective_events.update(ws_ov.get("events", {}))

    # Event matching (never falls through from state/comment/assigned to property_change)
    if event_type == "state_change":
        event_allowed = bool(effective_events.get("state_change")) or (
            is_completed_state and bool(effective_events.get("issue_completed"))
        )
    elif event_type in NOTIFICATION_EVENT_KEYS:
        event_allowed = bool(effective_events.get(event_type))
    else:
        event_allowed = bool(effective_events.get("property_change"))

    if not event_allowed:
        return False, None, cfg["delivery_mode"]

    # Relation filtering applies to issue events (not system-level time_budget alerts)
    if event_type != "time_budget" and relation in NOTIFICATION_RELATION_KEYS:
        if not cfg["relations"].get(relation, True):
            return False, None, cfg["delivery_mode"]

    effective_mode = cfg["delivery_mode"]
    if effective_mode == "immediate" and not allow_immediate:
        effective_mode = "batched"

    # Quiet hours handling
    in_quiet, end_utc = evaluate_quiet_hours(cfg["quiet_hours"], user_timezone=user_timezone, now=now)
    if in_quiet:
        if cfg["quiet_hours"].get("mute", True):
            return False, None, effective_mode
        # Defer delivery until quiet hours end
        return True, end_utc, "batched"

    return True, None, effective_mode


def _filter_channel_scopes(cfg: dict, allowed_ws: set[str], allowed_proj: set[str]) -> dict:
    """Restrict scoped lists/maps in serialized preferences to workspaces/projects allowed for a bound token."""
    out = copy.deepcopy(cfg)
    out["muted_workspace_ids"] = [wid for wid in out["muted_workspace_ids"] if wid in allowed_ws]
    out["muted_project_ids"] = [pid for pid in out["muted_project_ids"] if pid in allowed_proj]
    out["workspace_overrides"] = {k: v for k, v in out["workspace_overrides"].items() if k in allowed_ws}
    out["project_overrides"] = {k: v for k, v in out["project_overrides"].items() if k in allowed_proj}
    return out


def _preserve_outside_scopes(existing: dict, updated: dict, allowed_ws: set[str], allowed_proj: set[str]) -> dict:
    """When a workspace-bound token updates scoped overrides, preserve entries belonging to other workspaces."""
    merged = copy.deepcopy(updated)
    merged["muted_workspace_ids"] = list(
        dict.fromkeys([w for w in existing["muted_workspace_ids"] if w not in allowed_ws] + updated["muted_workspace_ids"])
    )
    merged["muted_project_ids"] = list(
        dict.fromkeys([p for p in existing["muted_project_ids"] if p not in allowed_proj] + updated["muted_project_ids"])
    )
    merged["workspace_overrides"] = {
        **{k: v for k, v in existing["workspace_overrides"].items() if k not in allowed_ws},
        **updated["workspace_overrides"],
    }
    merged["project_overrides"] = {
        **{k: v for k, v in existing["project_overrides"].items() if k not in allowed_proj},
        **updated["project_overrides"],
    }
    return merged


def update_user_notification_preferences(user, data: dict, *, restricted_workspace_id=None) -> UserNotificationPreference:
    """Validate and apply a partial update to the user's notification preferences.

    Bidirectionally syncs legacy top-level email booleans and `email_preferences.events`.
    """
    if not isinstance(data, dict):
        raise serializers.ValidationError("Request body must be a JSON object.")

    allowed_fields = {
        *LEGACY_EMAIL_EVENT_FIELDS,
        "email_enabled",
        "telegram_enabled",
        "email_preferences",
        "telegram_preferences",
    }
    unknown = set(data.keys()) - allowed_fields
    if unknown:
        raise serializers.ValidationError(f"Unsupported or read-only fields: {', '.join(sorted(unknown))}")

    pref = get_or_create_preference(user)
    ws_ids, proj_ids = user_accessible_scope_ids(user, restricted_workspace_id=restricted_workspace_id)

    orig_email = normalize_channel_preferences(pref.email_preferences, "email", legacy_pref=pref)
    orig_telegram = normalize_channel_preferences(pref.telegram_preferences, "telegram")
    email_prefs = copy.deepcopy(orig_email)
    telegram_prefs = copy.deepcopy(orig_telegram)

    if "email_enabled" in data:
        if not isinstance(data["email_enabled"], bool):
            raise serializers.ValidationError({"email_enabled": "Must be a boolean."})
        pref.email_enabled = data["email_enabled"]

    if "telegram_enabled" in data:
        if not isinstance(data["telegram_enabled"], bool):
            raise serializers.ValidationError({"telegram_enabled": "Must be a boolean."})
        pref.telegram_enabled = data["telegram_enabled"]

    if "email_preferences" in data:
        email_prefs = validate_and_merge_channel_preferences(
            _filter_channel_scopes(orig_email, ws_ids, proj_ids) if restricted_workspace_id else orig_email,
            data["email_preferences"],
            channel="email",
            allowed_workspace_ids=ws_ids,
            allowed_project_ids=proj_ids,
        )
        if restricted_workspace_id:
            email_prefs = _preserve_outside_scopes(orig_email, email_prefs, ws_ids, proj_ids)

    if "telegram_preferences" in data:
        telegram_prefs = validate_and_merge_channel_preferences(
            _filter_channel_scopes(orig_telegram, ws_ids, proj_ids) if restricted_workspace_id else orig_telegram,
            data["telegram_preferences"],
            channel="telegram",
            allowed_workspace_ids=ws_ids,
            allowed_project_ids=proj_ids,
        )
        if restricted_workspace_id:
            telegram_prefs = _preserve_outside_scopes(orig_telegram, telegram_prefs, ws_ids, proj_ids)

    # Apply legacy top-level fields (override email_preferences.events if explicitly supplied)
    for field in LEGACY_EMAIL_EVENT_FIELDS:
        if field in data:
            if not isinstance(data[field], bool):
                raise serializers.ValidationError({field: "Must be a boolean."})
            setattr(pref, field, data[field])
            email_prefs["events"][field] = data[field]
        else:
            setattr(pref, field, bool(email_prefs["events"].get(field, True)))

    pref.email_preferences = email_prefs
    pref.telegram_preferences = telegram_prefs
    pref.save(
        update_fields=[
            "property_change",
            "state_change",
            "comment",
            "mention",
            "issue_completed",
            "email_enabled",
            "telegram_enabled",
            "email_preferences",
            "telegram_preferences",
            "updated_at",
        ]
    )
    return pref


def serialize_user_notification_preferences(
    pref: UserNotificationPreference,
    include_channel_status: bool = True,
    *,
    restricted_workspace_id=None,
) -> dict:
    """Serialize preferences with full backward compatibility + structured channel configs."""
    email_prefs = normalize_channel_preferences(pref.email_preferences, "email", legacy_pref=pref)
    telegram_prefs = normalize_channel_preferences(pref.telegram_preferences, "telegram")
    if restricted_workspace_id is not None:
        ws_ids, proj_ids = user_accessible_scope_ids(pref.user, restricted_workspace_id=restricted_workspace_id)
        email_prefs = _filter_channel_scopes(email_prefs, ws_ids, proj_ids)
        telegram_prefs = _filter_channel_scopes(telegram_prefs, ws_ids, proj_ids)
    payload = {
        "id": str(pref.id),
        "property_change": bool(email_prefs["events"]["property_change"]),
        "state_change": bool(email_prefs["events"]["state_change"]),
        "comment": bool(email_prefs["events"]["comment"]),
        "mention": bool(email_prefs["events"]["mention"]),
        "issue_completed": bool(email_prefs["events"]["issue_completed"]),
        "email_enabled": bool(pref.email_enabled),
        "telegram_enabled": bool(pref.telegram_enabled),
        "email_preferences": email_prefs,
        "telegram_preferences": telegram_prefs,
    }
    if include_channel_status:
        from plane.notifications.email_service import get_email_notification_policy
        from plane.notifications.telegram_service import get_telegram_policy, serialize_user_telegram_link

        email_policy = get_email_notification_policy()
        tg_policy = get_telegram_policy()
        link_info = serialize_user_telegram_link(pref.user_id)
        payload["channels"] = {
            "email": {
                "smtp_configured": email_policy["smtp_configured"],
                "instance_enabled": email_policy["active"],
                "allow_immediate_delivery": email_policy["allow_immediate_delivery"],
                "batch_interval_minutes": email_policy["batch_interval_minutes"],
                "include_comment_body": email_policy["include_comment_body"],
            },
            "telegram": {
                "instance_enabled": tg_policy["active"],
                "bot_username": tg_policy["bot_username"] if tg_policy["active"] else "",
                "allow_user_linking": tg_policy["allow_user_linking"],
                "allow_immediate_delivery": tg_policy["allow_immediate_delivery"],
                "include_comment_body_allowed": tg_policy["include_comment_body_allowed"],
                "linked": link_info is not None,
                "link": link_info,
            },
        }
    return payload
