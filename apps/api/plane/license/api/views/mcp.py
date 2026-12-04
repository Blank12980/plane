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
from django.core.cache import cache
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
from plane.license.api.permissions import InstanceAdminPermission, InstanceSuperAdminPermission
from plane.license.models import McpSettings
from plane.settings.mongo import MongoConnection
from plane.utils import oauth
from plane.utils.mcp import (
    McpSettingsSerializer,
    get_mcp_policy,
    invalidate_mcp_policy,
    token_payload,
)

# Match both Python repr ('X-Mcp-Tool': 'name') and JSON ("X-Mcp-Tool": "name")
TOOL_PATTERN = re.compile(r"""['"]X-Mcp-Tool['"]\s*:\s*['"]([^'"]{1,128})['"]""", re.IGNORECASE)


def public_endpoint():
    base = (settings.APP_BASE_URL or os.environ.get("APP_BASE_URL") or "").rstrip("/")
    return f"{base}/mcp" if base else "/mcp"


MCP_HEALTH_CACHE_KEY = "mcp:health:v1"
MCP_HEALTH_CACHE_SECONDS = 10


def mcp_health():
    """Ask the MCP container (reachable on the internal network) for its health, cached briefly."""
    try:
        cached = cache.get(MCP_HEALTH_CACHE_KEY)
        if cached is not None:
            return cached
    except Exception:
        pass
    url = urljoin(os.environ.get("MCP_INTERNAL_URL", "http://mcp:3000").rstrip("/") + "/", "mcp/health")
    try:
        response = requests.get(url, timeout=2, allow_redirects=False)
        response.raise_for_status()
        data = response.json()
        result = {"status": "ok", "version": data.get("version"), "name": data.get("name")}
    except Exception:
        result = {"status": "unavailable", "version": None, "name": None}
    try:
        cache.set(MCP_HEALTH_CACHE_KEY, result, MCP_HEALTH_CACHE_SECONDS)
    except Exception:
        pass
    return result


def extract_mcp_tool(headers: str | None, mcp_tool: str | None = None) -> str | None:
    if mcp_tool:
        return mcp_tool
    if not headers:
        return None
    match = TOOL_PATTERN.search(headers)
    return match.group(1) if match else None


def mcp_activity_queryset(since):
    return (
        APIActivityLog.objects.filter(created_at__gte=since)
        .filter(
            (Q(mcp_tool__isnull=False) & ~Q(mcp_tool=""))
            | Q(token_source__in=(API_TOKEN_SOURCE_MCP, API_TOKEN_SOURCE_OAUTH))
            | Q(headers__icontains="x-mcp-tool")
        )
        .select_related("created_by")
        .order_by("-created_at")
    )


def _mongo_mcp_calls(since, limit=200):
    """Best-effort fallback read from MongoDB for historical logs recorded when MongoDB was the only sink."""
    if not MongoConnection.is_configured():
        return []
    try:
        collection = MongoConnection.get_collection("api_activity_logs")
        if collection is None:
            return []
        cursor = (
            collection.find(
                {
                    "created_at": {"$gte": since},
                    "$or": [
                        {"mcp_tool": {"$exists": True, "$ne": None}},
                        {"token_source": {"$in": [API_TOKEN_SOURCE_MCP, API_TOKEN_SOURCE_OAUTH]}},
                        {"headers": {"$regex": "x-mcp-tool", "$options": "i"}},
                    ],
                }
            )
            .sort("created_at", -1)
            .limit(limit)
        )
        rows = []
        for doc in cursor:
            rows.append(
                {
                    "id": str(doc.get("_id")),
                    "tool": extract_mcp_tool(doc.get("headers"), doc.get("mcp_tool")),
                    "method": doc.get("method"),
                    "path": doc.get("path"),
                    "status": int(doc.get("response_code") or 0),
                    "duration_ms": doc.get("duration_ms"),
                    "token_source": doc.get("token_source"),
                    "user": None,
                    "created_at": doc.get("created_at"),
                }
            )
        return rows
    except Exception:
        return []


def _serialize_activity_row(log: APIActivityLog) -> dict:
    user_payload = None
    if log.created_by_id and getattr(log, "created_by", None) is not None:
        user_payload = {
            "id": str(log.created_by_id),
            "display_name": log.created_by.display_name,
            "email": log.created_by.email,
        }
    return {
        "id": str(log.id),
        "tool": extract_mcp_tool(log.headers, log.mcp_tool),
        "method": log.method,
        "path": log.path,
        "status": log.response_code,
        "duration_ms": log.duration_ms,
        "token_source": log.token_source,
        "user": user_payload,
        "created_at": log.created_at,
    }


def mcp_calls(since, limit=200, *, tool_filter: str | None = None, status_filter: str | None = None):
    """Recent MCP calls from PostgreSQL (with MongoDB fallback for historical records).

    Tool filtering strictly matches the parsed MCP tool name and NEVER searches arbitrary headers
    (preventing blind header-exfiltration oracles).
    """
    qs = mcp_activity_queryset(since)
    if status_filter == "ok":
        qs = qs.filter(response_code__lt=400)
    elif status_filter == "error":
        qs = qs.filter(response_code__gte=400)
    elif status_filter and status_filter.isdigit():
        qs = qs.filter(response_code=int(status_filter))

    if tool_filter:
        needle = tool_filter.lower()
        # Fast indexed path for rows with structured mcp_tool, plus safe parsed-tool check on recent legacy rows
        indexed_rows = [_serialize_activity_row(log) for log in qs.filter(mcp_tool__icontains=tool_filter)[:limit]]
        if len(indexed_rows) >= limit:
            return indexed_rows[:limit]
        seen_ids = {r["id"] for r in indexed_rows}
        for log in qs.filter(Q(mcp_tool__isnull=True) | Q(mcp_tool=""))[: max(limit * 2, 200)]:
            row = _serialize_activity_row(log)
            if row["id"] in seen_ids:
                continue
            if row["tool"] and needle in row["tool"].lower():
                indexed_rows.append(row)
                seen_ids.add(row["id"])
                if len(indexed_rows) >= limit:
                    break
        indexed_rows.sort(key=lambda r: r["created_at"], reverse=True)
        return indexed_rows[:limit]

    rows = [_serialize_activity_row(log) for log in qs[:limit]]
    if not rows and not status_filter:
        rows = _mongo_mcp_calls(since, limit=limit)
    return rows


def mcp_stats_24h(since):
    qs = mcp_activity_queryset(since)
    total_count = qs.count()
    if total_count == 0 and MongoConnection.is_configured():
        mongo_rows = _mongo_mcp_calls(since, limit=200)
        if mongo_rows:
            top_tools = Counter(row["tool"] for row in mongo_rows if row["tool"]).most_common(5)
            return {
                "calls_24h": len(mongo_rows),
                "calls_24h_truncated": len(mongo_rows) >= 200,
                "errors_24h": sum(1 for row in mongo_rows if row["status"] >= 400),
                "top_tools": [{"tool": tool, "calls": calls} for tool, calls in top_tools],
            }

    errors_count = qs.filter(response_code__gte=400).count()
    sample_limit = 2000
    tool_counter: Counter = Counter()
    for mcp_tool, headers in qs.values_list("mcp_tool", "headers")[:sample_limit]:
        tool_name = extract_mcp_tool(headers, mcp_tool)
        if tool_name:
            tool_counter[tool_name] += 1
    top_tools = tool_counter.most_common(5)
    return {
        "calls_24h": total_count,
        "calls_24h_truncated": total_count > sample_limit,
        "errors_24h": errors_count,
        "top_tools": [{"tool": tool, "calls": calls} for tool, calls in top_tools],
    }


class McpSettingsEndpoint(BaseAPIView):
    """Instance wide MCP policy, health and usage numbers for God Mode."""

    def get_permissions(self):
        if self.request.method == "PATCH":
            return [InstanceSuperAdminPermission()]
        return [InstanceAdminPermission()]

    def payload(self):
        now = timezone.now()
        tokens = APIToken.objects.filter(source="mcp")
        not_expired = Q(expired_at__isnull=True) | Q(expired_at__gt=now)
        day_ago = now - timedelta(hours=24)
        call_stats = mcp_stats_24h(day_ago)
        last_log = mcp_activity_queryset(now - timedelta(days=30)).values_list("created_at", flat=True).first()
        celery_imports = getattr(settings, "CELERY_IMPORTS", ())
        return {
            "settings": get_mcp_policy(),
            "available_scopes": list(API_TOKEN_SCOPES),
            "endpoint": public_endpoint(),
            "health": mcp_health(),
            "logging": {
                "storage": "postgresql+mongodb" if MongoConnection.is_configured() else "postgresql",
                "direct_mcp_capture": True,
                "worker_task_registered": "plane.bgtasks.logger_task" in celery_imports,
                "last_call_at": last_log,
            },
            "stats": {
                "tokens_total": tokens.count(),
                "tokens_active": tokens.filter(not_expired, is_active=True).count(),
                "tokens_used_24h": tokens.filter(last_used__gte=day_ago).count(),
                "oauth_connections": oauth.active_connections().count(),
                **call_stats,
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
    """Every MCP token of the instance. Super administrators can revoke, restore and delete them."""

    def get_permissions(self):
        if self.request.method in ("PATCH", "DELETE"):
            return [InstanceSuperAdminPermission()]
        return [InstanceAdminPermission()]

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
    """Recent MCP tool calls. Never exposes tokens: only tool name, caller, duration, status and time."""

    permission_classes = [InstanceAdminPermission]

    def get(self, request):
        from plane.license.api.views.ai import _check_admin_action_rate_limit

        if not _check_admin_action_rate_limit(request.user.id, "mcp_activity", limit=60, window_seconds=60):
            return Response(
                {"error": "Too many MCP activity queries. Please wait a minute."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        try:
            limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
        except (TypeError, ValueError):
            limit = 50
        try:
            days = max(1, min(int(request.query_params.get("days", 7)), 30))
        except (TypeError, ValueError):
            days = 7
        tool_filter = (request.query_params.get("tool") or "").strip()[:128] or None
        status_filter = (request.query_params.get("status") or "").strip().lower() or None
        if status_filter not in (None, "ok", "error") and not status_filter.isdigit():
            status_filter = None

        since = timezone.now() - timedelta(days=days)
        rows = mcp_calls(since, limit, tool_filter=tool_filter, status_filter=status_filter)
        return Response(rows, status=status.HTTP_200_OK)


class McpOAuthConnectionsEndpoint(BaseAPIView):
    """Applications that users connected through OAuth. Super administrators can disconnect any of them."""

    def get_permissions(self):
        if self.request.method == "DELETE":
            return [InstanceSuperAdminPermission()]
        return [InstanceAdminPermission()]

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
