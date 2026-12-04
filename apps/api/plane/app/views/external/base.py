# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python import
import html
import os
from typing import List, Dict, Tuple

# Third party import
from openai import OpenAI
import requests

from rest_framework import status
from rest_framework.response import Response

# Module import
from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectLiteSerializer, WorkspaceLiteSerializer
from plane.db.models import Project, Workspace
from plane.license.utils.instance_value import get_configuration_value
from plane.utils.exception_logger import log_exception

from ..base import BaseAPIView


class LLMProvider:
    """Base class for LLM provider configurations"""

    name: str = ""
    models: List[str] = []
    default_model: str = ""

    @classmethod
    def get_config(cls) -> Dict[str, str | List[str]]:
        return {
            "name": cls.name,
            "models": cls.models,
            "default_model": cls.default_model,
        }


class OpenAIProvider(LLMProvider):
    name = "OpenAI"
    models = ["gpt-3.5-turbo", "gpt-4o-mini", "gpt-4o", "o1-mini", "o1-preview"]
    default_model = "gpt-4o-mini"


class AnthropicProvider(LLMProvider):
    name = "Anthropic"
    models = [
        "claude-3-5-sonnet-20240620",
        "claude-3-haiku-20240307",
        "claude-3-opus-20240229",
        "claude-3-sonnet-20240229",
        "claude-2.1",
        "claude-2",
        "claude-instant-1.2",
        "claude-instant-1",
    ]
    default_model = "claude-3-sonnet-20240229"


class GeminiProvider(LLMProvider):
    name = "Gemini"
    models = ["gemini-pro", "gemini-1.5-pro-latest", "gemini-pro-vision"]
    default_model = "gemini-pro"


SUPPORTED_PROVIDERS = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
}


def get_llm_config() -> Tuple[str | None, str | None, str | None]:
    """
    Helper to get LLM configuration values, returns:
        - api_key, model, provider
    """
    api_key, provider_key, model = get_configuration_value(
        [
            {
                "key": "LLM_API_KEY",
                "default": os.environ.get("LLM_API_KEY", None),
            },
            {
                "key": "LLM_PROVIDER",
                "default": os.environ.get("LLM_PROVIDER", "openai"),
            },
            {
                "key": "LLM_MODEL",
                "default": os.environ.get("LLM_MODEL", None),
            },
        ]
    )

    provider = SUPPORTED_PROVIDERS.get(provider_key.lower())
    if not provider:
        log_exception(ValueError(f"Unsupported provider: {provider_key}"))
        return None, None, None

    if not api_key:
        log_exception(ValueError(f"Missing API key for provider: {provider.name}"))
        return None, None, None

    # If no model specified, use provider's default
    if not model:
        model = provider.default_model

    # Validate model is supported by provider
    if model not in provider.models:
        log_exception(
            ValueError(
                f"Model {model} not supported by {provider.name}. Supported models: {', '.join(provider.models)}"
            )
        )
        return None, None, None

    return api_key, model, provider_key


def get_llm_response(task, prompt, api_key: str, model: str, provider: str) -> Tuple[str | None, str | None]:
    """Helper to get LLM completion response"""
    final_text = task + "\n" + prompt
    try:
        # For Gemini, prepend provider name to model
        if provider.lower() == "gemini":
            model = f"gemini/{model}"

        client = OpenAI(api_key=api_key)
        chat_completion = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": final_text}]
        )
        text = chat_completion.choices[0].message.content
        return text, None
    except Exception as e:
        log_exception(e)
        error_type = e.__class__.__name__
        if error_type == "AuthenticationError":
            return None, f"Invalid API key for {provider}"
        elif error_type == "RateLimitError":
            return None, f"Rate limit exceeded for {provider}"
        else:
            return None, f"Error occurred while generating response from {provider}"


MAX_GPT_PROMPT_CHARS = 16000


def _check_gpt_rate_limit(user_id, workspace_id) -> bool:
    """Enforce per-user (10/min) and per-workspace (60/min) quotas to prevent cross-tenant AI budget exhaustion."""
    try:
        import time as _time
        from plane.settings.redis import redis_instance

        ri = redis_instance()
        minute = int(_time.time() // 60)
        user_key = f"ai:gpt:rl:u:{user_id}:{minute}"
        u_count = ri.incr(user_key)
        if u_count == 1:
            ri.expire(user_key, 65)
        if int(u_count) > 10:
            return False
        if workspace_id:
            ws_key = f"ai:gpt:rl:w:{workspace_id}:{minute}"
            w_count = ri.incr(ws_key)
            if w_count == 1:
                ri.expire(ws_key, 65)
            if int(w_count) > 60:
                return False
        return True
    except Exception:
        return True


def _try_managed_ai_response(task: str, prompt: str, *, user=None, workspace_id=None, caller: str = "gpt_endpoint"):
    """
    Prefer an active, non-expired, within-budget managed AIModel from God Mode (default text model first)
    so every AI request is logged in AIRequestLog with full token/cost/latency metrics.
    Returns (handled, text, error).
    """
    try:
        from django.db.models import F, Q
        from django.utils import timezone
        from plane.ai.gateway import execute_ai_request
        from plane.license.models import AI_LOG_STATUS_SUCCESS, AIModel

        now = timezone.now()
        candidates = (
            AIModel.objects.select_related("api_key", "api_key__provider")
            .filter(is_active=True, api_key__is_active=True, api_key__provider__is_active=True)
            .filter(Q(api_key__expires_at__isnull=True) | Q(api_key__expires_at__gt=now))
            .filter(Q(api_key__budget_limit_usd__isnull=True) | Q(api_key__spent_usd__lt=F("api_key__budget_limit_usd")))
            .order_by("-is_default", "-updated_at")
        )
        chosen = None
        for item in candidates[:25]:
            if "Text" in (item.output_modalities or []):
                chosen = item
                break
        if chosen is None:
            return False, None, None

        combined = f"{task}\n{prompt}" if prompt else str(task)
        log = execute_ai_request(
            chosen,
            prompt=combined[:MAX_GPT_PROMPT_CHARS],
            params={"max_tokens": 2048},
            caller=caller,
            user=user,
            workspace_id=workspace_id,
        )
        if log.status == AI_LOG_STATUS_SUCCESS and log.output_text:
            return True, log.output_text, None
        return True, None, log.error_message or "AI model returned an empty response."
    except Exception as exc:
        log_exception(exc)
        return False, None, None


class GPTIntegrationEndpoint(BaseAPIView):
    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        task = request.data.get("task", False)
        if not task:
            return Response({"error": "Task is required"}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.get(slug=slug)
        project = Project.objects.get(pk=project_id, workspace=workspace)
        prompt_text = request.data.get("prompt", "") or ""
        if len(str(task)) + len(str(prompt_text)) > MAX_GPT_PROMPT_CHARS:
            return Response(
                {"error": f"Combined task and prompt must be {MAX_GPT_PROMPT_CHARS} characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _check_gpt_rate_limit(request.user.id, workspace.id):
            return Response(
                {"error": "Too many AI requests. Please wait a minute."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        handled, text, error = _try_managed_ai_response(
            str(task),
            str(prompt_text),
            user=request.user,
            workspace_id=workspace.id,
            caller="gpt_endpoint",
        )
        if not handled:
            api_key, model, provider = get_llm_config()
            if not api_key or not model or not provider:
                return Response(
                    {"error": "LLM provider API key and model are required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            text, error = get_llm_response(str(task), str(prompt_text), api_key, model, provider)

        if not text and error:
            return Response(
                {"error": "An internal error has occurred."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        safe_text = text or ""
        return Response(
            {
                "response": safe_text,
                "response_html": html.escape(safe_text).replace("\n", "<br/>"),
                "project_detail": ProjectLiteSerializer(project).data,
                "workspace_detail": WorkspaceLiteSerializer(workspace).data,
            },
            status=status.HTTP_200_OK,
        )


class WorkspaceGPTIntegrationEndpoint(BaseAPIView):
    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        task = request.data.get("task", False)
        if not task:
            return Response({"error": "Task is required"}, status=status.HTTP_400_BAD_REQUEST)

        workspace = Workspace.objects.filter(slug=slug).first()
        prompt_text = request.data.get("prompt", "") or ""
        if len(str(task)) + len(str(prompt_text)) > MAX_GPT_PROMPT_CHARS:
            return Response(
                {"error": f"Combined task and prompt must be {MAX_GPT_PROMPT_CHARS} characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _check_gpt_rate_limit(request.user.id, workspace.id if workspace else None):
            return Response(
                {"error": "Too many AI requests. Please wait a minute."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        handled, text, error = _try_managed_ai_response(
            str(task),
            str(prompt_text),
            user=request.user,
            workspace_id=workspace.id if workspace else None,
            caller="workspace_gpt",
        )
        if not handled:
            api_key, model, provider = get_llm_config()
            if not api_key or not model or not provider:
                return Response(
                    {"error": "LLM provider API key and model are required"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            text, error = get_llm_response(str(task), str(prompt_text), api_key, model, provider)

        if not text and error:
            return Response(
                {"error": "An internal error has occurred."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        safe_text = text or ""
        return Response(
            {
                "response": safe_text,
                "response_html": html.escape(safe_text).replace("\n", "<br/>"),
            },
            status=status.HTTP_200_OK,
        )


class UnsplashEndpoint(BaseAPIView):
    def get(self, request):
        (UNSPLASH_ACCESS_KEY,) = get_configuration_value(
            [
                {
                    "key": "UNSPLASH_ACCESS_KEY",
                    "default": os.environ.get("UNSPLASH_ACCESS_KEY"),
                }
            ]
        )
        # Check unsplash access key
        if not UNSPLASH_ACCESS_KEY:
            return Response([], status=status.HTTP_200_OK)

        # Query parameters
        query = request.GET.get("query", False)
        page = request.GET.get("page", 1)
        per_page = request.GET.get("per_page", 20)

        url = (
            f"https://api.unsplash.com/search/photos/?client_id={UNSPLASH_ACCESS_KEY}&query={query}&page=${page}&per_page={per_page}"
            if query
            else f"https://api.unsplash.com/photos/?client_id={UNSPLASH_ACCESS_KEY}&page={page}&per_page={per_page}"
        )

        headers = {"Content-Type": "application/json"}

        resp = requests.get(url=url, headers=headers)
        return Response(resp.json(), status=resp.status_code)
