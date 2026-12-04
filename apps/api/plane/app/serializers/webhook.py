# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import ipaddress
import socket
from urllib.parse import urlparse

# Third party imports
from rest_framework import serializers

# Module imports
from .base import DynamicBaseSerializer
from plane.db.models import Webhook, WebhookLog
from plane.db.models.webhook import validate_domain, validate_schema


def is_public_ip(ip_str: str) -> bool:
    """Return True only for globally routable unicast IPs (blocks private, loopback, link-local, CGNAT, multicast)."""
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(ip.is_global and not ip.is_multicast and not ip.is_unspecified)


def validate_public_webhook_url(url: str, *, request=None) -> str:
    """Validate that a webhook URL targets a public HTTP(S) host (used at registration and delivery time)."""
    parsed = urlparse(url or "")
    if parsed.scheme not in ("http", "https"):
        raise serializers.ValidationError({"url": "URL must start with http:// or https://."})
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise serializers.ValidationError({"url": "Invalid URL: No hostname found."})

    try:
        ip_addresses = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        raise serializers.ValidationError({"url": "Hostname could not be resolved."})

    if not ip_addresses:
        raise serializers.ValidationError({"url": "No IP addresses found for the hostname."})

    for addr in ip_addresses:
        if not is_public_ip(addr[4][0]):
            raise serializers.ValidationError({"url": "URL resolves to a blocked non-public IP address."})

    disallowed_domains = ["gizmo.so"]
    if request:
        request_host = request.get_host().split(":")[0].lower()
        if request_host:
            disallowed_domains.append(request_host)

    if any(hostname == domain or hostname.endswith("." + domain) for domain in disallowed_domains):
        raise serializers.ValidationError({"url": "URL domain or its subdomain is not allowed."})

    return url


class WebhookSerializer(DynamicBaseSerializer):
    url = serializers.URLField(validators=[validate_schema, validate_domain])

    def create(self, validated_data):
        url = validated_data.get("url", None)
        validate_public_webhook_url(url, request=self.context.get("request"))
        return Webhook.objects.create(**validated_data)

    def update(self, instance, validated_data):
        url = validated_data.get("url", None)
        if url:
            validate_public_webhook_url(url, request=self.context.get("request"))
        return super().update(instance, validated_data)

    class Meta:
        model = Webhook
        fields = "__all__"
        read_only_fields = ["workspace", "secret_key", "deleted_at"]


class WebhookLogSerializer(DynamicBaseSerializer):
    class Meta:
        model = WebhookLog
        fields = "__all__"
        read_only_fields = ["workspace", "webhook"]
