/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import type { IWorkspace } from "@plane/types";
import {
  buildCanonicalWorkspacePath,
  findWorkspaceBySlugOrAlias,
  getWorkspaceHomeUrl,
} from "@/helpers/workspace-redirect";

describe("workspace home", () => {
  const workspaces = { one: { slug: "one", role: 15 }, two: { slug: "two", role: 15 } };

  it("lets users without a workspace wait for invitations", () => {
    expect(getWorkspaceHomeUrl({})).toBe("/invitations");
    expect(getWorkspaceHomeUrl({}, "deleted")).toBe("/invitations");
  });

  it("restores an available workspace and falls back after membership is revoked", () => {
    expect(getWorkspaceHomeUrl(workspaces, "two")).toBe("/two");
    expect(getWorkspaceHomeUrl(workspaces, "deleted")).toBe("/one");
  });

  it("opens the resource portal for a client", () => {
    expect(getWorkspaceHomeUrl({ client: { slug: "client", role: 3 } })).toBe("/client/client");
  });

  it("preserves the normal home for an instance administrator", () => {
    expect(getWorkspaceHomeUrl({ team: { slug: "team", role: 3 } }, "team", true)).toBe("/team");
  });
});

describe("buildCanonicalWorkspacePath", () => {
  it("redirects old workspace alias paths to the primary slug preserving subpath, query, and hash", () => {
    expect(buildCanonicalWorkspacePath("/pm-bogatyreva/browse/TRACKER-7/", "pm-bogatyreva", "gizmo")).toBe(
      "/gizmo/browse/TRACKER-7/"
    );
    expect(
      buildCanonicalWorkspacePath("/PM-Bogatyreva/browse/TRACKER-7/", "pm-bogatyreva", "gizmo", "?tab=comments", "#top")
    ).toBe("/gizmo/browse/TRACKER-7/?tab=comments#top");
    expect(buildCanonicalWorkspacePath("/pm-bogatyreva", "pm-bogatyreva", "gizmo")).toBe("/gizmo");
  });

  it("returns null when slug already matches canonical or path prefix differs", () => {
    expect(buildCanonicalWorkspacePath("/gizmo/browse/TRACKER-7/", "gizmo", "gizmo")).toBeNull();
    expect(buildCanonicalWorkspacePath("/other/browse/TRACKER-7/", "pm-bogatyreva", "gizmo")).toBeNull();
  });
});

describe("findWorkspaceBySlugOrAlias", () => {
  const ws = {
    id: "w-1",
    name: "Gizmo",
    slug: "gizmo",
    aliases: [
      { id: "a-1", slug: "pm-bogatyreva", is_active: true },
      { id: "a-2", slug: "disabled-old", is_active: false },
    ],
  } as unknown as IWorkspace;

  it("matches primary slug and active aliases case-insensitively", () => {
    expect(findWorkspaceBySlugOrAlias({ [ws.id]: ws }, "gizmo")).toEqual({ workspace: ws, isAlias: false });
    expect(findWorkspaceBySlugOrAlias({ [ws.id]: ws }, "PM-BOGATYREVA")).toEqual({ workspace: ws, isAlias: true });
    expect(findWorkspaceBySlugOrAlias({ [ws.id]: ws }, "disabled-old")).toBeNull();
  });
});
