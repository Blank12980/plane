# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import re

# Module imports
from plane.utils.workspace_slug import resolve_alias_to_canonical_slug

WORKSPACE_SLUG_PATH_RE = re.compile(r"^(/api/(?:(?:v1|public|assets/v2)/)?workspaces/)([^/]+)(/.*)?$")


class WorkspaceSlugAliasMiddleware:
    """Transparently rewrite API paths that address a workspace via an active slug alias."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path_info = request.path_info or ""
        match = WORKSPACE_SLUG_PATH_RE.match(path_info)
        canonical_slug = None

        if match:
            prefix, raw_slug, rest = match.groups()
            if raw_slug.lower() != "file-assets":
                canonical_slug = resolve_alias_to_canonical_slug(raw_slug)
                if canonical_slug and canonical_slug.lower() != raw_slug.lower():
                    new_path = f"{prefix}{canonical_slug}{rest or ''}"
                    request.path_info = new_path
                    request.path = new_path
                    request.META["PATH_INFO"] = new_path
                    request.workspace_slug_alias = raw_slug
                    request.workspace_canonical_slug = canonical_slug

        response = self.get_response(request)

        if canonical_slug and getattr(request, "workspace_slug_alias", None):
            response["X-Workspace-Canonical-Slug"] = canonical_slug

        return response
