# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""God Mode endpoints for AI Providers, API Keys, Models, Benchmarks, Request Logs, and Media Assets."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, InvalidOperation
import time

from django.db import transaction
from django.db.models import Count, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.response import Response

from .base import BaseAPIView
from plane.ai.benchmarks import run_auto_benchmark
from plane.ai.endpoints import (
    INPUT_MODALITY_CHOICES,
    OUTPUT_MODALITY_CHOICES,
    resolve_model_endpoint,
)
from plane.ai.gateway import load_media_asset_bytes
from plane.ai.security import (
    ALLOWED_IMAGE_MIMES,
    mask_ai_proxy_url,
    sanitize_ai_payload,
    validate_ai_base_url,
    validate_ai_proxy_url,
    validate_api_secret,
    validate_default_headers,
    validate_endpoint_path,
    validate_tags,
)
from plane.license.api.permissions import InstanceSuperAdminPermission
from plane.license.models import (
    AI_BENCHMARK_MODES,
    AI_ENDPOINT_MODES,
    AI_PROVIDER_TYPES,
    AI_PROXY_MODE_CUSTOM,
    AI_PROXY_MODE_INHERIT,
    AI_PROXY_MODES,
    AIAPIKey,
    AIMediaAsset,
    AIModel,
    AIProvider,
    AIRequestLog,
)
from plane.settings.redis import redis_instance

MASKED_SECRET_PLACEHOLDER = "••••••••"
VALID_PROVIDER_TYPES = {choice[0] for choice in AI_PROVIDER_TYPES}
VALID_ENDPOINT_MODES = {choice[0] for choice in AI_ENDPOINT_MODES}
VALID_BENCHMARK_MODES = {choice[0] for choice in AI_BENCHMARK_MODES}
VALID_PROXY_MODES = {choice[0] for choice in AI_PROXY_MODES}


def _no_store(data, http_status=status.HTTP_200_OK) -> Response:
    response = Response(data, status=http_status)
    response["Cache-Control"] = "no-store"
    return response


def _parse_decimal(value, *, field_name: str, allow_none: bool = True, allow_negative: bool = False) -> Decimal | None:
    if value is None or value == "":
        return None if allow_none else Decimal("0")
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError(f"{field_name} must be a valid decimal number.")
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be finite.")
    if not allow_negative and dec < 0:
        raise ValueError(f"{field_name} must be non-negative.")
    return dec


def _parse_positive_int(value, *, field_name: str, max_value: int = 10_000_000_000) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field_name} must be an integer.")
    if parsed < 1 or parsed > max_value:
        raise ValueError(f"{field_name} must be between 1 and {max_value}.")
    return parsed


def _parse_expires_at(raw_value):
    if raw_value is None or raw_value == "":
        return None
    dt = parse_datetime(str(raw_value).strip())
    if dt is None:
        raise ValueError("expires_at must be a valid ISO-8601 datetime string.")
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_current_timezone())
    return dt


def _check_admin_action_rate_limit(user_id, action: str, limit: int = 15, window_seconds: int = 60) -> bool:
    try:
        ri = redis_instance()
        key = f"ai:admin:rl:{action}:{user_id}:{int(time.time() // window_seconds)}"
        count = ri.incr(key)
        if count == 1:
            ri.expire(key, window_seconds + 5)
        return int(count) <= limit
    except Exception:
        return True


def serialize_provider(provider: AIProvider) -> dict:
    return {
        "id": str(provider.id),
        "name": provider.name,
        "provider_type": provider.provider_type,
        "base_url": provider.base_url,
        "has_proxy": provider.has_proxy,
        "proxy_url_masked": provider.proxy_url_masked,
        "description": provider.description,
        "tags": list(provider.tags or []),
        "default_headers": dict(provider.default_headers or {}),
        "is_active": provider.is_active,
        "keys_count": getattr(provider, "keys_count", provider.api_keys.count()),
        "created_at": provider.created_at,
        "updated_at": provider.updated_at,
    }


def serialize_api_key(key: AIAPIKey) -> dict:
    return {
        "id": str(key.id),
        "provider_id": str(key.provider_id),
        "provider": {
            "id": str(key.provider_id),
            "name": key.provider.name,
            "provider_type": key.provider.provider_type,
            "base_url": key.provider.base_url,
            "has_proxy": key.provider.has_proxy,
            "proxy_url_masked": key.provider.proxy_url_masked,
        },
        "name": key.name,
        "description": key.description,
        "tags": list(key.tags or []),
        "has_secret": key.has_secret,
        "secret_hint": key.secret_hint or (MASKED_SECRET_PLACEHOLDER if key.has_secret else ""),
        "budget_limit_usd": str(key.budget_limit_usd) if key.budget_limit_usd is not None else None,
        "rate_limit_rpm": key.rate_limit_rpm,
        "daily_token_limit": key.daily_token_limit,
        "spent_usd": str(key.spent_usd),
        "total_requests": key.total_requests,
        "total_tokens": key.total_tokens,
        "last_used_at": key.last_used_at,
        "expires_at": key.expires_at,
        "lifetime_days": key.lifetime_days,
        "is_expired": key.is_expired,
        "is_budget_exceeded": key.is_budget_exceeded,
        "is_active": key.is_active,
        "models_count": getattr(key, "models_count", key.models.count()),
        "created_at": key.created_at,
        "updated_at": key.updated_at,
    }


def serialize_model(model: AIModel) -> dict:
    provider = model.api_key.provider
    try:
        resolved_url, resolved_path, operation = resolve_model_endpoint(
            provider_type=provider.provider_type,
            base_url=provider.base_url,
            output_modalities=list(model.output_modalities or ["Text"]),
            model_id=model.model_id,
            endpoint_mode=model.endpoint_mode,
            endpoint_path=model.endpoint_path,
        )
    except ValueError:
        resolved_url, resolved_path, operation = provider.base_url, model.endpoint_path, "chat"

    effective_proxy, effective_proxy_source = model.resolve_effective_proxy()
    effective_proxy_masked = mask_ai_proxy_url(effective_proxy) if effective_proxy else ""

    return {
        "id": str(model.id),
        "api_key_id": str(model.api_key_id),
        "api_key": {
            "id": str(model.api_key_id),
            "name": model.api_key.name,
            "secret_hint": model.api_key.secret_hint,
            "is_active": model.api_key.is_active,
            "is_expired": model.api_key.is_expired,
            "provider_id": str(provider.id),
            "provider_name": provider.name,
            "provider_type": provider.provider_type,
            "base_url": provider.base_url,
            "provider_has_proxy": provider.has_proxy,
            "provider_proxy_url_masked": provider.proxy_url_masked,
        },
        "name": model.name,
        "model_id": model.model_id,
        "input_modalities": list(model.input_modalities or []),
        "output_modalities": list(model.output_modalities or []),
        "endpoint_mode": model.endpoint_mode,
        "endpoint_path": model.endpoint_path,
        "resolved_endpoint": resolved_url,
        "resolved_path": resolved_path,
        "inferred_operation": operation,
        "proxy_mode": model.proxy_mode,
        "has_proxy": model.has_proxy,
        "proxy_url_masked": model.proxy_url_masked,
        "effective_proxy_source": effective_proxy_source,
        "effective_proxy_masked": effective_proxy_masked,
        "description": model.description,
        "tags": list(model.tags or []),
        "input_price_per_1m": str(model.input_price_per_1m) if model.input_price_per_1m is not None else None,
        "cached_input_price_per_1m": (
            str(model.cached_input_price_per_1m) if model.cached_input_price_per_1m is not None else None
        ),
        "output_price_per_1m": str(model.output_price_per_1m) if model.output_price_per_1m is not None else None,
        "image_price_usd": str(model.image_price_usd) if model.image_price_usd is not None else None,
        "benchmark_mode": model.benchmark_mode,
        "benchmarks": dict(model.benchmarks or {}),
        "last_benchmarked_at": model.last_benchmarked_at,
        "is_active": model.is_active,
        "is_default": model.is_default,
        "created_at": model.created_at,
        "updated_at": model.updated_at,
    }


def serialize_request_log(log: AIRequestLog, *, include_details: bool = False) -> dict:
    user_info = None
    if log.user_id and getattr(log, "user", None) is not None:
        user_info = {
            "id": str(log.user_id),
            "display_name": log.user.display_name,
            "email": log.user.email,
        }
    base = {
        "id": str(log.id),
        "provider_id": str(log.provider_id) if log.provider_id else None,
        "api_key_id": str(log.api_key_id) if log.api_key_id else None,
        "model_pk": str(log.model_id) if log.model_id else None,
        "provider_info": {
            "name": log.provider_name,
            "provider_type": log.provider_type,
            "base_url": log.provider_base_url,
            "proxy_source": log.proxy_source or "direct",
            "proxy_url_masked": log.proxy_url_masked or "",
            "api_key_name": log.api_key_name,
            "api_key_hint": log.api_key_hint,
        },
        "model_info": {
            "name": log.model_name,
            "model_id": log.model_id_snapshot,
            "input_modalities": list(log.input_modalities or []),
            "output_modalities": list(log.output_modalities or []),
        },
        "user": user_info,
        "caller": log.caller,
        "operation": log.operation,
        "status": log.status,
        "http_status": log.http_status,
        "error_message": log.error_message,
        "tokens": {
            "input": log.input_tokens,
            "cached": log.cached_tokens,
            "output": log.output_tokens,
            "total": log.total_tokens,
        },
        "cost": {
            "input_usd": str(log.input_cost_usd),
            "cached_usd": str(log.cached_cost_usd),
            "output_usd": str(log.output_cost_usd),
            "image_usd": str(log.image_cost_usd),
            "total_usd": str(log.total_cost_usd),
        },
        "latencies": {
            "prepare_ms": log.prepare_ms,
            "ttfb_ms": log.ttfb_ms,
            "provider_ms": log.provider_ms,
            "tool_execution_ms": log.tool_execution_ms,
            "postprocess_ms": log.postprocess_ms,
            "total_ms": log.total_ms,
            "breakdown": dict(log.latencies_breakdown or {}),
        },
        "input_images_count": len(log.input_images or []),
        "output_images_count": len(log.output_images or []),
        "tools_provided_count": len(log.tools_provided or []),
        "tool_calls_count": len(log.tool_calls or []),
        "created_at": log.created_at,
    }
    if include_details:
        base.update(
            {
                "request_info": {
                    "endpoint": log.request_endpoint,
                    "method": log.request_method,
                    "params": dict(log.request_params or {}),
                    "headers": dict(log.request_headers_sanitized or {}),
                },
                "prompt_messages": list(log.prompt_messages or []),
                "input_images": list(log.input_images or []),
                "tools_provided": list(log.tools_provided or []),
                "tool_calls": list(log.tool_calls or []),
                "output_text": log.output_text,
                "output_payload": dict(log.output_payload or {}),
                "output_images": list(log.output_images or []),
            }
        )
    return base


class AIOverviewEndpoint(BaseAPIView):
    """High-level overview and modality/provider metadata for God Mode AI section."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request):
        day_ago = timezone.now() - timedelta(hours=24)
        logs_24h = AIRequestLog.objects.filter(created_at__gte=day_ago)
        agg = logs_24h.aggregate(
            total_tokens=Sum("total_tokens"),
            cached_tokens=Sum("cached_tokens"),
            total_cost_usd=Sum("total_cost_usd"),
        )
        return _no_store(
            {
                "catalog": {
                    "provider_types": [{"value": k, "label": label} for k, label in AI_PROVIDER_TYPES],
                    "input_modalities": list(INPUT_MODALITY_CHOICES),
                    "output_modalities": list(OUTPUT_MODALITY_CHOICES),
                    "endpoint_modes": [{"value": k, "label": label} for k, label in AI_ENDPOINT_MODES],
                    "benchmark_modes": [{"value": k, "label": label} for k, label in AI_BENCHMARK_MODES],
                    "proxy_modes": [{"value": k, "label": label} for k, label in AI_PROXY_MODES],
                },
                "stats": {
                    "providers_total": AIProvider.objects.count(),
                    "providers_active": AIProvider.objects.filter(is_active=True).count(),
                    "keys_total": AIAPIKey.objects.count(),
                    "keys_active": AIAPIKey.objects.filter(is_active=True).count(),
                    "models_total": AIModel.objects.count(),
                    "models_active": AIModel.objects.filter(is_active=True).count(),
                    "requests_24h": logs_24h.count(),
                    "errors_24h": logs_24h.exclude(status="success").count(),
                    "tokens_24h": int(agg["total_tokens"] or 0),
                    "cached_tokens_24h": int(agg["cached_tokens"] or 0),
                    "cost_usd_24h": str(agg["total_cost_usd"] or Decimal("0")),
                },
            }
        )


class AIProvidersEndpoint(BaseAPIView):
    """CRUD for AIProvider entities."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        if pk:
            provider = get_object_or_404(AIProvider, pk=pk)
            return _no_store(serialize_provider(provider))
        providers = AIProvider.objects.annotate(keys_count=Count("api_keys")).order_by("-created_at")[:500]
        return _no_store([serialize_provider(p) for p in providers])

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        name = str(request.data.get("name") or "").strip()
        if not name or len(name) > 255:
            return _no_store({"error": "Provider name is required (1-255 chars)."}, status.HTTP_400_BAD_REQUEST)

        provider_type = str(request.data.get("provider_type") or "openai_compatible").strip()
        if provider_type not in VALID_PROVIDER_TYPES:
            return _no_store({"error": "Invalid provider_type."}, status.HTTP_400_BAD_REQUEST)

        raw_proxy = request.data.get("proxy_url")
        if raw_proxy is not None and not isinstance(raw_proxy, str):
            return _no_store({"error": "proxy_url must be a string."}, status.HTTP_400_BAD_REQUEST)
        clear_proxy = request.data.get("clear_proxy_url") is True

        try:
            has_raw_proxy = (
                not clear_proxy
                and isinstance(raw_proxy, str)
                and raw_proxy.strip()
                and raw_proxy != MASKED_SECRET_PLACEHOLDER
            )
            proxy_candidate = validate_ai_proxy_url(raw_proxy) if has_raw_proxy else ""
            base_url = validate_ai_base_url(
                str(request.data.get("base_url") or ""),
                resolve_dns=not bool(proxy_candidate),
            )
            tags = validate_tags(request.data.get("tags"))
            default_headers = validate_default_headers(request.data.get("default_headers"))
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        description = str(request.data.get("description") or "").strip()[:4000]
        is_active = bool(request.data.get("is_active", True))

        provider = AIProvider(
            name=name,
            provider_type=provider_type,
            base_url=base_url,
            description=description,
            tags=tags,
            default_headers=default_headers,
            is_active=is_active,
            created_by=request.user,
            updated_by=request.user,
        )
        if proxy_candidate:
            provider.set_proxy_url(proxy_candidate)
        provider.save()
        return _no_store(serialize_provider(provider), status.HTTP_201_CREATED)

    def patch(self, request, pk):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        provider = get_object_or_404(AIProvider, pk=pk)

        clear_proxy = request.data.get("clear_proxy_url") is True
        has_proxy_field = "proxy_url" in request.data
        raw_proxy = request.data.get("proxy_url") if has_proxy_field else None
        if raw_proxy is not None and not isinstance(raw_proxy, str):
            return _no_store({"error": "proxy_url must be a string."}, status.HTTP_400_BAD_REQUEST)

        proxy_candidate: str | None = None
        if clear_proxy:
            has_effective_proxy = False
        elif has_proxy_field and raw_proxy != MASKED_SECRET_PLACEHOLDER:
            if raw_proxy and raw_proxy.strip():
                try:
                    proxy_candidate = validate_ai_proxy_url(raw_proxy)
                except ValueError as exc:
                    return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
                has_effective_proxy = True
            else:
                proxy_candidate = ""
                has_effective_proxy = False
        else:
            has_effective_proxy = provider.has_proxy

        if "name" in request.data:
            name = str(request.data.get("name") or "").strip()
            if not name or len(name) > 255:
                return _no_store({"error": "Provider name must be 1-255 chars."}, status.HTTP_400_BAD_REQUEST)
            provider.name = name
        if "provider_type" in request.data:
            provider_type = str(request.data.get("provider_type") or "").strip()
            if provider_type not in VALID_PROVIDER_TYPES:
                return _no_store({"error": "Invalid provider_type."}, status.HTTP_400_BAD_REQUEST)
            provider.provider_type = provider_type
        if "base_url" in request.data:
            try:
                provider.base_url = validate_ai_base_url(
                    str(request.data.get("base_url") or ""),
                    resolve_dns=not has_effective_proxy,
                )
            except ValueError as exc:
                return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
        if clear_proxy:
            provider.proxy_url_encrypted = ""
        elif proxy_candidate is not None:
            provider.set_proxy_url(proxy_candidate)
        if "description" in request.data:
            provider.description = str(request.data.get("description") or "").strip()[:4000]
        if "tags" in request.data:
            try:
                provider.tags = validate_tags(request.data.get("tags"))
            except ValueError as exc:
                return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
        if "default_headers" in request.data:
            try:
                provider.default_headers = validate_default_headers(request.data.get("default_headers"))
            except ValueError as exc:
                return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
        if "is_active" in request.data:
            if not isinstance(request.data["is_active"], bool):
                return _no_store({"error": "is_active must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            provider.is_active = request.data["is_active"]

        provider.updated_by = request.user
        provider.save()
        return _no_store(serialize_provider(provider))

    def delete(self, request, pk):
        provider = get_object_or_404(AIProvider, pk=pk)
        provider.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AIAPIKeysEndpoint(BaseAPIView):
    """CRUD for encrypted AIAPIKey entities referencing an AIProvider."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        qs = AIAPIKey.objects.select_related("provider").annotate(models_count=Count("models"))
        if pk:
            key = get_object_or_404(qs, pk=pk)
            return _no_store(serialize_api_key(key))
        provider_id = request.query_params.get("provider_id")
        if provider_id:
            qs = qs.filter(provider_id=provider_id)
        return _no_store([serialize_api_key(k) for k in qs.order_by("-created_at")[:500]])

    def post(self, request):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        provider_id = request.data.get("provider_id")
        if not provider_id:
            return _no_store({"error": "provider_id is required."}, status.HTTP_400_BAD_REQUEST)
        provider = get_object_or_404(AIProvider, pk=provider_id)

        name = str(request.data.get("name") or "").strip()
        if not name or len(name) > 255:
            return _no_store({"error": "API key name is required (1-255 chars)."}, status.HTTP_400_BAD_REQUEST)

        raw_secret = request.data.get("api_secret")
        if raw_secret is not None and not isinstance(raw_secret, str):
            return _no_store({"error": "api_secret must be a string."}, status.HTTP_400_BAD_REQUEST)

        try:
            validated_secret = (
                validate_api_secret(raw_secret)
                if raw_secret and raw_secret != MASKED_SECRET_PLACEHOLDER
                else ""
            )
            tags = validate_tags(request.data.get("tags"))
            budget_limit_usd = _parse_decimal(request.data.get("budget_limit_usd"), field_name="budget_limit_usd")
            rate_limit_rpm = _parse_positive_int(request.data.get("rate_limit_rpm"), field_name="rate_limit_rpm", max_value=100_000)
            daily_token_limit = _parse_positive_int(request.data.get("daily_token_limit"), field_name="daily_token_limit")
            lifetime_days = _parse_positive_int(request.data.get("lifetime_days"), field_name="lifetime_days", max_value=3650)
            expires_at = _parse_expires_at(request.data.get("expires_at"))
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        if expires_at is None and lifetime_days:
            expires_at = timezone.now() + timedelta(days=lifetime_days)

        key = AIAPIKey(
            provider=provider,
            name=name,
            description=str(request.data.get("description") or "").strip()[:4000],
            tags=tags,
            budget_limit_usd=budget_limit_usd,
            rate_limit_rpm=rate_limit_rpm,
            daily_token_limit=daily_token_limit,
            lifetime_days=lifetime_days,
            expires_at=expires_at,
            is_active=bool(request.data.get("is_active", True)),
            created_by=request.user,
            updated_by=request.user,
        )
        if validated_secret:
            key.set_api_secret(validated_secret)
        key.save()
        return _no_store(serialize_api_key(key), status.HTTP_201_CREATED)

    def patch(self, request, pk):
        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        key = get_object_or_404(AIAPIKey.objects.select_related("provider"), pk=pk)
        update_fields: list[str] = []

        if "provider_id" in request.data and request.data["provider_id"]:
            key.provider = get_object_or_404(AIProvider, pk=request.data["provider_id"])
            update_fields.append("provider")
        if "name" in request.data:
            name = str(request.data.get("name") or "").strip()
            if not name or len(name) > 255:
                return _no_store({"error": "API key name must be 1-255 chars."}, status.HTTP_400_BAD_REQUEST)
            key.name = name
            update_fields.append("name")
        if "description" in request.data:
            key.description = str(request.data.get("description") or "").strip()[:4000]
            update_fields.append("description")
        if "tags" in request.data:
            try:
                key.tags = validate_tags(request.data.get("tags"))
            except ValueError as exc:
                return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
            update_fields.append("tags")
        if "api_secret" in request.data:
            raw_secret = request.data.get("api_secret")
            if raw_secret is not None and not isinstance(raw_secret, str):
                return _no_store({"error": "api_secret must be a string."}, status.HTTP_400_BAD_REQUEST)
            if raw_secret != MASKED_SECRET_PLACEHOLDER:
                try:
                    key.set_api_secret(raw_secret or "")
                except ValueError as exc:
                    return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)
                update_fields.extend(["api_secret_encrypted", "secret_hint"])

        try:
            if "budget_limit_usd" in request.data:
                key.budget_limit_usd = _parse_decimal(request.data.get("budget_limit_usd"), field_name="budget_limit_usd")
                update_fields.append("budget_limit_usd")
            if "rate_limit_rpm" in request.data:
                key.rate_limit_rpm = _parse_positive_int(request.data.get("rate_limit_rpm"), field_name="rate_limit_rpm", max_value=100_000)
                update_fields.append("rate_limit_rpm")
            if "daily_token_limit" in request.data:
                key.daily_token_limit = _parse_positive_int(request.data.get("daily_token_limit"), field_name="daily_token_limit")
                update_fields.append("daily_token_limit")
            if "lifetime_days" in request.data:
                key.lifetime_days = _parse_positive_int(request.data.get("lifetime_days"), field_name="lifetime_days", max_value=3650)
                update_fields.append("lifetime_days")
                if "expires_at" not in request.data:
                    key.expires_at = timezone.now() + timedelta(days=key.lifetime_days) if key.lifetime_days else None
                    update_fields.append("expires_at")
            if "expires_at" in request.data:
                key.expires_at = _parse_expires_at(request.data.get("expires_at"))
                update_fields.append("expires_at")
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        if "is_active" in request.data:
            if not isinstance(request.data["is_active"], bool):
                return _no_store({"error": "is_active must be a boolean."}, status.HTTP_400_BAD_REQUEST)
            key.is_active = request.data["is_active"]
            update_fields.append("is_active")

        # Never clobber concurrent spent_usd/total_requests/total_tokens/last_used_at updates!
        if request.data.get("reset_usage") is True:
            key.spent_usd = Decimal("0")
            key.total_requests = 0
            key.total_tokens = 0
            update_fields.extend(["spent_usd", "total_requests", "total_tokens"])

        key.updated_by = request.user
        update_fields.extend(["updated_by", "updated_at"])
        key.save(update_fields=list(dict.fromkeys(update_fields)))
        key.refresh_from_db()
        return _no_store(serialize_api_key(key))

    def delete(self, request, pk):
        key = get_object_or_404(AIAPIKey, pk=pk)
        key.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AIModelsEndpoint(BaseAPIView):
    """CRUD for AIModel entities referencing an AIAPIKey."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        qs = AIModel.objects.select_related("api_key", "api_key__provider")
        if pk:
            model = get_object_or_404(qs, pk=pk)
            return _no_store(serialize_model(model))
        api_key_id = request.query_params.get("api_key_id")
        provider_id = request.query_params.get("provider_id")
        if api_key_id:
            qs = qs.filter(api_key_id=api_key_id)
        if provider_id:
            qs = qs.filter(api_key__provider_id=provider_id)
        return _no_store([serialize_model(m) for m in qs.order_by("-is_default", "-created_at")[:500]])

    def _validate_benchmarks(self, raw) -> dict:
        if raw is None or raw == "":
            return {}
        if not isinstance(raw, dict):
            raise ValueError("benchmarks must be a JSON object.")
        cleaned = sanitize_ai_payload(raw)
        if not isinstance(cleaned, dict):
            raise ValueError("benchmarks must be a JSON object.")
        return cleaned

    def post(self, request):
        from plane.ai.endpoints import normalize_input_modalities, normalize_output_modalities

        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)
        api_key_id = request.data.get("api_key_id")
        if not api_key_id:
            return _no_store({"error": "api_key_id is required."}, status.HTTP_400_BAD_REQUEST)
        api_key = get_object_or_404(AIAPIKey.objects.select_related("provider"), pk=api_key_id)

        name = str(request.data.get("name") or "").strip()
        model_id = str(request.data.get("model_id") or "").strip()
        if not name or len(name) > 255:
            return _no_store({"error": "Model name is required (1-255 chars)."}, status.HTTP_400_BAD_REQUEST)
        if not model_id or len(model_id) > 255:
            return _no_store({"error": "model_id is required (1-255 chars)."}, status.HTTP_400_BAD_REQUEST)

        endpoint_mode = str(request.data.get("endpoint_mode") or "auto").strip()
        if endpoint_mode not in VALID_ENDPOINT_MODES:
            return _no_store({"error": "endpoint_mode must be 'auto' or 'manual'."}, status.HTTP_400_BAD_REQUEST)

        benchmark_mode = str(request.data.get("benchmark_mode") or "manual").strip()
        if benchmark_mode not in VALID_BENCHMARK_MODES:
            return _no_store({"error": "benchmark_mode must be 'auto' or 'manual'."}, status.HTTP_400_BAD_REQUEST)

        proxy_mode = str(request.data.get("proxy_mode") or AI_PROXY_MODE_INHERIT).strip()
        if proxy_mode not in VALID_PROXY_MODES:
            return _no_store(
                {"error": "proxy_mode must be 'inherit', 'direct', or 'custom'."},
                status.HTTP_400_BAD_REQUEST,
            )

        raw_proxy = request.data.get("proxy_url")
        if raw_proxy is not None and not isinstance(raw_proxy, str):
            return _no_store({"error": "proxy_url must be a string."}, status.HTTP_400_BAD_REQUEST)
        clear_proxy = request.data.get("clear_proxy_url") is True

        try:
            input_modalities = normalize_input_modalities(request.data.get("input_modalities"))
            output_modalities = normalize_output_modalities(request.data.get("output_modalities"))
            endpoint_path = (
                validate_endpoint_path(str(request.data.get("endpoint_path") or ""))
                if endpoint_mode == "manual"
                else ""
            )
            if endpoint_mode == "manual" and not endpoint_path:
                raise ValueError("endpoint_path is required when endpoint_mode is 'manual'.")
            has_raw_proxy = (
                not clear_proxy
                and isinstance(raw_proxy, str)
                and raw_proxy.strip()
                and raw_proxy != MASKED_SECRET_PLACEHOLDER
            )
            proxy_candidate = validate_ai_proxy_url(raw_proxy) if has_raw_proxy else ""
            if proxy_mode == AI_PROXY_MODE_CUSTOM and not proxy_candidate:
                raise ValueError("proxy_url is required when proxy_mode is 'custom'.")
            tags = validate_tags(request.data.get("tags"))
            benchmarks = self._validate_benchmarks(request.data.get("benchmarks"))
            input_price = _parse_decimal(request.data.get("input_price_per_1m"), field_name="input_price_per_1m")
            cached_price = _parse_decimal(
                request.data.get("cached_input_price_per_1m"), field_name="cached_input_price_per_1m"
            )
            output_price = _parse_decimal(request.data.get("output_price_per_1m"), field_name="output_price_per_1m")
            image_price = _parse_decimal(request.data.get("image_price_usd"), field_name="image_price_usd")
        except ValueError as exc:
            return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

        is_default = bool(request.data.get("is_default", False))
        with transaction.atomic():
            if is_default:
                AIModel.objects.filter(is_default=True).update(is_default=False)
            model = AIModel(
                api_key=api_key,
                name=name,
                model_id=model_id,
                input_modalities=input_modalities,
                output_modalities=output_modalities,
                endpoint_mode=endpoint_mode,
                endpoint_path=endpoint_path,
                proxy_mode=proxy_mode,
                description=str(request.data.get("description") or "").strip()[:4000],
                tags=tags,
                input_price_per_1m=input_price,
                cached_input_price_per_1m=cached_price,
                output_price_per_1m=output_price,
                image_price_usd=image_price,
                benchmark_mode=benchmark_mode,
                benchmarks=benchmarks,
                is_active=bool(request.data.get("is_active", True)),
                is_default=is_default,
                created_by=request.user,
                updated_by=request.user,
            )
            if proxy_mode == AI_PROXY_MODE_CUSTOM and proxy_candidate:
                model.set_proxy_url(proxy_candidate)
            model.save()
        return _no_store(serialize_model(model), status.HTTP_201_CREATED)

    def patch(self, request, pk):
        from plane.ai.endpoints import normalize_input_modalities, normalize_output_modalities

        if not isinstance(request.data, dict):
            return _no_store({"error": "JSON object expected."}, status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            model = get_object_or_404(AIModel.objects.select_for_update().select_related("api_key", "api_key__provider"), pk=pk)
            update_fields: list[str] = []

            if "api_key_id" in request.data and request.data["api_key_id"]:
                model.api_key = get_object_or_404(AIAPIKey.objects.select_related("provider"), pk=request.data["api_key_id"])
                update_fields.append("api_key")
            if "name" in request.data:
                name = str(request.data.get("name") or "").strip()
                if not name or len(name) > 255:
                    return _no_store({"error": "Model name must be 1-255 chars."}, status.HTTP_400_BAD_REQUEST)
                model.name = name
                update_fields.append("name")
            if "model_id" in request.data:
                model_id = str(request.data.get("model_id") or "").strip()
                if not model_id or len(model_id) > 255:
                    return _no_store({"error": "model_id must be 1-255 chars."}, status.HTTP_400_BAD_REQUEST)
                model.model_id = model_id
                update_fields.append("model_id")

            try:
                if "input_modalities" in request.data:
                    model.input_modalities = normalize_input_modalities(request.data.get("input_modalities"))
                    update_fields.append("input_modalities")
                if "output_modalities" in request.data:
                    model.output_modalities = normalize_output_modalities(request.data.get("output_modalities"))
                    update_fields.append("output_modalities")
                if "endpoint_mode" in request.data:
                    mode = str(request.data.get("endpoint_mode") or "").strip()
                    if mode not in VALID_ENDPOINT_MODES:
                        raise ValueError("endpoint_mode must be 'auto' or 'manual'.")
                    model.endpoint_mode = mode
                    update_fields.append("endpoint_mode")
                if "endpoint_path" in request.data:
                    model.endpoint_path = validate_endpoint_path(str(request.data.get("endpoint_path") or ""))
                    update_fields.append("endpoint_path")
                if model.endpoint_mode == "manual" and not model.endpoint_path:
                    raise ValueError("endpoint_path is required when endpoint_mode is 'manual'.")
                if model.endpoint_mode == "auto" and model.endpoint_path:
                    model.endpoint_path = ""
                    update_fields.append("endpoint_path")
                explicit_proxy_mode = "proxy_mode" in request.data
                if explicit_proxy_mode:
                    pmode = str(request.data.get("proxy_mode") or "").strip()
                    if pmode not in VALID_PROXY_MODES:
                        raise ValueError("proxy_mode must be 'inherit', 'direct', or 'custom'.")
                    model.proxy_mode = pmode
                    update_fields.append("proxy_mode")
                clear_proxy = request.data.get("clear_proxy_url") is True
                if clear_proxy:
                    model.proxy_url_encrypted = ""
                    update_fields.append("proxy_url_encrypted")
                    if model.proxy_mode == AI_PROXY_MODE_CUSTOM and not explicit_proxy_mode:
                        model.proxy_mode = AI_PROXY_MODE_INHERIT
                        update_fields.append("proxy_mode")
                elif "proxy_url" in request.data:
                    raw_proxy = request.data.get("proxy_url")
                    if raw_proxy is not None and not isinstance(raw_proxy, str):
                        raise ValueError("proxy_url must be a string.")
                    if raw_proxy != MASKED_SECRET_PLACEHOLDER:
                        model.set_proxy_url(raw_proxy or "")
                        update_fields.append("proxy_url_encrypted")
                if model.proxy_mode == AI_PROXY_MODE_CUSTOM and not model.proxy_url_encrypted:
                    raise ValueError("proxy_url is required when proxy_mode is 'custom'.")
                if model.proxy_mode != AI_PROXY_MODE_CUSTOM and model.proxy_url_encrypted:
                    model.proxy_url_encrypted = ""
                    update_fields.append("proxy_url_encrypted")
                if "description" in request.data:
                    model.description = str(request.data.get("description") or "").strip()[:4000]
                    update_fields.append("description")
                if "tags" in request.data:
                    model.tags = validate_tags(request.data.get("tags"))
                    update_fields.append("tags")
                if "input_price_per_1m" in request.data:
                    model.input_price_per_1m = _parse_decimal(request.data.get("input_price_per_1m"), field_name="input_price_per_1m")
                    update_fields.append("input_price_per_1m")
                if "cached_input_price_per_1m" in request.data:
                    model.cached_input_price_per_1m = _parse_decimal(
                        request.data.get("cached_input_price_per_1m"), field_name="cached_input_price_per_1m"
                    )
                    update_fields.append("cached_input_price_per_1m")
                if "output_price_per_1m" in request.data:
                    model.output_price_per_1m = _parse_decimal(request.data.get("output_price_per_1m"), field_name="output_price_per_1m")
                    update_fields.append("output_price_per_1m")
                if "image_price_usd" in request.data:
                    model.image_price_usd = _parse_decimal(request.data.get("image_price_usd"), field_name="image_price_usd")
                    update_fields.append("image_price_usd")
                if "benchmark_mode" in request.data:
                    bmode = str(request.data.get("benchmark_mode") or "").strip()
                    if bmode not in VALID_BENCHMARK_MODES:
                        raise ValueError("benchmark_mode must be 'auto' or 'manual'.")
                    model.benchmark_mode = bmode
                    update_fields.append("benchmark_mode")
                if "benchmarks" in request.data:
                    model.benchmarks = self._validate_benchmarks(request.data.get("benchmarks"))
                    update_fields.append("benchmarks")
            except ValueError as exc:
                return _no_store({"error": str(exc)}, status.HTTP_400_BAD_REQUEST)

            if "is_active" in request.data:
                if not isinstance(request.data["is_active"], bool):
                    return _no_store({"error": "is_active must be a boolean."}, status.HTTP_400_BAD_REQUEST)
                model.is_active = request.data["is_active"]
                update_fields.append("is_active")

            if "is_default" in request.data:
                if not isinstance(request.data["is_default"], bool):
                    return _no_store({"error": "is_default must be a boolean."}, status.HTTP_400_BAD_REQUEST)
                if request.data["is_default"] is True:
                    AIModel.objects.select_for_update().filter(is_default=True).exclude(pk=model.pk).update(is_default=False)
                model.is_default = request.data["is_default"]
                update_fields.append("is_default")

            model.updated_by = request.user
            update_fields.extend(["updated_by", "updated_at"])
            model.save(update_fields=list(dict.fromkeys(update_fields)))
        return _no_store(serialize_model(model))

    def delete(self, request, pk):
        model = get_object_or_404(AIModel, pk=pk)
        model.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AIModelBenchmarkEndpoint(BaseAPIView):
    """Run an automated benchmark probe against a configured AIModel."""

    permission_classes = [InstanceSuperAdminPermission]

    def post(self, request, pk):
        if not _check_admin_action_rate_limit(request.user.id, "benchmark", limit=10, window_seconds=60):
            return _no_store(
                {"error": "Too many benchmark runs. Please wait a minute."},
                status.HTTP_429_TOO_MANY_REQUESTS,
            )
        model = get_object_or_404(AIModel.objects.select_related("api_key", "api_key__provider"), pk=pk)
        result = run_auto_benchmark(model, user=request.user)
        model.refresh_from_db()
        return _no_store({"benchmark": result, "model": serialize_model(model)})


class AIRequestLogsEndpoint(BaseAPIView):
    """List and inspect full AI request logs (prompts, images, tools, provider, tokens, costs, latencies)."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, pk=None):
        if pk:
            log = get_object_or_404(AIRequestLog.objects.select_related("user"), pk=pk)
            return _no_store(serialize_request_log(log, include_details=True))

        qs = AIRequestLog.objects.select_related("user").order_by("-created_at")

        try:
            limit = max(1, min(int(request.query_params.get("limit", 50)), 200))
        except (TypeError, ValueError):
            limit = 50
        try:
            offset = max(0, min(int(request.query_params.get("offset", 0)), 10000))
        except (TypeError, ValueError):
            offset = 0
        try:
            days = max(1, min(int(request.query_params.get("days", 30)), 365))
        except (TypeError, ValueError):
            days = 30

        qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=days))

        status_filter = (request.query_params.get("status") or "").strip().lower()
        if status_filter:
            qs = qs.filter(status=status_filter)
        caller_filter = (request.query_params.get("caller") or "").strip()
        if caller_filter:
            qs = qs.filter(caller=caller_filter)
        provider_id = (request.query_params.get("provider_id") or "").strip()
        if provider_id:
            qs = qs.filter(provider_id=provider_id)
        model_pk = (request.query_params.get("model_pk") or "").strip()
        if model_pk:
            qs = qs.filter(model_id=model_pk)
        search = (request.query_params.get("q") or "").strip()[:128]
        if search:
            qs = qs.filter(model_id_snapshot__istartswith=search)

        total = qs.count()
        rows = [serialize_request_log(row, include_details=False) for row in qs[offset : offset + limit]]
        return _no_store({"total": total, "limit": limit, "offset": offset, "results": rows})


class AIMediaAssetEndpoint(BaseAPIView):
    """Serve persisted AI input/output image assets strictly to Super Admins with safe headers."""

    permission_classes = [InstanceSuperAdminPermission]

    def get(self, request, log_id, media_id):
        asset = get_object_or_404(AIMediaAsset, pk=media_id, log_id=log_id)
        if asset.mime_type not in ALLOWED_IMAGE_MIMES:
            return _no_store({"error": "Unsupported media type."}, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)
        data = load_media_asset_bytes(asset)
        if data is None:
            return _no_store({"error": "Media asset binary not found."}, status.HTTP_404_NOT_FOUND)
        response = HttpResponse(data, content_type=asset.mime_type)
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response["Cross-Origin-Resource-Policy"] = "same-origin"
        response["Cache-Control"] = "private, no-store"
        response["Content-Length"] = str(len(data))
        return response
