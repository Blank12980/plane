# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python import
from typing import Optional

# Django import
from django.shortcuts import get_object_or_404

# Third party
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response

# Module import
from .base import BaseAPIView
from plane.app.serializers import APITokenReadSerializer, APITokenSerializer
from plane.app.serializers.api import APITokenCreateSerializer
from plane.db.models import APIToken
from plane.db.models.api import API_TOKEN_SOURCE_API


class ApiTokenEndpoint(BaseAPIView):
    def post(self, request: Request) -> Response:
        user_type = 1 if request.user.is_bot else 0
        creation = APITokenCreateSerializer(data=request.data, context={"request": request})
        creation.is_valid(raise_exception=True)
        api_token = creation.save(user=request.user, user_type=user_type)

        serializer = APITokenSerializer(api_token)
        # Token secret is only visible while creating; never cache
        response = Response(serializer.data, status=status.HTTP_201_CREATED)
        response["Cache-Control"] = "no-store"
        return response

    def get(self, request: Request, pk: Optional[str] = None) -> Response:
        # Strictly isolate personal API tokens from MCP/OAuth tokens managed under their own policies.
        base_qs = APIToken.objects.filter(user=request.user, is_service=False, source=API_TOKEN_SOURCE_API)
        if pk is None:
            serializer = APITokenReadSerializer(base_qs, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        api_token = get_object_or_404(base_qs, pk=pk)
        serializer = APITokenReadSerializer(api_token)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def delete(self, request: Request, pk: str) -> Response:
        api_token = get_object_or_404(
            APIToken, user=request.user, pk=pk, is_service=False, source=API_TOKEN_SOURCE_API
        )
        api_token.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def patch(self, request: Request, pk: str) -> Response:
        # Scopes and token secrets are immutable on PATCH to prevent scope escalation / policy bypass.
        api_token = get_object_or_404(
            APIToken, user=request.user, pk=pk, is_service=False, source=API_TOKEN_SOURCE_API
        )
        if isinstance(request.data, dict) and "scopes" in request.data:
            return Response(
                {"scopes": ["Token scopes cannot be modified after creation. Create a new token instead."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = APITokenSerializer(api_token, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            # Never return plaintext token secret on PATCH
            return Response(APITokenReadSerializer(api_token).data, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
