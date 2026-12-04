# Generated manually to match plane.license.models.ai

from decimal import Decimal
import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

import plane.license.models.ai


class Migration(migrations.Migration):

    dependencies = [
        ("license", "0011_notification_and_telegram_settings"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AIProvider",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=255)),
                (
                    "provider_type",
                    models.CharField(
                        choices=[
                            ("openai_compatible", "OpenAI-compatible"),
                            ("openai", "OpenAI"),
                            ("anthropic", "Anthropic"),
                            ("google_gemini", "Google Gemini"),
                            ("openrouter", "OpenRouter"),
                            ("ollama", "Ollama / Local"),
                            ("custom", "Custom"),
                        ],
                        default="openai_compatible",
                        max_length=32,
                    ),
                ),
                ("base_url", models.CharField(max_length=1000)),
                ("description", models.TextField(blank=True, default="")),
                ("tags", models.JSONField(blank=True, default=list)),
                ("default_headers", models.JSONField(blank=True, default=dict)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "AI Provider",
                "verbose_name_plural": "AI Providers",
                "db_table": "ai_providers",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="AIAPIKey",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=255)),
                ("description", models.TextField(blank=True, default="")),
                ("tags", models.JSONField(blank=True, default=list)),
                ("api_secret_encrypted", models.TextField(blank=True, default="")),
                ("secret_hint", models.CharField(blank=True, default="", max_length=32)),
                ("budget_limit_usd", models.DecimalField(blank=True, decimal_places=6, max_digits=14, null=True)),
                ("rate_limit_rpm", models.PositiveIntegerField(blank=True, null=True)),
                ("daily_token_limit", models.BigIntegerField(blank=True, null=True)),
                ("spent_usd", models.DecimalField(decimal_places=6, default=Decimal("0"), max_digits=14)),
                ("total_requests", models.BigIntegerField(default=0)),
                ("total_tokens", models.BigIntegerField(default=0)),
                ("last_used_at", models.DateTimeField(blank=True, null=True)),
                ("expires_at", models.DateTimeField(blank=True, db_index=True, null=True)),
                ("lifetime_days", models.PositiveIntegerField(blank=True, null=True)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "provider",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="api_keys",
                        to="license.aiprovider",
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "AI API Key",
                "verbose_name_plural": "AI API Keys",
                "db_table": "ai_api_keys",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="AIModel",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=255)),
                ("model_id", models.CharField(db_index=True, max_length=255)),
                ("input_modalities", models.JSONField(default=plane.license.models.ai.default_input_modalities)),
                ("output_modalities", models.JSONField(default=plane.license.models.ai.default_output_modalities)),
                (
                    "endpoint_mode",
                    models.CharField(
                        choices=[("auto", "Auto"), ("manual", "Manual")],
                        default="auto",
                        max_length=16,
                    ),
                ),
                ("endpoint_path", models.CharField(blank=True, default="", max_length=500)),
                ("description", models.TextField(blank=True, default="")),
                ("tags", models.JSONField(blank=True, default=list)),
                ("input_price_per_1m", models.DecimalField(blank=True, decimal_places=6, max_digits=12, null=True)),
                (
                    "cached_input_price_per_1m",
                    models.DecimalField(blank=True, decimal_places=6, max_digits=12, null=True),
                ),
                ("output_price_per_1m", models.DecimalField(blank=True, decimal_places=6, max_digits=12, null=True)),
                ("image_price_usd", models.DecimalField(blank=True, decimal_places=6, max_digits=12, null=True)),
                (
                    "benchmark_mode",
                    models.CharField(
                        choices=[("auto", "Auto"), ("manual", "Manual")],
                        default="manual",
                        max_length=16,
                    ),
                ),
                ("benchmarks", models.JSONField(blank=True, default=dict)),
                ("last_benchmarked_at", models.DateTimeField(blank=True, null=True)),
                ("is_active", models.BooleanField(db_index=True, default=True)),
                ("is_default", models.BooleanField(db_index=True, default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "api_key",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="models",
                        to="license.aiapikey",
                    ),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "updated_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "AI Model",
                "verbose_name_plural": "AI Models",
                "db_table": "ai_models",
                "ordering": ("-is_default", "-created_at"),
            },
        ),
        migrations.CreateModel(
            name="AIRequestLog",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("workspace_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("provider_name", models.CharField(blank=True, default="", max_length=255)),
                ("provider_type", models.CharField(blank=True, default="", max_length=32)),
                ("provider_base_url", models.CharField(blank=True, default="", max_length=1000)),
                ("api_key_name", models.CharField(blank=True, default="", max_length=255)),
                ("api_key_hint", models.CharField(blank=True, default="", max_length=32)),
                ("model_name", models.CharField(blank=True, default="", max_length=255)),
                ("model_id_snapshot", models.CharField(blank=True, db_index=True, default="", max_length=255)),
                ("input_modalities", models.JSONField(blank=True, default=list)),
                ("output_modalities", models.JSONField(blank=True, default=list)),
                ("caller", models.CharField(db_index=True, default="api", max_length=64)),
                ("operation", models.CharField(db_index=True, default="chat", max_length=32)),
                ("request_endpoint", models.CharField(blank=True, default="", max_length=1000)),
                ("request_method", models.CharField(default="POST", max_length=10)),
                ("request_params", models.JSONField(blank=True, default=dict)),
                ("request_headers_sanitized", models.JSONField(blank=True, default=dict)),
                ("prompt_messages", models.JSONField(blank=True, default=list)),
                ("input_images", models.JSONField(blank=True, default=list)),
                ("tools_provided", models.JSONField(blank=True, default=list)),
                ("tool_calls", models.JSONField(blank=True, default=list)),
                ("output_text", models.TextField(blank=True, default="")),
                ("output_payload", models.JSONField(blank=True, default=dict)),
                ("output_images", models.JSONField(blank=True, default=list)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("success", "Success"),
                            ("error", "Error"),
                            ("timeout", "Timeout"),
                            ("rate_limited", "Rate limited"),
                            ("budget_exceeded", "Budget exceeded"),
                            ("key_expired", "Key expired"),
                        ],
                        db_index=True,
                        default="success",
                        max_length=24,
                    ),
                ),
                ("http_status", models.PositiveSmallIntegerField(blank=True, null=True)),
                ("error_message", models.TextField(blank=True, default="")),
                ("input_tokens", models.BigIntegerField(default=0)),
                ("cached_tokens", models.BigIntegerField(default=0)),
                ("output_tokens", models.BigIntegerField(default=0)),
                ("total_tokens", models.BigIntegerField(default=0)),
                ("input_cost_usd", models.DecimalField(decimal_places=8, default=Decimal("0"), max_digits=14)),
                ("cached_cost_usd", models.DecimalField(decimal_places=8, default=Decimal("0"), max_digits=14)),
                ("output_cost_usd", models.DecimalField(decimal_places=8, default=Decimal("0"), max_digits=14)),
                ("image_cost_usd", models.DecimalField(decimal_places=8, default=Decimal("0"), max_digits=14)),
                ("total_cost_usd", models.DecimalField(decimal_places=8, default=Decimal("0"), max_digits=14)),
                ("prepare_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("ttfb_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("provider_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("tool_execution_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("postprocess_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("total_ms", models.PositiveIntegerField(blank=True, null=True)),
                ("latencies_breakdown", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "api_key",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="request_logs",
                        to="license.aiapikey",
                    ),
                ),
                (
                    "model",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="request_logs",
                        to="license.aimodel",
                    ),
                ),
                (
                    "provider",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="request_logs",
                        to="license.aiprovider",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "verbose_name": "AI Request Log",
                "verbose_name_plural": "AI Request Logs",
                "db_table": "ai_request_logs",
                "ordering": ("-created_at",),
            },
        ),
        migrations.CreateModel(
            name="AIMediaAsset",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                (
                    "direction",
                    models.CharField(
                        choices=[("input", "Input"), ("output", "Output")],
                        db_index=True,
                        max_length=16,
                    ),
                ),
                ("mime_type", models.CharField(max_length=64)),
                ("size_bytes", models.PositiveIntegerField(default=0)),
                ("sha256", models.CharField(db_index=True, max_length=64)),
                ("storage_key", models.CharField(blank=True, default="", max_length=500)),
                ("binary_data", models.BinaryField(blank=True, null=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "log",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="media_assets",
                        to="license.airequestlog",
                    ),
                ),
            ],
            options={
                "verbose_name": "AI Media Asset",
                "verbose_name_plural": "AI Media Assets",
                "db_table": "ai_media_assets",
                "ordering": ("created_at",),
            },
        ),
        migrations.AddIndex(
            model_name="airequestlog",
            index=models.Index(fields=["-created_at"], name="ai_req_log_created_idx"),
        ),
        migrations.AddIndex(
            model_name="airequestlog",
            index=models.Index(fields=["status", "-created_at"], name="ai_req_log_status_idx"),
        ),
        migrations.AddIndex(
            model_name="airequestlog",
            index=models.Index(fields=["model_id_snapshot", "-created_at"], name="ai_req_log_model_idx"),
        ),
        migrations.AddConstraint(
            model_name="aimodel",
            constraint=models.UniqueConstraint(
                condition=models.Q(("is_default", True)),
                fields=("is_default",),
                name="ai_model_single_default_uniq",
            ),
        ),
    ]
