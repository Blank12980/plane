# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Auto-benchmark runner for configured AIModel entities."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from plane.ai.gateway import execute_ai_request
from plane.ai.security import redact_ai_secret
from plane.license.models import AI_LOG_STATUS_SUCCESS, AIModel


def run_auto_benchmark(ai_model: AIModel, *, user=None) -> dict:
    """Run a lightweight deterministic probe suited to the model's output modalities and persist benchmark stats."""
    outputs = set(ai_model.output_modalities or ["Text"])
    params: dict = {}
    prompt = "Reply with a short 2-word confirmation: Benchmark OK."

    if "Image" in outputs and "Text" not in outputs:
        prompt = "A simple geometric blue cube on a clean white background"
        params = {"n": 1, "size": "1024x1024"}
    elif "Embeddings" in outputs and "Text" not in outputs:
        prompt = "Gizmo AI model benchmark probe sentence."
    elif "Rerank" in outputs and "Text" not in outputs:
        prompt = "project management"
        params = {
            "query": "project management",
            "documents": ["Issue tracking and sprints", "Cooking pasta recipe"],
            "top_n": 2,
        }
    elif "Speech" in outputs and "Text" not in outputs:
        prompt = "Benchmark check."
    else:
        params = {"max_tokens": 32, "temperature": 0}

    log = execute_ai_request(
        ai_model,
        prompt=prompt,
        params=params,
        caller="benchmark",
        user=user,
        timeout=45,
    )

    tokens_per_second = None
    if log.output_tokens > 0 and log.provider_ms and log.provider_ms > 0:
        tokens_per_second = round(log.output_tokens / (log.provider_ms / 1000.0), 2)

    tested_at = timezone.now()
    auto_result = {
        "status": log.status,
        "http_status": log.http_status,
        "ttfb_ms": log.ttfb_ms,
        "provider_ms": log.provider_ms,
        "total_ms": log.total_ms,
        "input_tokens": log.input_tokens,
        "cached_tokens": log.cached_tokens,
        "output_tokens": log.output_tokens,
        "tokens_per_second": tokens_per_second,
        "cost_usd": str(log.total_cost_usd),
        "log_id": str(log.id),
        "error": redact_ai_secret(log.error_message)[:300] if log.status != AI_LOG_STATUS_SUCCESS else "",
        "tested_at": tested_at.isoformat(),
    }

    # Re-fetch under row lock so concurrent edits to manual benchmarks are never clobbered
    with transaction.atomic():
        locked = AIModel.objects.select_for_update().filter(pk=ai_model.pk).first()
        if locked is not None:
            benchmarks = dict(locked.benchmarks or {})
            benchmarks["auto"] = auto_result
            locked.benchmarks = benchmarks
            locked.last_benchmarked_at = tested_at
            locked.save(update_fields=["benchmarks", "last_benchmarked_at", "updated_at"])
    return auto_result
