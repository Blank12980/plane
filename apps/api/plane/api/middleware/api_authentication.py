# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Django imports
from django.utils import timezone
from django.db.models import Q

# Third party imports
from rest_framework import authentication
from rest_framework.exceptions import AuthenticationFailed

# Module imports
from plane.db.models import APIToken
from plane.utils.mcp import get_mcp_policy, is_mcp_request


class APIKeyAuthentication(authentication.BaseAuthentication):
    """
    Authentication with an API Key
    """

    www_authenticate_realm = "api"
    media_type = "application/json"
    auth_header_name = "X-Api-Key"

    def get_api_token(self, request):
        return request.headers.get(self.auth_header_name)

    def validate_api_token(self, token):
        try:
            api_token = (
                APIToken.objects.using("default")
                .select_related("user")
                .get(
                    Q(Q(expired_at__gt=timezone.now()) | Q(expired_at__isnull=True)),
                    token=token,
                    is_active=True,
                    user__is_active=True,
                )
            )
        except APIToken.DoesNotExist:
            raise AuthenticationFailed("Given API token is not valid")

        # Debounce last_used writes to at most once per 60s to avoid DB write amplification
        now = timezone.now()
        if api_token.last_used is None or (now - api_token.last_used).total_seconds() >= 60:
            api_token.last_used = now
            api_token.save(update_fields=["last_used"])
        return api_token

    def authenticate(self, request):
        token = self.get_api_token(request=request)
        if not token:
            return None

        # Validate the API token
        api_token = self.validate_api_token(token)
        # Mirror onto the underlying Django HttpRequest immediately after validation so even
        # policy-rejected MCP/OAuth calls remain properly attributed in APITokenLogMiddleware.
        request.api_token = api_token
        raw_request = getattr(request, "_request", None)
        if raw_request is not None:
            raw_request.api_token = api_token
            raw_request.api_auth_user_id = api_token.user_id

        # The instance administrator can switch MCP off for everybody: neither the MCP server nor MCP tokens work then.
        if is_mcp_request(request, api_token):
            policy = get_mcp_policy()
            if not policy["enabled"]:
                raise AuthenticationFailed("MCP is switched off by the instance administrator.")
            if api_token.source == "oauth" and not policy["allow_oauth"]:
                raise AuthenticationFailed("OAuth connections are switched off by the instance administrator.")
        return api_token.user, api_token.token
