# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import base64
from datetime import timedelta
from decimal import Decimal
import json
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.utils import timezone
import pytest
from rest_framework.test import APIClient

from plane.db.models import APIActivityLog, APIToken, User, Workspace, WorkspaceMember
from plane.license.models import (
    AIAPIKey,
    AIMediaAsset,
    AIModel,
    AIProvider,
    AIRequestLog,
    Instance,
    InstanceAdmin,
)
from plane.license.utils.encryption import decrypt_data

pytestmark = [pytest.mark.contract, pytest.mark.django_db]

TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)
TINY_PNG_B64 = base64.b64encode(TINY_PNG).decode("ascii")


@pytest.fixture
def super_admin(db):
    user = User.objects.create_user(email="superadmin@example.com", username="superadmin")
    instance = Instance.objects.create(
        instance_name="Test Gizmo",
        instance_id="test-gizmo-ai",
        current_version="test",
        last_checked_at=timezone.now(),
    )
    InstanceAdmin.objects.create(instance=instance, user=user, role=20)
    client = APIClient()
    client.force_authenticate(user=user)
    return user, client, instance


@pytest.fixture
def junior_admin(super_admin):
    _, _, instance = super_admin
    user = User.objects.create_user(email="junior@example.com", username="junior")
    InstanceAdmin.objects.create(instance=instance, user=user, role=15)
    client = APIClient()
    client.force_authenticate(user=user)
    return user, client


def _mock_stream_response(status_code: int, payload: dict, content_type: str = "application/json"):
    raw = json.dumps(payload).encode("utf-8")
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {"Content-Type": content_type}
    resp.iter_content.return_value = [raw]
    resp.close.return_value = None
    return resp


# ---- MCP Activity Logging Fix ----


def test_celery_imports_registers_logger_task():
    assert "plane.bgtasks.logger_task" in settings.CELERY_IMPORTS
    assert "plane.bgtasks.notification_task" in settings.CELERY_IMPORTS
    assert "plane.bgtasks.webhook_task" in settings.CELERY_IMPORTS


def test_mcp_request_is_captured_immediately_without_celery_worker(super_admin, workspace, create_user):
    _, admin_client, _ = super_admin
    token = APIToken.objects.create(
        user=create_user,
        workspace=workspace,
        source="mcp",
        label="Cursor Test",
        scopes=["read"],
    )
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=token.token)

    with patch("plane.license.api.views.mcp.requests.get", side_effect=OSError("offline")):
        # Forged unauthenticated X-Api-Key + X-Mcp-Tool must NOT poison MCP logs
        forged_client = APIClient()
        forged_client.credentials(HTTP_X_API_KEY="plane_api_forged_invalid_key")
        forged_resp = forged_client.get(
            f"/api/v1/workspaces/{workspace.slug}/projects/",
            HTTP_X_MCP_TOOL="poisoned_tool",
        )
        assert forged_resp.status_code in (401, 403)
        assert not APIActivityLog.objects.filter(mcp_tool="poisoned_tool").exists()

        # Malformed X-Forwarded-For must NOT break PostgreSQL inet insert / audit logging
        resp = client.get(
            f"/api/v1/workspaces/{workspace.slug}/projects/",
            HTTP_X_MCP_TOOL="list_projects",
            HTTP_X_FORWARDED_FOR="not-a-valid-ip:1234",
        )
        assert resp.status_code == 200

        log = APIActivityLog.objects.filter(mcp_tool="list_projects").first()
        assert log is not None
        assert log.token_source == "mcp"
        assert log.response_code == 200
        assert log.created_by_id == create_user.id
        assert token.token not in (log.headers or "")
        assert token.token not in (log.token_identifier or "")

        overview = admin_client.get("/api/instances/mcp/").json()
        assert overview["stats"]["calls_24h"] >= 1
        assert overview["logging"]["worker_task_registered"] is True

        activity = admin_client.get("/api/instances/mcp/activity/?tool=list_projects&status=ok").json()
        assert len(activity) >= 1
        assert activity[0]["tool"] == "list_projects"
        assert activity[0]["user"]["email"] == create_user.email


# ---- AI Entities, Security, Gateway & Media Logging ----


def test_ai_and_playground_require_super_admin(session_client, junior_admin):
    _, junior_client = junior_admin
    for url in (
        "/api/instances/ai/overview/",
        "/api/instances/ai/providers/",
        "/api/instances/ai/keys/",
        "/api/instances/ai/models/",
        "/api/instances/ai/logs/",
        "/api/instances/playground/diagnostics/",
        "/api/instances/playground/targets/",
    ):
        assert session_client.get(url).status_code == 403
        assert junior_client.get(url).status_code == 403


def test_ai_provider_key_model_crud_and_full_logging_with_images_and_tools(super_admin):
    _, admin_client, _ = super_admin

    # 1. Create provider (mock DNS resolution)
    with patch("plane.ai.security.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]):
        prov_resp = admin_client.post(
            "/api/instances/ai/providers/",
            {
                "name": "OpenAI Test",
                "provider_type": "openai",
                "base_url": "https://api.openai.com/v1",
                "description": "Primary cloud LLM",
                "tags": ["prod", "openai"],
            },
            format="json",
        )
    assert prov_resp.status_code == 201, prov_resp.content
    provider_id = prov_resp.json()["id"]

    # SSRF rejected on private/metadata URLs
    bad_prov = admin_client.post(
        "/api/instances/ai/providers/",
        {"name": "Evil", "base_url": "http://169.254.169.254/latest/meta-data"},
        format="json",
    )
    assert bad_prov.status_code == 400

    # 2. Create API key (secret encrypted, write-only, masked hint)
    raw_secret = "sk-proj-super-secret-value-99887766"
    key_resp = admin_client.post(
        "/api/instances/ai/keys/",
        {
            "provider_id": provider_id,
            "name": "Prod Key",
            "api_secret": raw_secret,
            "budget_limit_usd": "25.00",
            "rate_limit_rpm": 60,
            "daily_token_limit": 500000,
            "lifetime_days": 30,
            "description": "Main key",
            "tags": ["billing-a"],
        },
        format="json",
    )
    assert key_resp.status_code == 201, key_resp.content
    key_data = key_resp.json()
    key_id = key_data["id"]
    assert key_data["has_secret"] is True
    assert raw_secret not in json.dumps(key_data)
    db_key = AIAPIKey.objects.get(pk=key_id)
    assert db_key.api_secret_encrypted != raw_secret
    assert db_key.get_api_secret() == raw_secret

    # 3. Create Model with Input/Output modalities, pricing, auto endpoint
    model_resp = admin_client.post(
        "/api/instances/ai/models/",
        {
            "api_key_id": key_id,
            "name": "GPT-4o Vision",
            "model_id": "gpt-4o",
            "input_modalities": ["Text", "Image"],
            "output_modalities": ["Text", "Decisions"],
            "endpoint_mode": "auto",
            "input_price_per_1m": "2.50",
            "cached_input_price_per_1m": "1.25",
            "output_price_per_1m": "10.00",
            "image_price_usd": "0.04",
            "description": "Multimodal model",
            "tags": ["vision"],
            "is_default": True,
        },
        format="json",
    )
    assert model_resp.status_code == 201, model_resp.content
    model_data = model_resp.json()
    model_pk = model_data["id"]
    assert model_data["resolved_endpoint"] == "https://api.openai.com/v1/chat/completions"

    # 4. Invoke via AI Playground with input image + tools + simulated tool execution + mocked output image
    mock_upstream = _mock_stream_response(
        200,
        {
            "id": "chatcmpl-123",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": "Вот результат анализа изображения.",
                        "images": [{"image_url": {"url": f"data:image/png;base64,{TINY_PNG_B64}"}}],
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": "get_workspace_summary",
                                    "arguments": json.dumps({"workspace_slug": "demo"}),
                                },
                            }
                        ],
                    }
                }
            ],
            "usage": {
                "prompt_tokens": 1000,
                "prompt_tokens_details": {"cached_tokens": 400},
                "completion_tokens": 200,
                "total_tokens": 1200,
            },
        },
    )

    with (
        patch("plane.ai.security.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]),
        patch("plane.ai.gateway.pinned_http_post", return_value=mock_upstream),
    ):
        pg_resp = admin_client.post(
            "/api/instances/playground/ai/",
            {
                "model_id": model_pk,
                "prompt": "Опиши картинку и вызови инструмент",
                "input_images": [{"data_url": f"data:image/png;base64,{TINY_PNG_B64}", "label": "sample.png"}],
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_workspace_summary",
                            "parameters": {"type": "object", "properties": {"workspace_slug": {"type": "string"}}},
                        },
                    }
                ],
                "simulate_tool_execution": True,
            },
            format="json",
        )

    assert pg_resp.status_code == 200, pg_resp.content
    log_data = pg_resp.json()["log"]
    assert log_data["status"] == "success"
    assert log_data["tokens"] == {"input": 1000, "cached": 400, "output": 200, "total": 1200}
    assert Decimal(log_data["cost"]["total_usd"]) > 0
    assert log_data["latencies"]["total_ms"] is not None
    assert log_data["latencies"]["ttfb_ms"] is not None
    assert log_data["latencies"]["prepare_ms"] is not None
    assert log_data["request_info"]["headers"]["Authorization"] == "[REDACTED]"
    assert raw_secret not in json.dumps(log_data)
    assert len(log_data["tools_provided"]) == 1
    assert len(log_data["tool_calls"]) == 1
    assert log_data["tool_calls"][0]["status"] == "executed"
    assert len(log_data["input_images"]) == 1
    assert len(log_data["output_images"]) == 1

    # 5. Fetch output image via protected media endpoint
    media_url = log_data["output_images"][0]["url"]
    media_resp = admin_client.get(media_url)
    assert media_resp.status_code == 200
    assert media_resp["Content-Type"] == "image/png"
    assert media_resp["X-Content-Type-Options"] == "nosniff"
    assert media_resp["Cross-Origin-Resource-Policy"] == "same-origin"
    assert "sandbox" in media_resp["Content-Security-Policy"]
    assert media_resp.content == TINY_PNG

    # 6. Verify expired key is blocked and logged
    db_key.expires_at = timezone.now() - timedelta(minutes=1)
    db_key.save(update_fields=["expires_at"])
    expired_resp = admin_client.post(
        "/api/instances/playground/ai/",
        {"model_id": model_pk, "prompt": "Should fail"},
        format="json",
    )
    assert expired_resp.status_code == 200
    assert expired_resp.json()["log"]["status"] == "key_expired"


def test_playground_diagnostics_and_notification_simulator(super_admin, create_user):
    _, admin_client, _ = super_admin
    diag = admin_client.post(
        "/api/instances/playground/diagnostics/",
        {"checks": ["database", "ai", "auth"]},
        format="json",
    )
    assert diag.status_code == 200
    body = diag.json()
    assert len(body["checks"]) == 3
    assert body["checks"][0]["id"] == "database"
    assert body["checks"][0]["status"] == "ok"

    sim = admin_client.post(
        "/api/instances/playground/telegram/",
        {
            "action": "simulate_notification",
            "user_id": str(create_user.id),
            "channel": "telegram",
            "event_type": "comment",
            "relation": "assigned",
        },
        format="json",
    )
    assert sim.status_code == 200
    assert sim.json()["will_deliver"] is False
    assert len(sim.json()["reasons"]) >= 1


def test_ai_provider_and_model_proxy_inheritance_and_overrides(super_admin):
    _, admin_client, _ = super_admin
    prov_proxy = "socks5://prov_u:prov_secret@proxy.example.com:1080"
    model_proxy = "https://mod_u:mod_secret@edge.example.com:8443"

    # 1. Invalid proxy scheme rejected
    bad_prov = admin_client.post(
        "/api/instances/ai/providers/",
        {"name": "Bad Proxy", "base_url": "https://api.openai.com/v1", "proxy_url": "ftp://proxy.example.com:21"},
        format="json",
    )
    assert bad_prov.status_code == 400

    # 2. Create provider with proxy (no local DNS lookup required when proxied)
    with patch("plane.ai.security.socket.getaddrinfo", side_effect=AssertionError("must not resolve DNS locally")):
        prov_resp = admin_client.post(
            "/api/instances/ai/providers/",
            {
                "name": "OpenAI Proxied",
                "provider_type": "openai",
                "base_url": "https://api.openai.com/v1",
                "proxy_url": prov_proxy,
            },
            format="json",
        )
    assert prov_resp.status_code == 201, prov_resp.content
    prov_data = prov_resp.json()
    assert prov_data["has_proxy"] is True
    assert prov_data["proxy_url_masked"] == "socks5://••••••@proxy.example.com:1080"
    assert "prov_secret" not in prov_resp.content.decode()
    db_prov = AIProvider.objects.get(pk=prov_data["id"])
    assert decrypt_data(db_prov.proxy_url_encrypted) == prov_proxy

    key_resp = admin_client.post(
        "/api/instances/ai/keys/",
        {"provider_id": prov_data["id"], "name": "Key 1", "api_secret": "sk-proj-test-key-123456"},
        format="json",
    )
    assert key_resp.status_code == 201
    key_id = key_resp.json()["id"]

    # 3. Custom mode without proxy_url fails
    bad_model = admin_client.post(
        "/api/instances/ai/models/",
        {
            "api_key_id": key_id,
            "name": "Missing Custom Proxy",
            "model_id": "gpt-4o",
            "input_modalities": ["Text"],
            "output_modalities": ["Text"],
            "proxy_mode": "custom",
        },
        format="json",
    )
    assert bad_model.status_code == 400

    # 4. Create model with default 'inherit' -> inherits provider proxy
    model_resp = admin_client.post(
        "/api/instances/ai/models/",
        {
            "api_key_id": key_id,
            "name": "GPT-4o Inherit",
            "model_id": "gpt-4o",
            "input_modalities": ["Text"],
            "output_modalities": ["Text"],
        },
        format="json",
    )
    assert model_resp.status_code == 201, model_resp.content
    model_data = model_resp.json()
    model_pk = model_data["id"]
    assert model_data["proxy_mode"] == "inherit"
    assert model_data["effective_proxy_source"] == "provider"
    assert model_data["effective_proxy_masked"] == "socks5://••••••@proxy.example.com:1080"

    def _mock_ok():
        return _mock_stream_response(
            200,
            {
                "choices": [{"message": {"role": "assistant", "content": "OK"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )

    # 4a. Execute via Playground -> passes provider proxy to pinned_http_post & logs masked proxy
    with patch("plane.ai.gateway.pinned_http_post", return_value=_mock_ok()) as mock_post:
        pg1 = admin_client.post("/api/instances/playground/ai/", {"model_id": model_pk, "prompt": "hi"}, format="json")
    assert pg1.status_code == 200
    assert mock_post.call_args.kwargs["proxy_url"] == prov_proxy
    log1 = pg1.json()["log"]
    assert log1["provider_info"]["proxy_source"] == "provider"
    assert log1["provider_info"]["proxy_url_masked"] == "socks5://••••••@proxy.example.com:1080"

    # 5. Override with model-level custom proxy
    upd_custom = admin_client.patch(
        f"/api/instances/ai/models/{model_pk}/",
        {"proxy_mode": "custom", "proxy_url": model_proxy},
        format="json",
    )
    assert upd_custom.status_code == 200
    assert upd_custom.json()["effective_proxy_source"] == "model"
    assert upd_custom.json()["effective_proxy_masked"] == "https://••••••@edge.example.com:8443"
    assert "mod_secret" not in upd_custom.content.decode()

    with patch("plane.ai.gateway.pinned_http_post", return_value=_mock_ok()) as mock_post:
        pg2 = admin_client.post("/api/instances/playground/ai/", {"model_id": model_pk, "prompt": "hi"}, format="json")
    assert pg2.status_code == 200
    assert mock_post.call_args.kwargs["proxy_url"] == model_proxy
    log2 = pg2.json()["log"]
    assert log2["provider_info"]["proxy_source"] == "model"
    assert log2["provider_info"]["proxy_url_masked"] == "https://••••••@edge.example.com:8443"

    # 6. Override with 'direct' -> bypasses provider proxy and clears model proxy_url_encrypted
    upd_direct = admin_client.patch(
        f"/api/instances/ai/models/{model_pk}/",
        {"proxy_mode": "direct"},
        format="json",
    )
    assert upd_direct.status_code == 200
    assert upd_direct.json()["effective_proxy_source"] == "direct"
    assert upd_direct.json()["effective_proxy_masked"] == ""
    db_model = AIModel.objects.get(pk=model_pk)
    assert db_model.proxy_url_encrypted == ""

    with patch("plane.ai.gateway.pinned_http_post", return_value=_mock_ok()) as mock_post:
        pg3 = admin_client.post("/api/instances/playground/ai/", {"model_id": model_pk, "prompt": "hi"}, format="json")
    assert pg3.status_code == 200
    assert mock_post.call_args.kwargs["proxy_url"] is None
    assert pg3.json()["log"]["provider_info"]["proxy_source"] == "direct"

    # 7. Clear provider proxy
    clr_prov = admin_client.patch(
        f"/api/instances/ai/providers/{prov_data['id']}/",
        {"clear_proxy_url": True},
        format="json",
    )
    assert clr_prov.status_code == 200
    assert clr_prov.json()["has_proxy"] is False
    db_prov.refresh_from_db()
    assert db_prov.proxy_url_encrypted == ""
