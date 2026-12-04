# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Unified AI Gateway with key limits/expiry enforcement, DNS pinning, cost accounting, multi-level latency, and private media logging."""

from __future__ import annotations

import base64
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import time
from typing import Any, Callable

from django.db.models import F
from django.utils import timezone
import requests

from plane.ai.endpoints import resolve_model_endpoint
from plane.ai.security import (
    MAX_AI_INPUT_IMAGES,
    MAX_AI_OUTPUT_IMAGES,
    MAX_AI_RESPONSE_BYTES,
    MAX_TOTAL_INPUT_IMAGE_BYTES,
    decode_base64_image,
    mask_ai_proxy_url,
    pinned_http_post,
    redact_ai_secret,
    safe_fetch_remote_image,
    sanitize_ai_headers,
    sanitize_ai_payload,
    validate_image_bytes,
)
from plane.license.models import (
    AI_LOG_STATUS_BUDGET_EXCEEDED,
    AI_LOG_STATUS_ERROR,
    AI_LOG_STATUS_KEY_EXPIRED,
    AI_LOG_STATUS_RATE_LIMITED,
    AI_LOG_STATUS_SUCCESS,
    AI_LOG_STATUS_TIMEOUT,
    AI_MEDIA_DIRECTION_INPUT,
    AI_MEDIA_DIRECTION_OUTPUT,
    AIAPIKey,
    AIMediaAsset,
    AIModel,
    AIRequestLog,
)
from plane.settings.redis import redis_instance
from plane.utils.exception_logger import log_exception

ONE_MILLION = Decimal("1000000")
ZERO = Decimal("0")
MAX_COST_USD = Decimal("999999.99999999")
MAX_TOKENS = 2**62
MAX_DB_MEDIA_FALLBACK_BYTES = 4 * 1024 * 1024  # 4 MiB cap for DB BYTEA fallback
MAX_CONCURRENT_REQUESTS_PER_KEY = 10

_ATOMIC_INCR_EXPIRE_LUA = """
local current = redis.call('INCRBY', KEYS[1], ARGV[1])
if current == tonumber(ARGV[1]) then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return current
"""


def _ms(elapsed_seconds: float) -> int:
    return max(0, int(round(elapsed_seconds * 1000)))


def _safe_int(value: Any, *, max_val: int = MAX_TOKENS) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, min(parsed, max_val))


def _atomic_redis_incr(key: str, amount: int, ttl_seconds: int) -> int | None:
    try:
        ri = redis_instance()
        return int(ri.eval(_ATOMIC_INCR_EXPIRE_LUA, 1, key, int(amount), int(ttl_seconds)))
    except Exception:
        return None


def _check_key_rpm(api_key: AIAPIKey) -> bool:
    if not api_key.rate_limit_rpm:
        return True
    key = f"ai:key:rpm:{api_key.id}:{int(time.time() // 60)}"
    count = _atomic_redis_incr(key, 1, 65)
    if count is None:
        # Fail closed when an explicit RPM limit is configured and Redis is unavailable
        return False
    return count <= int(api_key.rate_limit_rpm)


def _check_key_daily_tokens(api_key: AIAPIKey) -> bool:
    if not api_key.daily_token_limit:
        return True
    try:
        ri = redis_instance()
        day = timezone.now().strftime("%Y%m%d")
        key = f"ai:key:tokens:{api_key.id}:{day}"
        current = ri.get(key)
        return int(current or 0) < int(api_key.daily_token_limit)
    except Exception:
        # Fail closed when an explicit daily token limit is configured and Redis is unavailable
        return False


def _increment_key_daily_tokens(api_key: AIAPIKey, tokens: int) -> None:
    if tokens <= 0:
        return
    day = timezone.now().strftime("%Y%m%d")
    key = f"ai:key:tokens:{api_key.id}:{day}"
    _atomic_redis_incr(key, int(tokens), 90000)


def _acquire_key_inflight_slot(api_key: AIAPIKey) -> str | None:
    """Limit concurrent in-flight requests per key to prevent N-way parallel budget overspend races."""
    if api_key.budget_limit_usd is None and api_key.daily_token_limit is None:
        return None
    key = f"ai:key:inflight:{api_key.id}"
    count = _atomic_redis_incr(key, 1, 120)
    if count is None:
        return None
    if count > MAX_CONCURRENT_REQUESTS_PER_KEY:
        try:
            redis_instance().decr(key)
        except Exception:
            pass
        return "EXCEEDED"
    return key


def _release_key_inflight_slot(slot_key: str | None) -> None:
    if not slot_key or slot_key == "EXCEEDED":
        return
    try:
        ri = redis_instance()
        val = ri.decr(slot_key)
        if int(val) <= 0:
            ri.delete(slot_key)
    except Exception:
        pass


def _get_private_s3_client_and_bucket():
    """Return (s3_client, bucket) when S3/MinIO is configured, never using public-read ACL."""
    bucket = os.environ.get("AI_MEDIA_S3_BUCKET") or os.environ.get("AWS_S3_BUCKET_NAME")
    if not bucket:
        return None, None
    try:
        from plane.settings.storage import S3Storage

        storage = S3Storage()
        if getattr(storage, "s3_client", None):
            return storage.s3_client, bucket
    except Exception:
        pass
    return None, None


def _save_media_asset(
    log: AIRequestLog,
    *,
    direction: str,
    raw_bytes: bytes,
    mime_type: str,
    metadata: dict[str, Any] | None = None,
) -> AIMediaAsset | None:
    digest = hashlib.sha256(raw_bytes).hexdigest()
    ext = {
        "image/png": "png",
        "image/jpeg": "jpg",
        "image/webp": "webp",
        "image/gif": "gif",
    }.get(mime_type, "bin")
    storage_key = ""
    binary_data: bytes | None = None

    s3_client, bucket = _get_private_s3_client_and_bucket()
    if s3_client and bucket:
        candidate = f"private/ai_logs/{log.id}/{direction}_{digest[:16]}.{ext}"
        try:
            put_kwargs = {
                "Bucket": bucket,
                "Key": candidate,
                "Body": raw_bytes,
                "ContentType": mime_type,
            }
            # Explicitly store as private (never inherit AWS_DEFAULT_ACL = 'public-read')
            if os.environ.get("USE_MINIO") != "1":
                put_kwargs["ACL"] = "private"
            s3_client.put_object(**put_kwargs)
            storage_key = candidate
        except Exception as exc:
            log_exception(exc)

    if not storage_key:
        if len(raw_bytes) > MAX_DB_MEDIA_FALLBACK_BYTES:
            return None
        binary_data = raw_bytes

    return AIMediaAsset.objects.create(
        log=log,
        direction=direction,
        mime_type=mime_type,
        size_bytes=len(raw_bytes),
        sha256=digest,
        storage_key=storage_key,
        binary_data=binary_data,
        metadata=sanitize_ai_payload(metadata or {}),
    )


def load_media_asset_bytes(asset: AIMediaAsset) -> bytes | None:
    if asset.storage_key:
        s3_client, bucket = _get_private_s3_client_and_bucket()
        if s3_client and bucket:
            try:
                obj = s3_client.get_object(Bucket=bucket, Key=asset.storage_key)
                return obj["Body"].read()
            except Exception:
                pass
    if asset.binary_data is not None:
        return bytes(asset.binary_data)
    return None


def _media_ref_dict(log_id, asset: AIMediaAsset) -> dict[str, Any]:
    return {
        "media_id": str(asset.id),
        "direction": asset.direction,
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256,
        "metadata": asset.metadata or {},
        "url": f"/api/instances/ai/logs/{log_id}/media/{asset.id}/",
    }


def _decode_input_images(input_images: list[Any] | None) -> list[dict[str, Any]]:
    """Decode and validate input images (base64 data URI, dict with data_base64, or HTTPS URL)."""
    if not input_images:
        return []
    if not isinstance(input_images, list):
        raise ValueError("input_images must be a list.")
    if len(input_images) > MAX_AI_INPUT_IMAGES:
        raise ValueError(f"At most {MAX_AI_INPUT_IMAGES} input images are supported per request.")

    decoded: list[dict[str, Any]] = []
    total_bytes = 0
    for idx, item in enumerate(input_images):
        label = f"input_{idx + 1}"
        if isinstance(item, str):
            if item.startswith("https://"):
                raw_bytes, mime = safe_fetch_remote_image(item)
            else:
                raw_bytes, mime = decode_base64_image(item)
        elif isinstance(item, dict):
            label = str(item.get("label") or item.get("filename") or label)[:128]
            if item.get("data_base64"):
                raw_bytes, mime = decode_base64_image(str(item["data_base64"]))
            elif item.get("data_url"):
                raw_bytes, mime = decode_base64_image(str(item["data_url"]))
            elif item.get("url"):
                raw_bytes, mime = safe_fetch_remote_image(str(item["url"]))
            else:
                raise ValueError(f"Input image #{idx + 1} must provide data_base64, data_url, or url.")
        else:
            raise ValueError(f"Unsupported input image format at index {idx}.")

        total_bytes += len(raw_bytes)
        if total_bytes > MAX_TOTAL_INPUT_IMAGE_BYTES:
            raise ValueError(
                f"Combined input images exceed maximum total size of {MAX_TOTAL_INPUT_IMAGE_BYTES // (1024 * 1024)} MB."
            )

        decoded.append(
            {
                "bytes": raw_bytes,
                "mime_type": mime,
                "label": label,
                "b64": base64.b64encode(raw_bytes).decode("ascii"),
            }
        )
    return decoded


def _build_auth_headers(provider_type: str, api_secret: str, default_headers: dict[str, Any] | None) -> dict[str, str]:
    headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
    if isinstance(default_headers, dict):
        for k, v in default_headers.items():
            headers[str(k)] = str(v)

    if api_secret:
        if provider_type == "anthropic":
            headers["x-api-key"] = api_secret
            headers.setdefault("anthropic-version", "2023-06-01")
        elif provider_type == "google_gemini":
            headers["x-goog-api-key"] = api_secret
        else:
            headers["Authorization"] = f"Bearer {api_secret}"
    return headers


def _normalize_prompt_messages(
    prompt: str | None,
    messages: list[dict[str, Any]] | None,
    system_prompt: str | None = None,
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    if system_prompt:
        normalized.append({"role": "system", "content": str(system_prompt)})
    if messages and isinstance(messages, list):
        for msg in messages[:100]:
            if isinstance(msg, dict) and msg.get("role"):
                normalized.append({"role": str(msg["role"])[:32], "content": msg.get("content", "")})
    if prompt is not None and str(prompt).strip():
        normalized.append({"role": "user", "content": str(prompt)})
    return normalized


def _build_provider_payload(
    *,
    operation: str,
    model_id: str,
    messages: list[dict[str, Any]],
    decoded_images: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    params: dict[str, Any],
) -> dict[str, Any]:
    if operation == "image_generation":
        prompt_text = "\n".join(
            str(m.get("content", "")) for m in messages if m.get("role") == "user" and m.get("content")
        ).strip() or "Generate an image"
        payload: dict[str, Any] = {
            "model": model_id,
            "prompt": prompt_text,
            "n": min(max(_safe_int(params.get("n", 1), max_val=MAX_AI_OUTPUT_IMAGES), 1), MAX_AI_OUTPUT_IMAGES),
            "size": str(params.get("size") or "1024x1024"),
            "response_format": str(params.get("response_format") or "b64_json"),
        }
        if params.get("quality"):
            payload["quality"] = str(params["quality"])
        return payload

    if operation == "embeddings":
        texts = [str(m.get("content", "")) for m in messages if m.get("content")]
        return {"model": model_id, "input": texts if len(texts) > 1 else (texts[0] if texts else "")}

    if operation == "rerank":
        query = str(params.get("query") or (messages[-1].get("content", "") if messages else ""))
        documents = params.get("documents") if isinstance(params.get("documents"), list) else []
        payload = {"model": model_id, "query": query, "documents": documents[:200]}
        if params.get("top_n"):
            payload["top_n"] = _safe_int(params["top_n"], max_val=200)
        return payload

    if operation == "speech":
        text = "\n".join(str(m.get("content", "")) for m in messages if m.get("content")).strip()
        return {
            "model": model_id,
            "input": text,
            "voice": str(params.get("voice") or "alloy"),
        }

    if operation == "anthropic_messages":
        system_parts = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
        chat_msgs = []
        user_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "user"]
        last_user_idx = user_indices[-1] if user_indices else -1
        for idx, m in enumerate(messages):
            if m.get("role") == "system":
                continue
            content = m.get("content", "")
            if idx == last_user_idx and decoded_images:
                blocks: list[dict[str, Any]] = []
                if isinstance(content, str) and content:
                    blocks.append({"type": "text", "text": content})
                for img in decoded_images:
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": img["mime_type"],
                                "data": img["b64"],
                            },
                        }
                    )
                chat_msgs.append({"role": m["role"], "content": blocks})
            else:
                chat_msgs.append({"role": m["role"], "content": content})
        payload = {
            "model": model_id,
            "max_tokens": _safe_int(params.get("max_tokens") or 1024, max_val=65536) or 1024,
            "messages": chat_msgs or [{"role": "user", "content": ""}],
        }
        if system_parts:
            payload["system"] = "\n\n".join(system_parts)
        if params.get("temperature") is not None:
            payload["temperature"] = float(params["temperature"])
        if tools:
            anthropic_tools = []
            for tool in tools[:64]:
                fn = tool.get("function") if isinstance(tool, dict) and isinstance(tool.get("function"), dict) else tool
                if isinstance(fn, dict) and fn.get("name"):
                    anthropic_tools.append(
                        {
                            "name": fn["name"],
                            "description": fn.get("description", ""),
                            "input_schema": fn.get("parameters") or fn.get("input_schema") or {"type": "object", "properties": {}},
                        }
                    )
            if anthropic_tools:
                payload["tools"] = anthropic_tools
        return payload

    if operation == "gemini_generate":
        contents = []
        system_parts = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
        user_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "user"]
        last_user_idx = user_indices[-1] if user_indices else -1
        for idx, m in enumerate(messages):
            if m.get("role") == "system":
                continue
            role = "model" if m.get("role") == "assistant" else "user"
            parts: list[dict[str, Any]] = []
            if m.get("content"):
                parts.append({"text": str(m["content"])})
            if idx == last_user_idx and decoded_images:
                for img in decoded_images:
                    parts.append({"inline_data": {"mime_type": img["mime_type"], "data": img["b64"]}})
            contents.append({"role": role, "parts": parts or [{"text": ""}]})
        payload = {"contents": contents or [{"role": "user", "parts": [{"text": ""}]}]}
        if system_parts:
            payload["system_instruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        gen_cfg: dict[str, Any] = {}
        if params.get("temperature") is not None:
            gen_cfg["temperature"] = float(params["temperature"])
        if params.get("max_tokens") is not None:
            gen_cfg["maxOutputTokens"] = _safe_int(params["max_tokens"], max_val=65536)
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        if tools:
            decls = []
            for tool in tools[:64]:
                fn = tool.get("function") if isinstance(tool, dict) and isinstance(tool.get("function"), dict) else tool
                if isinstance(fn, dict) and fn.get("name"):
                    decls.append(
                        {
                            "name": fn["name"],
                            "description": fn.get("description", ""),
                            "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                        }
                    )
            if decls:
                payload["tools"] = [{"function_declarations": decls}]
        return payload

    # Default: OpenAI-compatible Chat Completions
    chat_messages: list[dict[str, Any]] = []
    user_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "user"]
    last_user_idx = user_indices[-1] if user_indices else -1
    for idx, m in enumerate(messages):
        content = m.get("content", "")
        if idx == last_user_idx and decoded_images:
            parts: list[dict[str, Any]] = []
            if isinstance(content, str) and content:
                parts.append({"type": "text", "text": content})
            for img in decoded_images:
                parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{img['mime_type']};base64,{img['b64']}"},
                    }
                )
            chat_messages.append({"role": m["role"], "content": parts})
        else:
            chat_messages.append({"role": m["role"], "content": content})

    payload = {
        "model": model_id,
        "messages": chat_messages or [{"role": "user", "content": ""}],
    }
    if params.get("temperature") is not None:
        payload["temperature"] = float(params["temperature"])
    if params.get("max_tokens") is not None:
        payload["max_tokens"] = _safe_int(params["max_tokens"], max_val=65536)
    if params.get("top_p") is not None:
        payload["top_p"] = float(params["top_p"])
    if params.get("response_format"):
        payload["response_format"] = params["response_format"]
    if tools:
        normalized_tools = []
        for tool in tools[:64]:
            if isinstance(tool, dict) and tool.get("type") == "function" and isinstance(tool.get("function"), dict):
                normalized_tools.append(tool)
            elif isinstance(tool, dict) and tool.get("name"):
                normalized_tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": tool["name"],
                            "description": tool.get("description", ""),
                            "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
                        },
                    }
                )
        if normalized_tools:
            payload["tools"] = normalized_tools
            if params.get("tool_choice"):
                payload["tool_choice"] = params["tool_choice"]
    return payload


def _extract_response_data(operation: str, body_json: dict[str, Any]) -> dict[str, Any]:
    """Normalize output text, tool calls, output image specs, tokens (incl. cached), and native cost.

    SECURITY: Never auto-fetch arbitrary remote HTTP URLs returned inside untrusted chat completion outputs
    (only accept inline data URIs in chat outputs; remote HTTPS image fetch is restricted to dedicated
    image_generation responses).
    """
    output_text = ""
    tool_calls: list[dict[str, Any]] = []
    output_image_candidates: list[dict[str, Any]] = []
    input_tokens = 0
    cached_tokens = 0
    output_tokens = 0
    total_tokens = 0
    provider_cost_usd: Decimal | None = None

    if operation == "image_generation":
        for idx, item in enumerate((body_json.get("data") or [])[:MAX_AI_OUTPUT_IMAGES]):
            if not isinstance(item, dict):
                continue
            output_image_candidates.append(
                {
                    "b64": item.get("b64_json"),
                    "url": item.get("url") if isinstance(item.get("url"), str) and item["url"].startswith("https://") else None,
                    "metadata": {
                        "index": idx,
                        "revised_prompt": item.get("revised_prompt") or "",
                    },
                }
            )
            if item.get("revised_prompt"):
                output_text = (output_text + "\n" + str(item["revised_prompt"])).strip()
        usage = body_json.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = _safe_int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
            output_tokens = _safe_int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            total_tokens = _safe_int(usage.get("total_tokens") or (input_tokens + output_tokens))

    elif operation == "anthropic_messages":
        text_parts = []
        for block in body_json.get("content") or []:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text_parts.append(str(block.get("text") or ""))
            elif btype == "tool_use":
                tool_calls.append(
                    {
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "arguments": block.get("input") or {},
                        "status": "requested",
                    }
                )
        output_text = "\n".join(p for p in text_parts if p)
        usage = body_json.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = _safe_int(usage.get("input_tokens") or 0)
            cached_tokens = _safe_int(usage.get("cache_read_input_tokens") or 0)
            output_tokens = _safe_int(usage.get("output_tokens") or 0)
            total_tokens = _safe_int(input_tokens + cached_tokens + output_tokens)

    elif operation in ("gemini_generate", "gemini_image"):
        candidates = body_json.get("candidates") or []
        text_parts = []
        for cand in candidates[:1]:
            parts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
            for idx, part in enumerate(parts):
                if not isinstance(part, dict):
                    continue
                if "text" in part:
                    text_parts.append(str(part.get("text") or ""))
                if "functionCall" in part and isinstance(part["functionCall"], dict):
                    fc = part["functionCall"]
                    tool_calls.append(
                        {
                            "id": f"gemini_call_{idx}",
                            "name": str(fc.get("name") or ""),
                            "arguments": fc.get("args") or {},
                            "status": "requested",
                        }
                    )
                inline = part.get("inlineData") or part.get("inline_data")
                if isinstance(inline, dict) and inline.get("data"):
                    output_image_candidates.append(
                        {"b64": inline.get("data"), "url": None, "metadata": {"index": idx}}
                    )
        for idx, pred in enumerate((body_json.get("predictions") or [])[:MAX_AI_OUTPUT_IMAGES]):
            if isinstance(pred, dict) and pred.get("bytesBase64Encoded"):
                output_image_candidates.append(
                    {"b64": pred["bytesBase64Encoded"], "url": None, "metadata": {"index": idx}}
                )
        output_text = "\n".join(p for p in text_parts if p)
        usage = body_json.get("usageMetadata") or {}
        if isinstance(usage, dict):
            input_tokens = _safe_int(usage.get("promptTokenCount") or 0)
            cached_tokens = _safe_int(usage.get("cachedContentTokenCount") or 0)
            output_tokens = _safe_int(usage.get("candidatesTokenCount") or 0)
            total_tokens = _safe_int(usage.get("totalTokenCount") or (input_tokens + output_tokens))

    elif operation == "embeddings":
        data = body_json.get("data") or []
        dims = len(data[0].get("embedding") or []) if data and isinstance(data[0], dict) else 0
        output_text = f"Embeddings generated: {len(data)} vector(s), dimensions={dims}"
        usage = body_json.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = _safe_int(usage.get("prompt_tokens") or 0)
            total_tokens = _safe_int(usage.get("total_tokens") or input_tokens)

    elif operation == "rerank":
        results = body_json.get("results") or []
        output_text = f"Reranked {len(results)} document(s)."
        meta = body_json.get("meta") or body_json.get("usage") or {}
        if isinstance(meta, dict):
            total_tokens = _safe_int(meta.get("total_tokens") or 0)

    else:
        # OpenAI-compatible Chat Completions (inline data:image/* only; never SSRF-fetch arbitrary chat URLs)
        choices = body_json.get("choices") or []
        if choices and isinstance(choices[0], dict):
            message = choices[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, str):
                output_text = content
            elif isinstance(content, list):
                parts = []
                for idx, block in enumerate(content):
                    if isinstance(block, dict):
                        if block.get("type") == "text":
                            parts.append(str(block.get("text") or ""))
                        elif block.get("type") == "image_url" and isinstance(block.get("image_url"), dict):
                            img_url = str(block["image_url"].get("url") or "")
                            if img_url.startswith("data:image/"):
                                output_image_candidates.append({"b64": img_url, "url": None, "metadata": {"index": idx}})
                output_text = "\n".join(p for p in parts if p)
            for idx, img in enumerate((message.get("images") or [])[:MAX_AI_OUTPUT_IMAGES]):
                if isinstance(img, dict):
                    img_url = (img.get("image_url") or {}).get("url") if isinstance(img.get("image_url"), dict) else img.get("url")
                    if isinstance(img_url, str) and img_url.startswith("data:image/"):
                        output_image_candidates.append({"b64": img_url, "url": None, "metadata": {"index": idx}})
            for tc in message.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments")
                parsed_args = raw_args
                if isinstance(raw_args, str):
                    try:
                        parsed_args = json.loads(raw_args)
                    except ValueError:
                        parsed_args = raw_args
                tool_calls.append(
                    {
                        "id": str(tc.get("id") or ""),
                        "name": str(fn.get("name") or ""),
                        "arguments": parsed_args,
                        "status": "requested",
                    }
                )
        usage = body_json.get("usage") or {}
        if isinstance(usage, dict):
            input_tokens = _safe_int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
            if isinstance(prompt_details, dict):
                cached_tokens = _safe_int(prompt_details.get("cached_tokens") or 0)
            else:
                cached_tokens = _safe_int(usage.get("cached_tokens") or 0)
            output_tokens = _safe_int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            total_tokens = _safe_int(usage.get("total_tokens") or (input_tokens + output_tokens))
            if usage.get("cost") is not None:
                try:
                    parsed_cost = Decimal(str(usage["cost"]))
                    if parsed_cost.is_finite() and parsed_cost >= ZERO:
                        provider_cost_usd = min(parsed_cost, MAX_COST_USD)
                except (InvalidOperation, ValueError, TypeError):
                    provider_cost_usd = None

    return {
        "output_text": output_text,
        "tool_calls": tool_calls,
        "output_image_candidates": output_image_candidates,
        "input_tokens": input_tokens,
        "cached_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens or _safe_int(input_tokens + output_tokens),
        "provider_cost_usd": provider_cost_usd,
    }


def _clamp_cost(value: Decimal) -> Decimal:
    quant = Decimal("0.00000001")
    if not value.is_finite() or value <= ZERO:
        return ZERO.quantize(quant)
    return min(value, MAX_COST_USD).quantize(quant)


def _compute_costs(
    ai_model: AIModel,
    *,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
    output_image_count: int,
    provider_cost_usd: Decimal | None,
) -> dict[str, Decimal]:
    non_cached_input = max(0, input_tokens - cached_tokens)
    in_rate = ai_model.input_price_per_1m
    cached_rate = ai_model.cached_input_price_per_1m if ai_model.cached_input_price_per_1m is not None else in_rate
    out_rate = ai_model.output_price_per_1m
    img_rate = ai_model.image_price_usd

    input_cost = (Decimal(non_cached_input) * in_rate / ONE_MILLION) if in_rate is not None else ZERO
    cached_cost = (Decimal(cached_tokens) * cached_rate / ONE_MILLION) if cached_rate is not None else ZERO
    output_cost = (Decimal(output_tokens) * out_rate / ONE_MILLION) if out_rate is not None else ZERO
    image_cost = (Decimal(output_image_count) * img_rate) if img_rate is not None else ZERO
    total_cost = input_cost + cached_cost + output_cost + image_cost
    if total_cost == ZERO and provider_cost_usd is not None and provider_cost_usd.is_finite() and provider_cost_usd > ZERO:
        total_cost = provider_cost_usd

    return {
        "input_cost_usd": _clamp_cost(input_cost),
        "cached_cost_usd": _clamp_cost(cached_cost),
        "output_cost_usd": _clamp_cost(output_cost),
        "image_cost_usd": _clamp_cost(image_cost),
        "total_cost_usd": _clamp_cost(total_cost),
    }


def execute_ai_request(
    ai_model: AIModel,
    *,
    prompt: str | None = None,
    messages: list[dict[str, Any]] | None = None,
    system_prompt: str | None = None,
    input_images: list[Any] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_executor: Callable[[str, Any], Any] | None = None,
    params: dict[str, Any] | None = None,
    caller: str = "api",
    user=None,
    workspace_id=None,
    operation_override: str | None = None,
    timeout: int = 60,
) -> AIRequestLog:
    """
    Execute an AI request against a configured AIModel with DNS-pinned HTTP, secret redaction,
    key limits/expiry enforcement, cost accounting, multi-level latency, and private media logging.
    """
    total_start = time.monotonic()
    prepare_start = total_start
    latencies: dict[str, Any] = {}

    api_key = ai_model.api_key
    provider = api_key.provider
    effective_proxy_url, proxy_source = ai_model.resolve_effective_proxy()
    proxy_masked = mask_ai_proxy_url(effective_proxy_url) if effective_proxy_url else ""
    params = dict(params or {})
    normalized_messages = _normalize_prompt_messages(prompt, messages, system_prompt=system_prompt)
    sanitized_tools = sanitize_ai_payload(tools or [])

    full_url, _rel_path, operation = resolve_model_endpoint(
        provider_type=provider.provider_type,
        base_url=provider.base_url,
        output_modalities=list(ai_model.output_modalities or ["Text"]),
        model_id=ai_model.model_id,
        endpoint_mode=ai_model.endpoint_mode,
        endpoint_path=ai_model.endpoint_path,
        operation_override=operation_override,
    )

    log = AIRequestLog(
        provider=provider,
        api_key=api_key,
        model=ai_model,
        user=user if getattr(user, "is_authenticated", False) else None,
        workspace_id=workspace_id,
        provider_name=provider.name,
        provider_type=provider.provider_type,
        provider_base_url=provider.base_url,
        proxy_source=proxy_source,
        proxy_url_masked=proxy_masked,
        api_key_name=api_key.name,
        api_key_hint=api_key.secret_hint,
        model_name=ai_model.name,
        model_id_snapshot=ai_model.model_id,
        input_modalities=list(ai_model.input_modalities or []),
        output_modalities=list(ai_model.output_modalities or []),
        caller=str(caller or "api")[:64],
        operation=operation[:32],
        request_endpoint=full_url[:1000],
        request_method="POST",
        request_params=sanitize_ai_payload(params),
        prompt_messages=sanitize_ai_payload(normalized_messages),
        tools_provided=sanitized_tools if isinstance(sanitized_tools, list) else [],
        status=AI_LOG_STATUS_ERROR,
    )

    def _finalize_rejection(status_code_label: str, error_msg: str, http_status: int | None = None) -> AIRequestLog:
        now_t = time.monotonic()
        log.status = status_code_label
        log.http_status = http_status
        log.error_message = redact_ai_secret(error_msg)[:2000]
        log.prepare_ms = _ms(now_t - prepare_start)
        log.total_ms = _ms(now_t - total_start)
        latencies["prepare_ms"] = log.prepare_ms
        latencies["total_ms"] = log.total_ms
        log.latencies_breakdown = latencies
        log.save()
        return log

    # 1. Policy, expiry, concurrency, rate limit, and fresh-DB budget checks
    policy_start = time.monotonic()
    if not provider.is_active:
        return _finalize_rejection(AI_LOG_STATUS_ERROR, "AI provider is disabled.")
    if not api_key.is_active:
        return _finalize_rejection(AI_LOG_STATUS_ERROR, "AI API key is disabled.")
    if not ai_model.is_active:
        return _finalize_rejection(AI_LOG_STATUS_ERROR, "AI model is disabled.")
    if api_key.is_expired:
        return _finalize_rejection(AI_LOG_STATUS_KEY_EXPIRED, "AI API key has expired.")

    # Re-read fresh spent_usd from DB to minimize stale-object budget races
    if api_key.budget_limit_usd is not None:
        fresh_spent = AIAPIKey.objects.filter(pk=api_key.pk).values_list("spent_usd", flat=True).first()
        if fresh_spent is not None and fresh_spent >= api_key.budget_limit_usd:
            return _finalize_rejection(AI_LOG_STATUS_BUDGET_EXCEEDED, "AI API key USD budget limit exceeded.")

    if not _check_key_rpm(api_key):
        return _finalize_rejection(AI_LOG_STATUS_RATE_LIMITED, "AI API key RPM rate limit exceeded.")
    if not _check_key_daily_tokens(api_key):
        return _finalize_rejection(AI_LOG_STATUS_RATE_LIMITED, "AI API key daily token limit exceeded.")

    inflight_slot = _acquire_key_inflight_slot(api_key)
    if inflight_slot == "EXCEEDED":
        return _finalize_rejection(AI_LOG_STATUS_RATE_LIMITED, "Too many concurrent requests for this AI API key.")
    latencies["policy_check_ms"] = _ms(time.monotonic() - policy_start)

    raw_secret = ""
    try:
        # 2. Decode & validate input images BEFORE opening upstream socket
        img_prep_start = time.monotonic()
        try:
            decoded_input_images = _decode_input_images(input_images)
        except (ValueError, TimeoutError) as exc:
            return _finalize_rejection(AI_LOG_STATUS_ERROR, f"Invalid input image: {exc}")
        latencies["input_image_prep_ms"] = _ms(time.monotonic() - img_prep_start)

        # 3. Decrypt API key & assemble provider HTTP payload
        raw_secret = api_key.get_api_secret()
        headers = _build_auth_headers(provider.provider_type, raw_secret, provider.default_headers)
        log.request_headers_sanitized = sanitize_ai_headers(headers)

        payload = _build_provider_payload(
            operation=operation,
            model_id=ai_model.model_id,
            messages=normalized_messages,
            decoded_images=decoded_input_images,
            tools=tools,
            params=params,
        )
        log.prepare_ms = _ms(time.monotonic() - prepare_start)
        latencies["prepare_ms"] = log.prepare_ms

        # Persist log row & input images before network call, then drop binary refs from memory
        log.save()
        saved_input_refs: list[dict[str, Any]] = []
        for img in decoded_input_images:
            asset = _save_media_asset(
                log,
                direction=AI_MEDIA_DIRECTION_INPUT,
                raw_bytes=img["bytes"],
                mime_type=img["mime_type"],
                metadata={"label": img["label"]},
            )
            if asset is not None:
                saved_input_refs.append(_media_ref_dict(log.id, asset))
            img["bytes"] = b""
            img["b64"] = ""
        decoded_input_images.clear()
        if saved_input_refs:
            log.input_images = saved_input_refs

        # 4. Execute DNS-pinned upstream HTTP call immediately after DNS check, with hard wall-clock deadline
        http_start = time.monotonic()
        deadline = http_start + max(5, int(timeout))
        raw_body_bytes = b""
        content_type = ""
        try:
            response = pinned_http_post(
                full_url,
                headers=headers,
                json_payload=payload,
                timeout=(10, timeout),
                allow_private_override=True,
                proxy_url=effective_proxy_url or None,
            )
            del payload
            try:
                log.ttfb_ms = _ms(time.monotonic() - http_start)
                latencies["http_ttfb_ms"] = log.ttfb_ms
                log.http_status = response.status_code
                content_type = (response.headers.get("Content-Type") or "").lower()

                if 300 <= response.status_code < 400:
                    log.provider_ms = _ms(time.monotonic() - http_start)
                    log.status = AI_LOG_STATUS_ERROR
                    log.error_message = "Upstream provider attempted an HTTP redirect, which is disallowed for security."
                    log.total_ms = _ms(time.monotonic() - total_start)
                    latencies["provider_ms"] = log.provider_ms
                    latencies["total_ms"] = log.total_ms
                    log.latencies_breakdown = latencies
                    log.save()
                    return log

                body_read_start = time.monotonic()
                chunks: list[bytes] = []
                total_bytes = 0
                for chunk in response.iter_content(chunk_size=65536):
                    if time.monotonic() > deadline:
                        raise requests.Timeout("Provider response exceeded total wall-clock deadline.")
                    if not chunk:
                        continue
                    total_bytes += len(chunk)
                    if total_bytes > MAX_AI_RESPONSE_BYTES:
                        raise ValueError("Provider response exceeded maximum size limit (25 MB).")
                    chunks.append(chunk)
                raw_body_bytes = b"".join(chunks)
                chunks.clear()
                latencies["http_body_read_ms"] = _ms(time.monotonic() - body_read_start)
                log.provider_ms = _ms(time.monotonic() - http_start)
                latencies["provider_ms"] = log.provider_ms
            finally:
                response.close()
        except requests.Timeout:
            log.provider_ms = _ms(time.monotonic() - http_start)
            log.status = AI_LOG_STATUS_TIMEOUT
            log.error_message = f"Provider request timed out after {timeout}s."
            log.total_ms = _ms(time.monotonic() - total_start)
            latencies["provider_ms"] = log.provider_ms
            latencies["total_ms"] = log.total_ms
            log.latencies_breakdown = latencies
            log.save()
            return log
        except requests.exceptions.InvalidHeader:
            # Never interpolate InvalidHeader exception text, which can contain plaintext Authorization header values
            log.provider_ms = _ms(time.monotonic() - http_start)
            log.status = AI_LOG_STATUS_ERROR
            log.error_message = "Invalid upstream request header (check API key and provider default headers)."
            log.total_ms = _ms(time.monotonic() - total_start)
            latencies["provider_ms"] = log.provider_ms
            latencies["total_ms"] = log.total_ms
            log.latencies_breakdown = latencies
            log.save()
            return log
        except requests.exceptions.InvalidSchema as exc:
            log.provider_ms = _ms(time.monotonic() - http_start)
            log.status = AI_LOG_STATUS_ERROR
            if "socks" in str(exc).lower():
                log.error_message = "SOCKS5 proxy support requires the PySocks package."
            else:
                log.error_message = redact_ai_secret(f"Upstream proxy schema error: {exc}", raw_secret=raw_secret)[
                    :2000
                ]
            log.total_ms = _ms(time.monotonic() - total_start)
            latencies["provider_ms"] = log.provider_ms
            latencies["total_ms"] = log.total_ms
            log.latencies_breakdown = latencies
            log.save()
            return log
        except Exception as exc:
            log.provider_ms = _ms(time.monotonic() - http_start)
            log.status = AI_LOG_STATUS_ERROR
            log.error_message = redact_ai_secret(f"Upstream request failed: {exc}", raw_secret=raw_secret)[:2000]
            log.total_ms = _ms(time.monotonic() - total_start)
            latencies["provider_ms"] = log.provider_ms
            latencies["total_ms"] = log.total_ms
            log.latencies_breakdown = latencies
            log.save()
            return log

        # 5. Postprocess: parse body, execute tools if requested, persist output images privately, compute costs
        post_start = time.monotonic()
        if log.http_status and log.http_status >= 400:
            err_preview = raw_body_bytes[:2000].decode("utf-8", errors="replace")
            log.status = AI_LOG_STATUS_RATE_LIMITED if log.http_status == 429 else AI_LOG_STATUS_ERROR
            log.error_message = redact_ai_secret(f"HTTP {log.http_status}: {err_preview}", raw_secret=raw_secret)[:2000]
            log.postprocess_ms = _ms(time.monotonic() - post_start)
            log.total_ms = _ms(time.monotonic() - total_start)
            latencies["postprocess_ms"] = log.postprocess_ms
            latencies["total_ms"] = log.total_ms
            log.latencies_breakdown = latencies
            log.save()
            return log

        parsed_body: dict[str, Any] = {}
        if content_type.startswith("image/"):
            extracted = {
                "output_text": "",
                "tool_calls": [],
                "output_image_candidates": [{"raw_bytes": raw_body_bytes, "metadata": {"index": 0}}],
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "provider_cost_usd": None,
            }
        elif content_type.startswith("audio/"):
            extracted = {
                "output_text": f"[Audio response: {content_type}, {len(raw_body_bytes)} bytes]",
                "tool_calls": [],
                "output_image_candidates": [],
                "input_tokens": 0,
                "cached_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "provider_cost_usd": None,
            }
        else:
            try:
                parsed_body = json.loads(raw_body_bytes.decode("utf-8"))
                if not isinstance(parsed_body, dict):
                    parsed_body = {"result": parsed_body}
            except Exception:
                parsed_body = {"raw_text": raw_body_bytes[:8000].decode("utf-8", errors="replace")}
            extracted = _extract_response_data(operation, parsed_body)
        raw_body_bytes = b""

        # Execute returned tool calls if caller supplied a tool_executor
        tool_calls = extracted["tool_calls"]
        tool_exec_total_ms = 0
        tool_timings: list[dict[str, Any]] = []
        if tool_calls and tool_executor is not None:
            for tc in tool_calls:
                tc_start = time.monotonic()
                try:
                    res = tool_executor(tc["name"], tc.get("arguments"))
                    tc["result"] = sanitize_ai_payload(res, raw_secret=raw_secret)
                    tc["status"] = "executed"
                except Exception as exc:
                    tc["result"] = {"error": redact_ai_secret(str(exc), raw_secret=raw_secret)[:500]}
                    tc["status"] = "failed"
                tc_ms = _ms(time.monotonic() - tc_start)
                tc["duration_ms"] = tc_ms
                tool_exec_total_ms += tc_ms
                tool_timings.append({"name": tc["name"], "duration_ms": tc_ms, "status": tc["status"]})
        log.tool_execution_ms = tool_exec_total_ms
        if tool_timings:
            latencies["tools"] = tool_timings

        # Persist output images privately
        media_start = time.monotonic()
        saved_output_refs: list[dict[str, Any]] = []
        for cand in (extracted["output_image_candidates"] or [])[:MAX_AI_OUTPUT_IMAGES]:
            try:
                if cand.get("raw_bytes"):
                    img_bytes, img_mime = validate_image_bytes(cand["raw_bytes"])
                elif cand.get("b64"):
                    img_bytes, img_mime = decode_base64_image(str(cand["b64"]))
                elif cand.get("url"):
                    img_bytes, img_mime = safe_fetch_remote_image(
                        str(cand["url"]),
                        proxy_url=effective_proxy_url or None,
                    )
                else:
                    continue
                asset = _save_media_asset(
                    log,
                    direction=AI_MEDIA_DIRECTION_OUTPUT,
                    raw_bytes=img_bytes,
                    mime_type=img_mime,
                    metadata=cand.get("metadata") or {},
                )
                if asset is not None:
                    saved_output_refs.append(_media_ref_dict(log.id, asset))
            except Exception as exc:
                log_exception(exc)
        if saved_output_refs:
            latencies["output_media_persist_ms"] = _ms(time.monotonic() - media_start)

        costs = _compute_costs(
            ai_model,
            input_tokens=extracted["input_tokens"],
            cached_tokens=extracted["cached_tokens"],
            output_tokens=extracted["output_tokens"],
            output_image_count=len(saved_output_refs),
            provider_cost_usd=extracted["provider_cost_usd"],
        )

        log.status = AI_LOG_STATUS_SUCCESS
        log.output_text = redact_ai_secret(extracted["output_text"] or "", raw_secret=raw_secret)[:50000]
        log.output_payload = sanitize_ai_payload(parsed_body, raw_secret=raw_secret) if parsed_body else {}
        log.tool_calls = sanitize_ai_payload(tool_calls, raw_secret=raw_secret) if isinstance(tool_calls, list) else []
        log.output_images = saved_output_refs
        log.input_tokens = extracted["input_tokens"]
        log.cached_tokens = extracted["cached_tokens"]
        log.output_tokens = extracted["output_tokens"]
        log.total_tokens = extracted["total_tokens"]
        log.input_cost_usd = costs["input_cost_usd"]
        log.cached_cost_usd = costs["cached_cost_usd"]
        log.output_cost_usd = costs["output_cost_usd"]
        log.image_cost_usd = costs["image_cost_usd"]
        log.total_cost_usd = costs["total_cost_usd"]
        log.postprocess_ms = _ms(time.monotonic() - post_start)
        log.total_ms = _ms(time.monotonic() - total_start)
        latencies["tool_execution_ms"] = log.tool_execution_ms
        latencies["postprocess_ms"] = log.postprocess_ms
        latencies["total_ms"] = log.total_ms
        log.latencies_breakdown = latencies
        log.save()

        # Atomically update AIAPIKey usage counters
        try:
            AIAPIKey.objects.filter(pk=api_key.pk).update(
                total_requests=F("total_requests") + 1,
                total_tokens=F("total_tokens") + log.total_tokens,
                spent_usd=F("spent_usd") + log.total_cost_usd,
                last_used_at=timezone.now(),
            )
            _increment_key_daily_tokens(api_key, log.total_tokens)
        except Exception as exc:
            log_exception(exc)

        return log
    finally:
        _release_key_inflight_slot(inflight_slot)
