# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
from uuid import uuid4

# Django imports
from django.db import models
from django.conf import settings

from .base import BaseModel


def generate_label_token():
    return uuid4().hex


def generate_token():
    return "plane_api_" + uuid4().hex


# Scopes a token can be restricted to. An empty list keeps the legacy behaviour (full access
# within the user's own permissions). Scopes never grant more than the user's role allows.
API_TOKEN_SCOPES = (
    "read",
    "issues:write",
    "issues:delete",
    "comments:write",
    "worklogs:write",
    "tags:write",
    "cycles:write",
    "modules:write",
    "intake:write",
    "user:settings",
    "workspace:admin",
    "instance:admin",
)

# High-privilege scopes that are NEVER granted implicitly to legacy unscoped (scopes=[]) tokens.
EXPLICIT_OPT_IN_SCOPES = frozenset({"instance:admin"})


def default_token_scopes():
    return []


# Where a token was created. MCP tokens are created in the profile settings (or by the create_agent_token command)
# and are governed by the instance wide MCP policy in God Mode.
API_TOKEN_SOURCE_API = "api"
API_TOKEN_SOURCE_MCP = "mcp"
# Short-lived access tokens issued by the OAuth authorization server of the MCP server (see db.OAuthConnection).
API_TOKEN_SOURCE_OAUTH = "oauth"
API_TOKEN_SOURCES = (
    (API_TOKEN_SOURCE_API, "API"),
    (API_TOKEN_SOURCE_MCP, "MCP"),
    (API_TOKEN_SOURCE_OAUTH, "OAuth"),
)


class APIToken(BaseModel):
    # Meta information
    label = models.CharField(max_length=255, default=generate_label_token)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    last_used = models.DateTimeField(null=True)

    # Token
    token = models.CharField(max_length=255, unique=True, default=generate_token, db_index=True)

    # User Information
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bot_tokens")
    user_type = models.PositiveSmallIntegerField(choices=((0, "Human"), (1, "Bot")), default=0)
    workspace = models.ForeignKey("db.Workspace", related_name="api_tokens", on_delete=models.CASCADE, null=True)
    expired_at = models.DateTimeField(blank=True, null=True)
    is_service = models.BooleanField(default=False)
    allowed_rate_limit = models.CharField(max_length=255, default="60/min")
    scopes = models.JSONField(default=default_token_scopes, blank=True)
    source = models.CharField(max_length=16, choices=API_TOKEN_SOURCES, default=API_TOKEN_SOURCE_API, db_index=True)

    class Meta:
        verbose_name = "API Token"
        verbose_name_plural = "API Tokems"
        db_table = "api_tokens"
        ordering = ("-created_at",)

    def __str__(self):
        return str(self.user.id)

    @property
    def is_scoped(self):
        return bool(self.scopes)

    def has_scope(self, scope):
        # High-privilege scopes must always be granted explicitly on the token.
        if scope in EXPLICIT_OPT_IN_SCOPES:
            return scope in (self.scopes or [])
        # Legacy tokens without scopes keep full access for standard scopes
        if not self.scopes:
            return True
        return scope in self.scopes


class APIActivityLog(BaseModel):
    token_identifier = models.CharField(max_length=255)

    # Request Info
    path = models.CharField(max_length=255)
    method = models.CharField(max_length=10)
    query_params = models.TextField(null=True, blank=True)
    headers = models.TextField(null=True, blank=True)
    body = models.TextField(null=True, blank=True)

    # Response info
    response_code = models.PositiveIntegerField()
    response_body = models.TextField(null=True, blank=True)

    # Meta information
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=512, null=True, blank=True)
    mcp_tool = models.CharField(max_length=128, null=True, blank=True, db_index=True)
    token_source = models.CharField(max_length=16, null=True, blank=True, db_index=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        verbose_name = "API Activity Log"
        verbose_name_plural = "API Activity Logs"
        db_table = "api_activity_logs"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["-created_at"], name="api_activity_created_idx"),
            models.Index(fields=["mcp_tool", "-created_at"], name="api_activity_mcp_tool_idx"),
        ]

    def __str__(self):
        return str(self.token_identifier)
