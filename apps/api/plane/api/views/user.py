# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import re
import zoneinfo

# Third party imports
import pytz
from drf_spectacular.utils import OpenApiResponse
from rest_framework import serializers as drf_serializers, status
from rest_framework.response import Response

# Module imports
from plane.api.serializers import UserLiteSerializer
from plane.api.views.base import BaseAPIView
from plane.db.models import Profile, Project, ProjectMember, User, Workspace, WorkspaceMember
from plane.license.models import (
    INSTANCE_ADMIN_ROLE,
    INSTANCE_SUPER_ADMIN_ROLE,
    Instance,
    InstanceAdmin,
)
from plane.notifications.preferences import (
    get_or_create_preference,
    serialize_user_notification_preferences,
    update_user_notification_preferences,
)
from plane.notifications.telegram_service import (
    create_link_token,
    get_telegram_policy,
    send_test_telegram_message,
    serialize_user_telegram_link,
    unlink_user_telegram,
)
from plane.utils.mcp import get_mcp_policy, is_mcp_request
from plane.utils.openapi import USER_EXAMPLE
from plane.utils.openapi.decorators import user_docs

ALLOWED_NOTIFICATION_VIEW_MODES = ("full", "compact")
ALLOWED_THEME_KEYS = {
    "theme",
    "primary",
    "background",
    "darkPalette",
    "text",
    "sidebarBackground",
    "sidebarText",
    "palette",
}
ALLOWED_THEME_MODES = {"light", "dark", "system", "custom", "light-contrast", "dark-contrast"}
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")


def _instance_admin_role(user) -> int | None:
    instance = Instance.objects.first()
    if instance is None:
        return None
    return (
        InstanceAdmin.objects.using("default")
        .filter(instance=instance, user=user)
        .values_list("role", flat=True)
        .first()
    )


class UserEndpoint(BaseAPIView):
    serializer_class = UserLiteSerializer
    model = User

    @user_docs(
        operation_id="get_current_user",
        summary="Get current user",
        description="Retrieve the authenticated user's profile information including basic details and admin roles.",
        responses={
            200: OpenApiResponse(
                description="Current user profile",
                response=UserLiteSerializer,
                examples=[USER_EXAMPLE],
            ),
        },
    )
    def get(self, request):
        serializer = UserLiteSerializer(request.user)
        data = dict(serializer.data)
        admin_role = _instance_admin_role(request.user)
        data["username"] = request.user.username
        data["is_bot"] = bool(request.user.is_bot)
        data["user_timezone"] = request.user.user_timezone
        data["is_instance_admin"] = bool(admin_role is not None and admin_role >= INSTANCE_ADMIN_ROLE)
        data["is_instance_super_admin"] = bool(admin_role is not None and admin_role >= INSTANCE_SUPER_ADMIN_ROLE)
        data["instance_admin_role"] = admin_role
        api_token = getattr(request, "api_token", None)
        if api_token is not None:
            data["token_scopes"] = list(api_token.scopes or [])
            data["token_workspace"] = api_token.workspace.slug if api_token.workspace_id else None
        return Response(data, status=status.HTTP_200_OK)


def token_workspaces(request):
    """Workspaces the token can work in: its own workspace, or every workspace of the user for an unbound token."""
    memberships = WorkspaceMember.objects.filter(member=request.user, is_active=True, role__gt=3)
    workspaces = Workspace.objects.filter(pk__in=memberships.values("workspace_id"), deleted_at__isnull=True)
    api_token = getattr(request, "api_token", None)
    if api_token is not None and api_token.workspace_id:
        workspaces = workspaces.filter(pk=api_token.workspace_id)
    return workspaces.order_by("name")


class UserWorkspacesEndpoint(BaseAPIView):
    model = Workspace

    def get(self, request):
        workspaces = list(token_workspaces(request))
        role_by_ws = dict(
            WorkspaceMember.objects.filter(
                member=request.user, is_active=True, workspace_id__in=[w.id for w in workspaces]
            ).values_list("workspace_id", "role")
        )
        return Response(
            [
                {
                    "id": str(workspace.id),
                    "slug": workspace.slug,
                    "name": workspace.name,
                    "role": role_by_ws.get(workspace.id),
                }
                for workspace in workspaces
            ],
            status=status.HTTP_200_OK,
        )


class UserTokenEndpoint(BaseAPIView):
    """What the MCP server needs to know about a token before serving a request: is it valid, where does it work."""

    model = User

    def get_throttles(self):
        return []

    def get(self, request):
        api_token = getattr(request, "api_token", None)
        workspaces = list(token_workspaces(request))
        admin_role = _instance_admin_role(request.user)
        is_inst_admin = bool(admin_role is not None and admin_role >= INSTANCE_ADMIN_ROLE)
        is_super = bool(admin_role is not None and admin_role >= INSTANCE_SUPER_ADMIN_ROLE)
        if is_inst_admin:
            admin_workspaces = [workspace.slug for workspace in workspaces]
        else:
            admin_ws_ids = set(
                WorkspaceMember.objects.filter(
                    member=request.user,
                    is_active=True,
                    role=20,
                    workspace_id__in=[workspace.id for workspace in workspaces],
                ).values_list("workspace_id", flat=True)
            )
            admin_workspaces = [workspace.slug for workspace in workspaces if workspace.id in admin_ws_ids]
        payload = {
            "active": True,
            "source": getattr(api_token, "source", None),
            "scopes": list(getattr(api_token, "scopes", None) or []),
            "workspace": api_token.workspace.slug if api_token is not None and api_token.workspace_id else None,
            "workspaces": [workspace.slug for workspace in workspaces],
            "expires_at": getattr(api_token, "expired_at", None),
            "is_instance_super_admin": is_super,
            "admin_workspaces": admin_workspaces,
        }
        if is_mcp_request(request, api_token):
            payload["policy_allowed_scopes"] = list(get_mcp_policy().get("allowed_scopes", []))
        return Response(payload, status=status.HTTP_200_OK)


class UserSettingsV1Endpoint(BaseAPIView):
    """Read and update the authenticated user's own account & profile preferences."""

    model = User
    token_scopes = {"GET": "read", "PATCH": "user:settings"}

    @staticmethod
    def _serialize(user: User, profile: Profile) -> dict:
        return {
            "id": str(user.id),
            "email": user.email,
            "username": user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
            "cover_image_url": user.cover_image_url,
            "user_timezone": user.user_timezone,
            "language": profile.language,
            "theme": profile.theme,
            "start_of_the_week": profile.start_of_the_week,
            "role": profile.role,
            "use_case": profile.use_case,
            "notification_view_mode": profile.notification_view_mode,
            "is_app_rail_docked": profile.is_app_rail_docked,
        }

    def get(self, request):
        profile, _ = Profile.objects.get_or_create(user=request.user)
        return Response(self._serialize(request.user, profile), status=status.HTTP_200_OK)

    def patch(self, request):
        if not isinstance(request.data, dict):
            return Response({"error": "JSON object expected."}, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        profile, _ = Profile.objects.get_or_create(user=user)

        allowed_fields = {
            "first_name",
            "last_name",
            "display_name",
            "user_timezone",
            "language",
            "theme",
            "start_of_the_week",
            "role",
            "use_case",
            "notification_view_mode",
            "is_app_rail_docked",
        }
        unknown = set(request.data.keys()) - allowed_fields
        if unknown:
            return Response(
                {"error": f"Unsupported or read-only fields: {', '.join(sorted(unknown))}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user_fields = []
        profile_fields = []

        for field in ("first_name", "last_name", "display_name"):
            if field in request.data:
                val = request.data[field]
                if not isinstance(val, str) or len(val.strip()) > 255:
                    return Response(
                        {field: "Must be a string up to 255 characters."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                cleaned = val.strip()
                if field == "display_name" and not cleaned:
                    return Response(
                        {"display_name": "Display name cannot be empty."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                setattr(user, field, cleaned)
                user_fields.append(field)

        if "user_timezone" in request.data:
            tz = request.data["user_timezone"]
            if not isinstance(tz, str) or tz not in pytz.all_timezones_set:
                return Response({"user_timezone": "Invalid IANA timezone."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                zoneinfo.ZoneInfo(tz)
            except (zoneinfo.ZoneInfoNotFoundError, ValueError, KeyError):
                return Response({"user_timezone": "Invalid IANA timezone."}, status=status.HTTP_400_BAD_REQUEST)
            user.user_timezone = tz
            user_fields.append("user_timezone")

        if "language" in request.data:
            lang = request.data["language"]
            if not isinstance(lang, str) or not (2 <= len(lang.strip()) <= 16):
                return Response({"language": "Invalid language code."}, status=status.HTTP_400_BAD_REQUEST)
            profile.language = lang.strip()
            profile_fields.append("language")

        if "theme" in request.data:
            theme = request.data["theme"]
            if not isinstance(theme, dict):
                return Response({"theme": "Must be a JSON object."}, status=status.HTTP_400_BAD_REQUEST)
            bad_keys = set(theme.keys()) - ALLOWED_THEME_KEYS
            if bad_keys:
                return Response(
                    {"theme": f"Unknown theme keys: {', '.join(sorted(bad_keys))}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            for k, v in theme.items():
                if k == "darkPalette":
                    if not isinstance(v, bool):
                        return Response(
                            {"theme": "'darkPalette' must be a boolean."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                elif k == "theme":
                    if not isinstance(v, str) or v not in ALLOWED_THEME_MODES:
                        return Response(
                            {"theme": f"'theme' must be one of: {', '.join(sorted(ALLOWED_THEME_MODES))}"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                elif k in ("primary", "background", "text", "sidebarBackground", "sidebarText"):
                    if v is not None and (not isinstance(v, str) or not HEX_COLOR_RE.match(v)):
                        return Response(
                            {"theme": f"'{k}' must be a hex color like #3f76ff."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                elif k == "palette":
                    if v is not None and (not isinstance(v, str) or len(v) > 64):
                        return Response(
                            {"theme": "'palette' must be a string up to 64 characters."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
            profile.theme = {**(profile.theme if isinstance(profile.theme, dict) else {}), **theme}
            profile_fields.append("theme")

        if "start_of_the_week" in request.data:
            sow = request.data["start_of_the_week"]
            if not isinstance(sow, int) or isinstance(sow, bool) or not (0 <= sow <= 6):
                return Response(
                    {"start_of_the_week": "Must be an integer from 0 (Sunday) to 6 (Saturday)."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            profile.start_of_the_week = sow
            profile_fields.append("start_of_the_week")

        for field in ("role", "use_case"):
            if field in request.data:
                val = request.data[field]
                if val is not None and (not isinstance(val, str) or len(val) > 300):
                    return Response(
                        {field: "Must be a string up to 300 characters or null."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                setattr(profile, field, val)
                profile_fields.append(field)

        if "notification_view_mode" in request.data:
            mode = request.data["notification_view_mode"]
            if mode not in ALLOWED_NOTIFICATION_VIEW_MODES:
                return Response(
                    {"notification_view_mode": f"Must be one of: {', '.join(ALLOWED_NOTIFICATION_VIEW_MODES)}"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            profile.notification_view_mode = mode
            profile_fields.append("notification_view_mode")

        if "is_app_rail_docked" in request.data:
            val = request.data["is_app_rail_docked"]
            if not isinstance(val, bool):
                return Response({"is_app_rail_docked": "Must be a boolean."}, status=status.HTTP_400_BAD_REQUEST)
            profile.is_app_rail_docked = val
            profile_fields.append("is_app_rail_docked")

        if user_fields:
            user.save(update_fields=[*user_fields, "updated_at"])
        if profile_fields:
            profile.save(update_fields=[*profile_fields, "updated_at"])

        return Response(self._serialize(user, profile), status=status.HTTP_200_OK)


class UserNotificationPreferencesV1Endpoint(BaseAPIView):
    """Read and update the authenticated user's Email & Telegram notification preferences."""

    model = User
    token_scopes = {"GET": "read", "PATCH": "user:settings"}

    @staticmethod
    def _restricted_workspace_id(request):
        api_token = getattr(request, "api_token", None)
        return getattr(api_token, "workspace_id", None) if api_token is not None else None

    def get(self, request):
        pref = get_or_create_preference(request.user)
        return Response(
            serialize_user_notification_preferences(
                pref,
                include_channel_status=True,
                restricted_workspace_id=self._restricted_workspace_id(request),
            ),
            status=status.HTTP_200_OK,
        )

    def patch(self, request):
        restricted_ws_id = self._restricted_workspace_id(request)
        try:
            pref = update_user_notification_preferences(
                request.user, request.data, restricted_workspace_id=restricted_ws_id
            )
        except drf_serializers.ValidationError as exc:
            return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            serialize_user_notification_preferences(
                pref,
                include_channel_status=True,
                restricted_workspace_id=restricted_ws_id,
            ),
            status=status.HTTP_200_OK,
        )


class UserNotificationScopesV1Endpoint(BaseAPIView):
    """List workspaces and projects accessible to the user for configuring notification overrides."""

    model = User
    token_scopes = {"GET": "read"}

    def get(self, request):
        ws_qs = token_workspaces(request)
        ws_ids = list(ws_qs.values_list("id", flat=True))
        workspaces = [{"id": str(w.id), "slug": w.slug, "name": w.name} for w in ws_qs]
        proj_ids = list(
            ProjectMember.objects.filter(
                member=request.user, is_active=True, workspace_id__in=ws_ids
            ).values_list("project_id", flat=True)
        )
        projects = list(
            Project.objects.filter(pk__in=proj_ids, deleted_at__isnull=True, archived_at__isnull=True)
            .order_by("name")
            .values("id", "name", "identifier", "workspace_id")
        )
        return Response(
            {
                "workspaces": workspaces,
                "projects": [
                    {
                        "id": str(p["id"]),
                        "name": p["name"],
                        "identifier": p["identifier"],
                        "workspace_id": str(p["workspace_id"]),
                    }
                    for p in projects
                ],
            },
            status=status.HTTP_200_OK,
        )


class UserTelegramV1Endpoint(BaseAPIView):
    """Inspect Telegram linking status or unlink own Telegram account."""

    model = User
    token_scopes = {"GET": "read", "DELETE": "user:settings"}

    def get(self, request):
        policy = get_telegram_policy()
        link = serialize_user_telegram_link(request.user.id)
        return Response(
            {
                "instance_enabled": policy["active"],
                "allow_user_linking": policy["allow_user_linking"],
                "bot_username": policy["bot_username"] if policy["active"] else "",
                "bot_display_name": policy["bot_display_name"] if policy["active"] else "",
                "linked": link is not None,
                "link": link,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request):
        unlink_user_telegram(request.user, notify_chat=True)
        return Response({"unlinked": True}, status=status.HTTP_200_OK)


class UserTelegramLinkV1Endpoint(BaseAPIView):
    """Generate a single-use Telegram deep-link token for the authenticated user."""

    model = User
    token_scopes = {"POST": "user:settings"}

    def post(self, request):
        try:
            payload = create_link_token(request.user)
        except PermissionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        response = Response(payload, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response


class UserTelegramTestV1Endpoint(BaseAPIView):
    """Send a test Telegram notification to the authenticated user's linked chat."""

    model = User
    token_scopes = {"POST": "user:settings"}

    def post(self, request):
        try:
            payload = send_test_telegram_message(request.user)
        except PermissionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload, status=status.HTTP_200_OK)
