# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import os
import re
from collections import Counter
from datetime import timedelta
from urllib.parse import urljoin

# Django imports
from django.conf import settings
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

# Third party imports
import requests
from rest_framework import status
from rest_framework.response import Response

# Module imports
from .base import BaseAPIView
from plane.api.rate_limit import is_valid_rate
from plane.db.models import APIActivityLog, APIToken
from plane.db.models.api import API_TOKEN_SCOPES, API_TOKEN_SOURCE_MCP, API_TOKEN_SOURCE_OAUTH
from plane.license.api.permissions import InstanceAdminPermission
from plane.license.models import McpSettings
from plane.utils import oauth
from plane.utils.mcp import (
    McpSettingsSerializer,
    get_mcp_policy,
    invalidate_mcp_policy,
    token_payload,
)

TOOL_PATTERN = re.compile(r"'X-Mcp-Tool':\s*'([^']{1,100})'", re.IGNORECASE)


def public_endpoint():
    base = (settings.APP_BASE_URL or os.environ.get("APP_BASE_URL") or "").rstrip("/")
    return f"{base}/mcp" if base else "/mcp"


def mcp_health():
    """Ask the MCP container (reachable on the internal network) for its health."""
    url = urljoin(os.environ.get("MCP_INTERNAL_URL", "http://mcp:3000").rstrip("/") + "/", "mcp/health")
    try:
        response = requests.get(url, timeout=2)
        response.raise_for_status()
        data = response.json()
        return {"status": "ok", "version": data.get("version"), "name": data.get("name")}
    except Exception:
        return {"status": "unavailable", "version": None, "name": None}


def mcp_calls(since, limit=200):
    """Recent MCP calls from the API request log (only available when the log lives in PostgreSQL)."""
    logs = APIActivityLog.objects.filter(created_at__gte=since, headers__icontains="x-mcp-tool").order_by("-created_at")
    rows = []
    for log in logs[:limit]:
        match = TOOL_PATTERN.search(log.headers or "")
        rows.append(
            {
                "id": str(log.id),
                "tool": match.group(1) if match else None,
                "method": log.method,
                "path": log.path,
                "status": log.response_code,
                "created_at": log.created_at,
            }
        )
    return rows


class McpSettingsEndpoint(BaseAPIView):
    """Instance wide MCP policy, health and usage numbers for God Mode."""

    permission_classes = [InstanceAdminPermission]

    def payload(self):
        now = timezone.now()
        tokens = APIToken.objects.filter(source="mcp")
        not_expired = Q(expired_at__isnull=True) | Q(expired_at__gt=now)
        day_ago = now - timedelta(hours=24)
        recent = mcp_calls(day_ago)
        top_tools = Counter(row["tool"] for row in recent if row["tool"]).most_common(5)
        return {
            "settings": get_mcp_policy(),
            "available_scopes": list(API_TOKEN_SCOPES),
            "endpoint": public_endpoint(),
            "health": mcp_health(),
            "stats": {
                "tokens_total": tokens.count(),
                "tokens_active": tokens.filter(not_expired, is_active=True).count(),
                "tokens_used_24h": tokens.filter(last_used__gte=day_ago).count(),
                "oauth_connections": oauth.active_connections().count(),
                "calls_24h": len(recent),
                "calls_24h_truncated": len(recent) >= 200,
                "errors_24h": sum(1 for row in recent if row["status"] >= 400),
                "top_tools": [{"tool": tool, "calls": calls} for tool, calls in top_tools],
            },
        }

    def get(self, request):
        return Response(self.payload(), status=status.HTTP_200_OK)

    def patch(self, request):
        serializer = McpSettingsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        row = McpSettings.load()
        old_rate = row.default_rate_limit
        for field, value in serializer.validated_data.items():
            setattr(row, field, value)
        row.updated_by = request.user
        row.save()
        if "default_rate_limit" in serializer.validated_data and row.default_rate_limit != old_rate:
            new_rate = row.default_rate_limit
            # Apply the updated policy rate limit immediately to active OAuth connections and
            # profile-created MCP tokens (instead of leaving them stuck on the old limit).
            APIToken.objects.filter(source=API_TOKEN_SOURCE_OAUTH).update(allowed_rate_limit=new_rate)
            APIToken.objects.filter(source=API_TOKEN_SOURCE_MCP).filter(
                Q(allowed_rate_limit=old_rate) | Q(description="Created in the profile settings for an MCP client")
            ).update(allowed_rate_limit=new_rate)
        invalidate_mcp_policy()
        return Response(self.payload(), status=status.HTTP_200_OK)


class McpTokensEndpoint(BaseAPIView):
    """Every MCP token of the instance. Administrators can revoke, restore and delete them."""

    permission_classes = [InstanceAdminPermission]

    def get(self, request):
        tokens = APIToken.objects.filter(source="mcp").select_related("user", "workspace").order_by("-created_at")[:500]
        return Response([token_payload(token) for token in tokens], status=status.HTTP_200_OK)

    def patch(self, request, pk):
        token = get_object_or_404(APIToken.objects.select_related("user", "workspace"), pk=pk, source="mcp")
        update_fields = []
        if "is_active" in request.data:
            if not isinstance(request.data["is_active"], bool):
                return Response({"error": "is_active (true/false) is required"}, status=status.HTTP_400_BAD_REQUEST)
            token.is_active = request.data["is_active"]
            update_fields.append("is_active")
        if "allowed_rate_limit" in request.data:
            rate = request.data["allowed_rate_limit"]
            if not isinstance(rate, str) or not is_valid_rate(rate):
                return Response(
                    {"error": "Use a format like 60/min, 10/s or 1000/hour."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            token.allowed_rate_limit = rate.strip()
            update_fields.append("allowed_rate_limit")
        if not update_fields:
            return Response(
                {"error": "Provide is_active or allowed_rate_limit."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        token.save(update_fields=[*update_fields, "updated_at"])
        return Response(token_payload(token), status=status.HTTP_200_OK)

    def delete(self, request, pk):
        token = get_object_or_404(APIToken, pk=pk, source="mcp")
        token.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class McpActivityEndpoint(BaseAPIView):
    """Recent MCP tool calls. Never exposes tokens: only the tool name, status and time."""

    permission_classes = [InstanceAdminPermission]

    def get(self, request):
        try:
            limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
        except (TypeError, ValueError):
            limit = 50
        since = timezone.now() - timedelta(days=7)
        return Response(mcp_calls(since, limit), status=status.HTTP_200_OK)


class McpOAuthConnectionsEndpoint(BaseAPIView):
    """Applications that users connected through OAuth. Administrators can disconnect any of them."""

    permission_classes = [InstanceAdminPermission]

    def get(self, request):
        rows = []
        for connection in oauth.active_connections().order_by("-created_at")[:500]:
            rows.append(
                {
                    **oauth.connection_payload(connection),
                    "user": {
                        "id": str(connection.user_id),
                        "display_name": connection.user.display_name,
                        "email": connection.user.email,
                    },
                }
            )
        return Response(rows, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        connection = get_object_or_404(oauth.active_connections(), pk=pk)
        oauth.revoke_connection(connection)
        return Response(status=status.HTTP_204_NO_CONTENT)
