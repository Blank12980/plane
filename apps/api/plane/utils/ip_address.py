# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import ipaddress


def _parse_valid_ip(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def get_client_ip(request):
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        candidate = _parse_valid_ip(x_forwarded_for.split(",")[0])
        if candidate:
            return candidate
    return _parse_valid_ip(request.META.get("REMOTE_ADDR"))
