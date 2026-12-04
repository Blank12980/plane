# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import ipaddress
import logging
from typing import Any, Dict, Optional

# Third party imports
from celery import shared_task
from pymongo.collection import Collection

# Django imports
from plane.db.models import APIActivityLog
from plane.settings.mongo import MongoConnection
from plane.utils.exception_logger import log_exception


logger = logging.getLogger("plane.worker")

ALLOWED_POSTGRES_FIELDS = frozenset(
    {
        "token_identifier",
        "path",
        "method",
        "query_params",
        "headers",
        "body",
        "response_code",
        "response_body",
        "ip_address",
        "user_agent",
        "mcp_tool",
        "token_source",
        "duration_ms",
        "created_by_id",
        "updated_by_id",
    }
)


def _truncate(value: Any, max_length: int) -> Optional[str]:
    if value is None:
        return None
    text = str(value)
    return text[:max_length] if len(text) > max_length else text


def _normalize_ip(value: Any) -> Optional[str]:
    if not value:
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError:
        return None


def _prepare_postgres_payload(log_data: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = {k: v for k, v in log_data.items() if k in ALLOWED_POSTGRES_FIELDS}
    if "token_identifier" in cleaned:
        cleaned["token_identifier"] = _truncate(cleaned["token_identifier"], 255) or ""
    if "path" in cleaned:
        cleaned["path"] = _truncate(cleaned["path"], 255) or ""
    if "method" in cleaned:
        cleaned["method"] = _truncate(cleaned["method"], 10) or ""
    if "query_params" in cleaned:
        cleaned["query_params"] = _truncate(cleaned["query_params"], 2048)
    if "headers" in cleaned:
        cleaned["headers"] = _truncate(cleaned["headers"], 4096)
    if "body" in cleaned:
        cleaned["body"] = _truncate(cleaned["body"], 10000)
    if "response_body" in cleaned:
        cleaned["response_body"] = _truncate(cleaned["response_body"], 10000)
    if "user_agent" in cleaned:
        cleaned["user_agent"] = _truncate(cleaned["user_agent"], 512)
    if "mcp_tool" in cleaned:
        cleaned["mcp_tool"] = _truncate(cleaned["mcp_tool"], 128)
    if "token_source" in cleaned:
        cleaned["token_source"] = _truncate(cleaned["token_source"], 16)
    if "ip_address" in cleaned:
        cleaned["ip_address"] = _normalize_ip(cleaned["ip_address"])
    if cleaned.get("duration_ms") is not None:
        try:
            cleaned["duration_ms"] = max(0, min(int(cleaned["duration_ms"]), 2_147_483_647))
        except (TypeError, ValueError):
            cleaned["duration_ms"] = None
    return cleaned


def get_mongo_collection() -> Optional[Collection]:
    """
    Returns the MongoDB collection for external API activity logs.
    """
    if not MongoConnection.is_configured():
        logger.info("MongoDB not configured")
        return None

    try:
        return MongoConnection.get_collection("api_activity_logs")
    except Exception as e:
        logger.error(f"Error getting MongoDB collection: {str(e)}")
        log_exception(e)
        return None


def safe_decode_body(content: bytes) -> Optional[str]:
    if content is None or content == b"":
        return None
    if content.startswith(b"\x89PNG") or content.startswith(b"\xff\xd8\xff") or content.startswith(b"%PDF"):
        return "[Binary Content]"
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return "[Could not decode content]"


def log_to_mongo(log_document: Dict[str, Any]) -> bool:
    mongo_collection = get_mongo_collection()
    if mongo_collection is None:
        logger.info("MongoDB not configured")
        return False

    try:
        mongo_collection.insert_one(dict(log_document))
        return True
    except Exception as e:
        log_exception(e)
        return False


def log_to_postgres(log_data: Dict[str, Any]) -> bool:
    try:
        payload = _prepare_postgres_payload(log_data)
        APIActivityLog.objects.create(**payload)
        return True
    except Exception as e:
        log_exception(e)
        return False


@shared_task
def process_logs(
    log_data: Dict[str, Any],
    mongo_log: Dict[str, Any],
    is_mcp: bool = False,
    skip_postgres: bool = False,
) -> None:
    mongo_ok = False
    if MongoConnection.is_configured():
        mongo_ok = log_to_mongo(mongo_log)

    if not skip_postgres and (is_mcp or not mongo_ok):
        log_to_postgres(log_data)
