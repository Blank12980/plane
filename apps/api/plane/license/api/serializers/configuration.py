# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from .base import BaseSerializer
from plane.license.models import InstanceConfiguration

# Sentinel returned for non-empty encrypted secrets so plaintext secrets are never exposed in GET responses.
MASKED_SECRET_VALUE = "••••••••"


class InstanceConfigurationSerializer(BaseSerializer):
    class Meta:
        model = InstanceConfiguration
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.is_encrypted:
            data["is_secret_set"] = bool(instance.value)
            data["value"] = MASKED_SECRET_VALUE if instance.value else ""
        else:
            data["is_secret_set"] = False
        return data
