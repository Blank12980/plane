# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from decimal import Decimal
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from plane.license.utils.encryption import decrypt_data, encrypt_data

AI_PROVIDER_TYPE_OPENAI_COMPATIBLE = "openai_compatible"
AI_PROVIDER_TYPE_OPENAI = "openai"
AI_PROVIDER_TYPE_ANTHROPIC = "anthropic"
AI_PROVIDER_TYPE_GOOGLE_GEMINI = "google_gemini"
AI_PROVIDER_TYPE_OPENROUTER = "openrouter"
AI_PROVIDER_TYPE_OLLAMA = "ollama"
AI_PROVIDER_TYPE_CUSTOM = "custom"

AI_PROVIDER_TYPES = (
    (AI_PROVIDER_TYPE_OPENAI_COMPATIBLE, "OpenAI-compatible"),
    (AI_PROVIDER_TYPE_OPENAI, "OpenAI"),
    (AI_PROVIDER_TYPE_ANTHROPIC, "Anthropic"),
    (AI_PROVIDER_TYPE_GOOGLE_GEMINI, "Google Gemini"),
    (AI_PROVIDER_TYPE_OPENROUTER, "OpenRouter"),
    (AI_PROVIDER_TYPE_OLLAMA, "Ollama / Local"),
    (AI_PROVIDER_TYPE_CUSTOM, "Custom"),
)

AI_INPUT_MODALITIES = (
    "Text",
    "Image",
    "Audio",
    "Video",
)

AI_OUTPUT_MODALITIES = (
    "Text",
    "Image",
    "Video",
    "Speech",
    "Decisions",
    "Embeddings",
    "Rerank",
    "Transcription",
    "Audio",
)

AI_ENDPOINT_MODE_AUTO = "auto"
AI_ENDPOINT_MODE_MANUAL = "manual"
AI_ENDPOINT_MODES = (
    (AI_ENDPOINT_MODE_AUTO, "Auto"),
    (AI_ENDPOINT_MODE_MANUAL, "Manual"),
)

AI_BENCHMARK_MODE_AUTO = "auto"
AI_BENCHMARK_MODE_MANUAL = "manual"
AI_BENCHMARK_MODES = (
    (AI_BENCHMARK_MODE_AUTO, "Auto"),
    (AI_BENCHMARK_MODE_MANUAL, "Manual"),
)

AI_PROXY_MODE_INHERIT = "inherit"
AI_PROXY_MODE_DIRECT = "direct"
AI_PROXY_MODE_CUSTOM = "custom"
AI_PROXY_MODES = (
    (AI_PROXY_MODE_INHERIT, "Inherit from provider"),
    (AI_PROXY_MODE_DIRECT, "Direct (no proxy)"),
    (AI_PROXY_MODE_CUSTOM, "Custom proxy"),
)

AI_LOG_STATUS_SUCCESS = "success"
AI_LOG_STATUS_ERROR = "error"
AI_LOG_STATUS_TIMEOUT = "timeout"
AI_LOG_STATUS_RATE_LIMITED = "rate_limited"
AI_LOG_STATUS_BUDGET_EXCEEDED = "budget_exceeded"
AI_LOG_STATUS_KEY_EXPIRED = "key_expired"
AI_LOG_STATUSES = (
    (AI_LOG_STATUS_SUCCESS, "Success"),
    (AI_LOG_STATUS_ERROR, "Error"),
    (AI_LOG_STATUS_TIMEOUT, "Timeout"),
    (AI_LOG_STATUS_RATE_LIMITED, "Rate limited"),
    (AI_LOG_STATUS_BUDGET_EXCEEDED, "Budget exceeded"),
    (AI_LOG_STATUS_KEY_EXPIRED, "Key expired"),
)

AI_MEDIA_DIRECTION_INPUT = "input"
AI_MEDIA_DIRECTION_OUTPUT = "output"
AI_MEDIA_DIRECTIONS = (
    (AI_MEDIA_DIRECTION_INPUT, "Input"),
    (AI_MEDIA_DIRECTION_OUTPUT, "Output"),
)


def default_input_modalities():
    return ["Text"]


def default_output_modalities():
    return ["Text"]


def make_secret_hint(secret: str) -> str:
    raw = (secret or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••"
    prefix = raw[:3] if len(raw) >= 12 else ""
    return f"{prefix}••••{raw[-4:]}"


def _set_encrypted_proxy_url(instance, raw_proxy_url: str) -> None:
    from plane.ai.security import validate_ai_proxy_url

    cleaned = (raw_proxy_url or "").strip() if isinstance(raw_proxy_url, str) else ""
    if cleaned:
        instance.proxy_url_encrypted = encrypt_data(validate_ai_proxy_url(cleaned))
    else:
        instance.proxy_url_encrypted = ""


def _get_decrypted_proxy_url(instance) -> str:
    return (decrypt_data(instance.proxy_url_encrypted) or "") if instance.proxy_url_encrypted else ""


def _mask_encrypted_proxy_url(instance) -> str:
    from plane.ai.security import mask_ai_proxy_url

    raw = _get_decrypted_proxy_url(instance)
    return mask_ai_proxy_url(raw) if raw else ""


class AIProvider(models.Model):
    """Registered AI upstream provider (e.g., OpenAI, OpenRouter, Anthropic, Gemini, local vLLM/Ollama)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=255)
    provider_type = models.CharField(
        max_length=32,
        choices=AI_PROVIDER_TYPES,
        default=AI_PROVIDER_TYPE_OPENAI_COMPATIBLE,
    )
    base_url = models.CharField(max_length=1000)
    proxy_url_encrypted = models.TextField(blank=True, default="")
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    default_headers = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        db_table = "ai_providers"
        ordering = ("-created_at",)
        verbose_name = "AI Provider"
        verbose_name_plural = "AI Providers"

    def __str__(self):
        return f"{self.name} ({self.provider_type})"

    def set_proxy_url(self, raw_proxy_url: str) -> None:
        _set_encrypted_proxy_url(self, raw_proxy_url)

    def get_proxy_url(self) -> str:
        return _get_decrypted_proxy_url(self)

    @property
    def has_proxy(self) -> bool:
        return bool(self.proxy_url_encrypted)

    @property
    def proxy_url_masked(self) -> str:
        return _mask_encrypted_proxy_url(self)


class AIAPIKey(models.Model):
    """Encrypted API key linked to an AIProvider with budget/rate/token limits and optional lifetime."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.ForeignKey(AIProvider, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)
    api_secret_encrypted = models.TextField(blank=True, default="")
    secret_hint = models.CharField(max_length=32, blank=True, default="")

    # Limits
    budget_limit_usd = models.DecimalField(max_digits=14, decimal_places=6, null=True, blank=True)
    rate_limit_rpm = models.PositiveIntegerField(null=True, blank=True)
    daily_token_limit = models.BigIntegerField(null=True, blank=True)

    # Usage counters
    spent_usd = models.DecimalField(max_digits=14, decimal_places=6, default=Decimal("0"))
    total_requests = models.BigIntegerField(default=0)
    total_tokens = models.BigIntegerField(default=0)
    last_used_at = models.DateTimeField(null=True, blank=True)

    # Lifetime
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    lifetime_days = models.PositiveIntegerField(null=True, blank=True)

    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        db_table = "ai_api_keys"
        ordering = ("-created_at",)
        verbose_name = "AI API Key"
        verbose_name_plural = "AI API Keys"

    def __str__(self):
        return f"{self.name} ({self.provider.name})"

    def set_api_secret(self, raw_secret: str) -> None:
        from plane.ai.security import validate_api_secret

        cleaned = validate_api_secret(raw_secret or "")
        if cleaned:
            self.api_secret_encrypted = encrypt_data(cleaned)
            self.secret_hint = make_secret_hint(cleaned)
        else:
            self.api_secret_encrypted = ""
            self.secret_hint = ""

    def get_api_secret(self) -> str:
        return decrypt_data(self.api_secret_encrypted) if self.api_secret_encrypted else ""

    @property
    def has_secret(self) -> bool:
        return bool(self.api_secret_encrypted)

    @property
    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= timezone.now()

    @property
    def is_budget_exceeded(self) -> bool:
        return self.budget_limit_usd is not None and self.spent_usd >= self.budget_limit_usd


class AIModel(models.Model):
    """Configured AI model referencing an AIAPIKey, with input/output modalities, endpoint, pricing and benchmarks."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    api_key = models.ForeignKey(AIAPIKey, on_delete=models.CASCADE, related_name="models")
    name = models.CharField(max_length=255)
    model_id = models.CharField(max_length=255, db_index=True)
    input_modalities = models.JSONField(default=default_input_modalities)
    output_modalities = models.JSONField(default=default_output_modalities)
    endpoint_mode = models.CharField(max_length=16, choices=AI_ENDPOINT_MODES, default=AI_ENDPOINT_MODE_AUTO)
    endpoint_path = models.CharField(max_length=500, blank=True, default="")
    proxy_mode = models.CharField(max_length=16, choices=AI_PROXY_MODES, default=AI_PROXY_MODE_INHERIT)
    proxy_url_encrypted = models.TextField(blank=True, default="")
    description = models.TextField(blank=True, default="")
    tags = models.JSONField(default=list, blank=True)

    # Optional pricing for cost accounting (USD)
    input_price_per_1m = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    cached_input_price_per_1m = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    output_price_per_1m = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)
    image_price_usd = models.DecimalField(max_digits=12, decimal_places=6, null=True, blank=True)

    # Optional benchmarks (manual or auto-probed)
    benchmark_mode = models.CharField(max_length=16, choices=AI_BENCHMARK_MODES, default=AI_BENCHMARK_MODE_MANUAL)
    benchmarks = models.JSONField(default=dict, blank=True)
    last_benchmarked_at = models.DateTimeField(null=True, blank=True)

    is_active = models.BooleanField(default=True, db_index=True)
    is_default = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        db_table = "ai_models"
        ordering = ("-is_default", "-created_at")
        verbose_name = "AI Model"
        verbose_name_plural = "AI Models"
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="ai_model_single_default_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.name} [{self.model_id}]"

    def set_proxy_url(self, raw_proxy_url: str) -> None:
        _set_encrypted_proxy_url(self, raw_proxy_url)

    def get_proxy_url(self) -> str:
        return _get_decrypted_proxy_url(self)

    @property
    def has_proxy(self) -> bool:
        return bool(self.proxy_url_encrypted)

    @property
    def proxy_url_masked(self) -> str:
        return _mask_encrypted_proxy_url(self)

    def resolve_effective_proxy(self) -> tuple[str, str]:
        """Return (decrypted_proxy_url, source) where source is 'model', 'provider', or 'direct'."""
        if self.proxy_mode == AI_PROXY_MODE_DIRECT:
            return "", "direct"
        if self.proxy_mode == AI_PROXY_MODE_CUSTOM:
            custom = self.get_proxy_url()
            return (custom, "model") if custom else ("", "direct")
        provider = getattr(getattr(self, "api_key", None), "provider", None)
        prov_proxy = provider.get_proxy_url() if provider is not None else ""
        return (prov_proxy, "provider") if prov_proxy else ("", "direct")


class AIRequestLog(models.Model):
    """Comprehensive execution log for every AI request: prompts, images, tools, usage, costs, and multi-level latency."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relations (SET_NULL to preserve audit history even if entities are removed)
    provider = models.ForeignKey(
        AIProvider, on_delete=models.SET_NULL, null=True, blank=True, related_name="request_logs"
    )
    api_key = models.ForeignKey(
        AIAPIKey, on_delete=models.SET_NULL, null=True, blank=True, related_name="request_logs"
    )
    model = models.ForeignKey(AIModel, on_delete=models.SET_NULL, null=True, blank=True, related_name="request_logs")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    workspace_id = models.UUIDField(null=True, blank=True, db_index=True)

    # Immutable snapshots of provider / key / model
    provider_name = models.CharField(max_length=255, blank=True, default="")
    provider_type = models.CharField(max_length=32, blank=True, default="")
    provider_base_url = models.CharField(max_length=1000, blank=True, default="")
    proxy_source = models.CharField(max_length=16, blank=True, default="direct")
    proxy_url_masked = models.CharField(max_length=512, blank=True, default="")
    api_key_name = models.CharField(max_length=255, blank=True, default="")
    api_key_hint = models.CharField(max_length=32, blank=True, default="")
    model_name = models.CharField(max_length=255, blank=True, default="")
    model_id_snapshot = models.CharField(max_length=255, blank=True, default="", db_index=True)
    input_modalities = models.JSONField(default=list, blank=True)
    output_modalities = models.JSONField(default=list, blank=True)

    # Request details
    caller = models.CharField(max_length=64, default="api", db_index=True)
    operation = models.CharField(max_length=32, default="chat", db_index=True)
    request_endpoint = models.CharField(max_length=1000, blank=True, default="")
    request_method = models.CharField(max_length=10, default="POST")
    request_params = models.JSONField(default=dict, blank=True)
    request_headers_sanitized = models.JSONField(default=dict, blank=True)
    prompt_messages = models.JSONField(default=list, blank=True)
    input_images = models.JSONField(default=list, blank=True)
    tools_provided = models.JSONField(default=list, blank=True)

    # Execution & response
    tool_calls = models.JSONField(default=list, blank=True)
    output_text = models.TextField(blank=True, default="")
    output_payload = models.JSONField(default=dict, blank=True)
    output_images = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=24, choices=AI_LOG_STATUSES, default=AI_LOG_STATUS_SUCCESS, db_index=True)
    http_status = models.PositiveSmallIntegerField(null=True, blank=True)
    error_message = models.TextField(blank=True, default="")

    # Tokens & Cost
    input_tokens = models.BigIntegerField(default=0)
    cached_tokens = models.BigIntegerField(default=0)
    output_tokens = models.BigIntegerField(default=0)
    total_tokens = models.BigIntegerField(default=0)
    input_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=Decimal("0"))
    cached_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=Decimal("0"))
    output_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=Decimal("0"))
    image_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=Decimal("0"))
    total_cost_usd = models.DecimalField(max_digits=14, decimal_places=8, default=Decimal("0"))

    # Multi-level latencies (milliseconds)
    prepare_ms = models.PositiveIntegerField(null=True, blank=True)
    ttfb_ms = models.PositiveIntegerField(null=True, blank=True)
    provider_ms = models.PositiveIntegerField(null=True, blank=True)
    tool_execution_ms = models.PositiveIntegerField(null=True, blank=True)
    postprocess_ms = models.PositiveIntegerField(null=True, blank=True)
    total_ms = models.PositiveIntegerField(null=True, blank=True)
    latencies_breakdown = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "ai_request_logs"
        ordering = ("-created_at",)
        verbose_name = "AI Request Log"
        verbose_name_plural = "AI Request Logs"
        indexes = [
            models.Index(fields=["-created_at"], name="ai_req_log_created_idx"),
            models.Index(fields=["status", "-created_at"], name="ai_req_log_status_idx"),
            models.Index(fields=["model_id_snapshot", "-created_at"], name="ai_req_log_model_idx"),
        ]

    def __str__(self):
        return f"AIRequestLog({self.model_id_snapshot}, {self.status})"


class AIMediaAsset(models.Model):
    """Input or output image binary/storage asset attached to an AIRequestLog."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    log = models.ForeignKey(AIRequestLog, on_delete=models.CASCADE, related_name="media_assets")
    direction = models.CharField(max_length=16, choices=AI_MEDIA_DIRECTIONS, db_index=True)
    mime_type = models.CharField(max_length=64)
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, db_index=True)
    storage_key = models.CharField(max_length=500, blank=True, default="")
    binary_data = models.BinaryField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "ai_media_assets"
        ordering = ("created_at",)
        verbose_name = "AI Media Asset"
        verbose_name_plural = "AI Media Assets"

    def __str__(self):
        return f"AIMediaAsset({self.direction}, {self.mime_type}, {self.size_bytes}B)"
