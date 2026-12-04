# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""User-facing Telegram account linking endpoints, notification scopes helper, and public Telegram webhook."""

# Python imports
import json

# Django imports
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt

# Third party imports
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

# Module imports
from plane.app.views import BaseAPIView
from plane.db.models import Project, ProjectMember, Workspace, WorkspaceMember
from plane.notifications.bot_actions import (
    execute_worker_bot_action,
    verify_worker_api_key,
)
from plane.notifications.telegram_service import (
    _check_redis_rate_limit,
    check_webhook_ip_rate_limit,
    create_link_token,
    get_telegram_policy,
    handle_telegram_update,
    send_test_telegram_message,
    serialize_user_telegram_link,
    unlink_user_telegram,
    verify_webhook_secret,
)
from plane.utils.ip_address import get_client_ip

MAX_TELEGRAM_WEBHOOK_BYTES = 262144  # 256 KB
MAX_WORKER_ACTION_BYTES = 16384  # 16 KB


class UserNotificationScopesEndpoint(BaseAPIView):
    """Return workspaces and projects the current user belongs to, for configuring per-scope notification rules."""

    def get(self, request):
        ws_ids = list(
            WorkspaceMember.objects.filter(
                member=request.user, is_active=True, role__gte=5
            ).values_list("workspace_id", flat=True)
        )
        workspaces = list(
            Workspace.objects.filter(pk__in=ws_ids, deleted_at__isnull=True)
            .order_by("name")
            .values("id", "slug", "name")
        )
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
                "workspaces": [
                    {"id": str(w["id"]), "slug": w["slug"], "name": w["name"]}
                    for w in workspaces
                ],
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


class UserTelegramEndpoint(BaseAPIView):
    """Get Telegram linking status for current user or unlink their Telegram account."""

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


class UserTelegramLinkEndpoint(BaseAPIView):
    """Generate a single-use Telegram deep-link token bound to the authenticated user."""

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


class UserTelegramTestEndpoint(BaseAPIView):
    """Send a test notification to the authenticated user's linked Telegram chat."""

    def post(self, request):
        try:
            payload = send_test_telegram_message(request.user)
        except PermissionError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name="dispatch")
class TelegramWebhookEndpoint(APIView):
    """Public Telegram Bot API webhook receiver authenticated via X-Telegram-Bot-Api-Secret-Token."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        client_ip = get_client_ip(request) or "unknown"
        if not check_webhook_ip_rate_limit(client_ip):
            return Response({"ok": False}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        secret_header = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if not verify_webhook_secret(secret_header):
            return Response({"ok": False}, status=status.HTTP_403_FORBIDDEN)

        raw_body = request.body or b""
        if len(raw_body) > MAX_TELEGRAM_WEBHOOK_BYTES:
            return Response({"ok": False}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

        try:
            update = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except (ValueError, UnicodeDecodeError):
            return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(update, dict):
            return Response({"ok": False}, status=status.HTTP_400_BAD_REQUEST)

        handle_telegram_update(update)
        return Response({"ok": True}, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name="dispatch")
class TelegramWorkerActionEndpoint(APIView):
    """Internal bot action endpoint called by the Cloudflare Worker with Bearer auth."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        if not _check_redis_rate_limit("notif:tg:worker:global", limit=600, window_seconds=60):
            resp = Response({"error": "rate_limited"}, status=status.HTTP_429_TOO_MANY_REQUESTS)
            resp["Cache-Control"] = "no-store"
            return resp

        if not verify_worker_api_key(request.headers.get("Authorization")):
            resp = Response({"error": "unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)
            resp["Cache-Control"] = "no-store"
            return resp

        raw_body = request.body or b""
        if len(raw_body) > MAX_WORKER_ACTION_BYTES:
            resp = Response({"error": "payload_too_large"}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
            resp["Cache-Control"] = "no-store"
            return resp

        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else None
        except (ValueError, UnicodeDecodeError):
            resp = Response({"error": "invalid_json"}, status=status.HTTP_400_BAD_REQUEST)
            resp["Cache-Control"] = "no-store"
            return resp

        if not isinstance(payload, dict):
            resp = Response({"error": "invalid_payload"}, status=status.HTTP_400_BAD_REQUEST)
            resp["Cache-Control"] = "no-store"
            return resp

        result, http_status = execute_worker_bot_action(
            payload,
            request.headers.get("Idempotency-Key"),
        )
        resp = Response(result, status=http_status)
        resp["Cache-Control"] = "no-store"
        return resp
