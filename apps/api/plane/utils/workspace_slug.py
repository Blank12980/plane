# Copyright (c) 2023-present Gizmo Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import logging
import re
from typing import Optional

# Django imports
from django.core.cache import cache
from django.db import transaction

# Module imports
from plane.utils.constants import RESTRICTED_WORKSPACE_SLUGS

logger = logging.getLogger("plane.api")

WORKSPACE_SLUG_RE = re.compile(r"^[a-z0-9_-]+$")
ALIAS_CACHE_PREFIX = "ws_slug_alias:"
ALIAS_CACHE_TTL = 300
CACHE_MISS = "__MISS__"
MAX_WORKSPACE_SLUG_LENGTH = 48


class WorkspaceSlugError(ValueError):
    """Validation or conflict error for workspace slug and alias operations."""

    def __init__(self, message: str, *, code: str = "invalid_slug", status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code


def normalize_workspace_slug(raw_slug: Optional[str]) -> str:
    return (raw_slug or "").strip().lower()


def validate_workspace_slug(raw_slug: Optional[str]) -> str:
    slug = normalize_workspace_slug(raw_slug)
    if not slug:
        raise WorkspaceSlugError("URL рабочего пространства обязателен.", code="required", status_code=400)
    if len(slug) > MAX_WORKSPACE_SLUG_LENGTH:
        raise WorkspaceSlugError(
            f"URL не должен превышать {MAX_WORKSPACE_SLUG_LENGTH} символов.",
            code="too_long",
            status_code=400,
        )
    if not WORKSPACE_SLUG_RE.match(slug):
        raise WorkspaceSlugError(
            "URL может содержать только латинские буквы, цифры, дефис (-) и подчёркивание (_).",
            code="invalid_format",
            status_code=400,
        )
    if slug in RESTRICTED_WORKSPACE_SLUGS:
        raise WorkspaceSlugError(
            "Этот URL зарезервирован системой и недоступен.",
            code="restricted",
            status_code=400,
        )
    return slug


def invalidate_workspace_slug_cache(*slugs: Optional[str]) -> None:
    keys = []
    for raw_slug in slugs:
        slug = normalize_workspace_slug(raw_slug)
        if slug:
            keys.append(f"{ALIAS_CACHE_PREFIX}{slug}")
    if not keys:
        return
    try:
        cache.delete_many(keys)
    except Exception as exc:
        logger.warning("Failed to invalidate workspace slug cache keys %s: %s", keys, exc)


def check_workspace_slug_availability(
    raw_slug: Optional[str],
    *,
    for_primary_workspace=None,
) -> tuple[bool, Optional[str], bool]:
    """Return (is_available, reason, is_own_alias)."""
    from plane.db.models import Workspace, WorkspaceSlugAlias

    try:
        slug = validate_workspace_slug(raw_slug)
    except WorkspaceSlugError as exc:
        return False, exc.code, False

    ws_qs = Workspace.objects.filter(slug__iexact=slug)
    if for_primary_workspace is not None:
        ws_qs = ws_qs.exclude(pk=for_primary_workspace.pk)
    if ws_qs.exists():
        return False, "taken", False

    alias = WorkspaceSlugAlias.objects.filter(slug__iexact=slug, deleted_at__isnull=True).first()
    if alias is not None:
        if for_primary_workspace is not None and alias.workspace_id == for_primary_workspace.pk:
            return True, None, True
        return False, "alias_taken", False

    return True, None, False


def resolve_alias_to_canonical_slug(raw_slug: Optional[str]) -> Optional[str]:
    """Resolve an active WorkspaceSlugAlias to its workspace's canonical primary slug."""
    from plane.db.models import Workspace, WorkspaceSlugAlias

    slug = normalize_workspace_slug(raw_slug)
    if not slug or slug == "file-assets" or slug in RESTRICTED_WORKSPACE_SLUGS:
        return None

    cache_key = f"{ALIAS_CACHE_PREFIX}{slug}"
    try:
        cached = cache.get(cache_key)
    except Exception as exc:
        logger.warning("Failed to read workspace slug alias cache for %s: %s", slug, exc)
        cached = None

    if cached == CACHE_MISS:
        return None
    if isinstance(cached, str) and cached:
        return cached

    if Workspace.objects.filter(slug__iexact=slug).exists():
        try:
            cache.set(cache_key, CACHE_MISS, ALIAS_CACHE_TTL)
        except Exception as exc:
            logger.warning("Failed to write workspace slug cache miss for %s: %s", slug, exc)
        return None

    canonical = (
        WorkspaceSlugAlias.objects.filter(
            slug__iexact=slug,
            is_active=True,
            deleted_at__isnull=True,
            workspace__deleted_at__isnull=True,
        )
        .values_list("workspace__slug", flat=True)
        .first()
    )

    try:
        cache.set(cache_key, canonical if canonical else CACHE_MISS, ALIAS_CACHE_TTL)
    except Exception as exc:
        logger.warning("Failed to write workspace slug alias cache for %s: %s", slug, exc)

    return canonical


def _invalidate_workspace_api_caches(*slugs: str) -> None:
    keys = [
        "/api/workspaces/",
        "/api/users/me/workspaces/",
    ]
    for slug in slugs:
        if slug:
            keys.append(f"workspaces/{slug}/states/")
    try:
        cache.delete_many(keys)
    except Exception as exc:
        logger.warning("Failed to invalidate workspace API caches %s: %s", keys, exc)


def change_workspace_slug(
    workspace,
    raw_new_slug: str,
    *,
    keep_previous_as_alias: bool = True,
    actor=None,
):
    """Atomically change a workspace's primary slug and optionally retain the previous slug as an active alias."""
    from django.utils import timezone

    from plane.db.models import Workspace, WorkspaceSlugAlias

    new_slug = validate_workspace_slug(raw_new_slug)

    with transaction.atomic():
        locked_workspace = Workspace.objects.select_for_update().get(pk=workspace.pk)
        old_slug = normalize_workspace_slug(locked_workspace.slug)

        if new_slug == old_slug:
            return locked_workspace

        available, reason, _is_own_alias = check_workspace_slug_availability(
            new_slug,
            for_primary_workspace=locked_workspace,
        )
        if not available:
            if reason in ("taken", "alias_taken"):
                raise WorkspaceSlugError(
                    "Этот URL уже занят другим рабочим пространством или дополнительной ссылкой.",
                    code=reason,
                    status_code=409,
                )
            raise WorkspaceSlugError(
                "Указанный URL недоступен.",
                code=reason or "invalid_slug",
                status_code=400,
            )

        # Release any existing alias on THIS workspace that matches the new primary slug.
        all_alias_slugs = list(
            WorkspaceSlugAlias.objects.filter(
                workspace=locked_workspace,
                deleted_at__isnull=True,
            ).values_list("slug", flat=True)
        )
        WorkspaceSlugAlias.objects.filter(
            workspace=locked_workspace,
            slug__iexact=new_slug,
            deleted_at__isnull=True,
        ).update(deleted_at=timezone.now(), is_active=False)

        locked_workspace.slug = new_slug
        update_fields = ["slug", "updated_at"]
        if actor is not None:
            locked_workspace.updated_by = actor
            update_fields.append("updated_by")
        locked_workspace.save(update_fields=update_fields)

        if keep_previous_as_alias:
            WorkspaceSlugAlias.objects.create(
                workspace=locked_workspace,
                slug=old_slug,
                is_active=True,
                created_by=actor,
            )

        def _after_commit():
            invalidate_workspace_slug_cache(old_slug, new_slug, *all_alias_slugs)
            _invalidate_workspace_api_caches(old_slug, new_slug)

        transaction.on_commit(_after_commit)

    return locked_workspace
