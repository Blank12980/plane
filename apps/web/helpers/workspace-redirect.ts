/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { IWorkspace } from "@plane/types";
import { EUserWorkspaceRoles } from "@plane/types";

export function getWorkspaceHomeUrl(
  workspaces: Record<string, Pick<IWorkspace, "slug" | "role">>,
  preferredSlug?: string | null,
  isInstanceAdmin = false
): string {
  const available = Object.values(workspaces);
  const workspace = available.find((item) => item.slug === preferredSlug) ?? available[0];
  if (!workspace) return "/invitations";
  return !isInstanceAdmin && workspace.role === EUserWorkspaceRoles.CLIENT
    ? `/${workspace.slug}/client`
    : `/${workspace.slug}`;
}

export function buildCanonicalWorkspacePath(
  pathname: string,
  currentSlug: string,
  canonicalSlug: string,
  search = "",
  hash = ""
): string | null {
  if (!pathname || !currentSlug || !canonicalSlug) return null;
  const normalizedCurrent = currentSlug.trim().toLowerCase();
  const normalizedCanonical = canonicalSlug.trim();
  if (!normalizedCurrent || !normalizedCanonical || normalizedCurrent === normalizedCanonical.toLowerCase()) {
    return null;
  }

  const trimmed = pathname.startsWith("/") ? pathname.slice(1) : pathname;
  const slashIndex = trimmed.indexOf("/");
  const firstSegment = slashIndex === -1 ? trimmed : trimmed.slice(0, slashIndex);
  const rest = slashIndex === -1 ? "" : trimmed.slice(slashIndex);

  let decodedSegment = firstSegment;
  try {
    decodedSegment = decodeURIComponent(firstSegment);
  } catch {
    decodedSegment = firstSegment;
  }

  if (decodedSegment.toLowerCase() !== normalizedCurrent) return null;

  return `/${normalizedCanonical}${rest}${search}${hash}`;
}

export function findWorkspaceBySlugOrAlias(
  workspaces: Record<string, IWorkspace> | undefined,
  rawSlug: string | undefined
): { workspace: IWorkspace; isAlias: boolean } | null {
  if (!workspaces || !rawSlug) return null;
  const normalizedSlug = rawSlug.trim().toLowerCase();
  if (!normalizedSlug) return null;

  const list = Object.values(workspaces);
  const primaryMatch = list.find((workspace) => workspace?.slug?.toLowerCase() === normalizedSlug);
  if (primaryMatch) {
    return { workspace: primaryMatch, isAlias: false };
  }

  const aliasMatch = list.find((workspace) =>
    workspace?.aliases?.some((alias) => alias.is_active && alias.slug.toLowerCase() === normalizedSlug)
  );
  if (aliasMatch) {
    return { workspace: aliasMatch, isAlias: true };
  }

  return null;
}
