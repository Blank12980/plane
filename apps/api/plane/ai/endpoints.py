# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Modality normalization and auto/manual endpoint resolution for AI models."""

from __future__ import annotations

from urllib.parse import quote

from plane.ai.security import validate_endpoint_path

INPUT_MODALITY_CHOICES = ("Text", "Image", "Audio", "Video")
OUTPUT_MODALITY_CHOICES = (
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

# Case-insensitive & common-typo normalization map
_INPUT_MAP = {m.lower(): m for m in INPUT_MODALITY_CHOICES}
_OUTPUT_MAP = {
    **{m.lower(): m for m in OUTPUT_MODALITY_CHOICES},
    "embendings": "Embeddings",
    "embedding": "Embeddings",
}


def normalize_input_modalities(values) -> list[str]:
    if not isinstance(values, list) or not values:
        raise ValueError("At least one input modality is required.")
    result: list[str] = []
    for raw in values:
        key = str(raw).strip().lower()
        canonical = _INPUT_MAP.get(key)
        if not canonical:
            raise ValueError(
                f"Invalid input modality '{raw}'. Allowed values: {', '.join(INPUT_MODALITY_CHOICES)}."
            )
        if canonical not in result:
            result.append(canonical)
    return result


def normalize_output_modalities(values) -> list[str]:
    if not isinstance(values, list) or not values:
        raise ValueError("At least one output modality is required.")
    result: list[str] = []
    for raw in values:
        key = str(raw).strip().lower()
        canonical = _OUTPUT_MAP.get(key)
        if not canonical:
            raise ValueError(
                f"Invalid output modality '{raw}'. Allowed values: {', '.join(OUTPUT_MODALITY_CHOICES)}."
            )
        if canonical not in result:
            result.append(canonical)
    return result


def infer_operation(provider_type: str, output_modalities: list[str], operation_override: str | None = None) -> str:
    if operation_override:
        return operation_override
    outputs = set(output_modalities or ["Text"])
    if provider_type == "anthropic":
        return "anthropic_messages"
    if provider_type == "google_gemini":
        return "gemini_generate"
    if "Image" in outputs and "Text" not in outputs:
        return "image_generation"
    if "Embeddings" in outputs and "Text" not in outputs:
        return "embeddings"
    if "Rerank" in outputs and "Text" not in outputs:
        return "rerank"
    if "Speech" in outputs and "Text" not in outputs:
        return "speech"
    if "Transcription" in outputs and "Text" not in outputs:
        return "transcription"
    if "Video" in outputs and "Text" not in outputs:
        return "video_generation"
    return "chat"


def auto_endpoint_path(provider_type: str, base_url: str, output_modalities: list[str], model_id: str, operation: str | None = None) -> tuple[str, str]:
    """Infer relative endpoint path and operation kind from provider type and model modalities."""
    op = infer_operation(provider_type, output_modalities, operation_override=operation)
    base_clean = (base_url or "").rstrip("/")

    if op == "anthropic_messages":
        path = "/messages" if base_clean.endswith("/v1") else "/v1/messages"
        return path, op

    if op == "gemini_generate":
        safe_model = quote((model_id or "").strip(), safe="._-")
        if "Image" in set(output_modalities or []) and "Text" not in set(output_modalities or []):
            return f"/models/{safe_model}:predict", "gemini_image"
        return f"/models/{safe_model}:generateContent", op

    mapping = {
        "image_generation": "/images/generations",
        "embeddings": "/embeddings",
        "rerank": "/rerank",
        "speech": "/audio/speech",
        "transcription": "/audio/transcriptions",
        "video_generation": "/videos/generations",
        "chat": "/chat/completions",
    }
    return mapping.get(op, "/chat/completions"), op


def resolve_model_endpoint(
    *,
    provider_type: str,
    base_url: str,
    output_modalities: list[str],
    model_id: str,
    endpoint_mode: str = "auto",
    endpoint_path: str = "",
    operation_override: str | None = None,
) -> tuple[str, str, str]:
    """
    Returns (full_url, relative_path, operation_kind).
    In 'manual' mode, joins the validated relative endpoint_path onto base_url.
    """
    auto_path, operation = auto_endpoint_path(
        provider_type=provider_type,
        base_url=base_url,
        output_modalities=output_modalities,
        model_id=model_id,
        operation=operation_override,
    )
    if endpoint_mode == "manual" and (endpoint_path or "").strip():
        rel_path = validate_endpoint_path(endpoint_path)
    else:
        rel_path = auto_path

    base_clean = (base_url or "").rstrip("/")
    full_url = f"{base_clean}{rel_path}"
    return full_url, rel_path, operation
