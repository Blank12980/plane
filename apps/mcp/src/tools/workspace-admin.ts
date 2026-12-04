import { z } from "zod";

import { ToolInputError } from "../context";
import { resolveProject, resolveWorkspace } from "../helpers";
import { DESTRUCTIVE, IDEMPOTENT_WRITE, READ_ONLY, WRITE, defineTool } from "./define";

const projectArg = z.string().describe("Project id (UUID) or identifier, e.g. WEB");

export const workspaceAdminTools = [
  defineTool({
    name: "get_workspace_settings",
    title: "Get workspace settings",
    description:
      "Returns settings and summary metrics of the workspace (name, slug, organization size, timezone, counts).",
    scope: "read",
    input: {},
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      return ctx.api.get(`/workspaces/${slug}/settings/`);
    },
  }),
  defineTool({
    name: "update_workspace_settings",
    title: "Update workspace settings",
    description: "Updates workspace settings (name, organization_size, timezone). Requires Workspace Admin (role 20).",
    scope: "workspace:admin",
    input: {
      name: z.string().min(1).max(80).optional(),
      organization_size: z.string().max(20).nullable().optional(),
      timezone: z.string().max(100).optional().describe("IANA timezone, e.g. Europe/Moscow or UTC"),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const body: Record<string, unknown> = {};
      if (args.name !== undefined) body.name = args.name;
      if (args.organization_size !== undefined) body.organization_size = args.organization_size;
      if (args.timezone !== undefined) body.timezone = args.timezone;
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one field to update: name, organization_size, or timezone.");
      }
      return ctx.api.patch(`/workspaces/${slug}/settings/`, body);
    },
  }),
  defineTool({
    name: "update_project_settings",
    title: "Update project settings",
    description:
      "Updates settings of a project in the workspace (name, description, visibility network, module/cycle/page/intake views, timezone). Requires Workspace/Project Admin.",
    scope: "workspace:admin",
    input: {
      project: projectArg,
      name: z.string().min(1).max(255).optional(),
      description: z.string().max(2000).optional(),
      network: z
        .union([z.literal(0), z.literal(2)])
        .optional()
        .describe("0 = Secret (private), 2 = Public"),
      cycle_view: z.boolean().optional(),
      module_view: z.boolean().optional(),
      issue_views_view: z.boolean().optional(),
      page_view: z.boolean().optional(),
      intake_view: z.boolean().optional(),
      archive_in: z.number().int().min(0).max(12).optional(),
      close_in: z.number().int().min(0).max(12).optional(),
      timezone: z.string().max(100).optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      const body: Record<string, unknown> = {};
      for (const key of [
        "name",
        "description",
        "network",
        "cycle_view",
        "module_view",
        "issue_views_view",
        "page_view",
        "intake_view",
        "archive_in",
        "close_in",
        "timezone",
      ] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one project setting field to update.");
      }
      return ctx.api.patch(`/workspaces/${slug}/projects/${projectId}/`, body);
    },
  }),
  defineTool({
    name: "update_workspace_member_role",
    title: "Update workspace member role",
    description:
      "Changes a member's role in the workspace (5=Guest, 15=Member, 20=Admin). Requires Workspace Admin (role 20). Cannot demote the last admin or owner.",
    scope: "workspace:admin",
    input: {
      membership_id: z.string().uuid().describe("WorkspaceMember record UUID"),
      role: z.union([z.literal(5), z.literal(15), z.literal(20)]).describe("5=Guest, 15=Member, 20=Admin"),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      return ctx.api.patch(`/workspaces/${slug}/members/${args.membership_id}/`, { role: args.role });
    },
  }),
  defineTool({
    name: "remove_workspace_member",
    title: "Remove workspace member",
    description:
      "Deactivates/removes a member from the workspace. Requires Workspace Admin (role 20) and confirm: true.",
    scope: "workspace:admin",
    input: {
      membership_id: z.string().uuid().describe("WorkspaceMember record UUID"),
      confirm: z.literal(true).describe("Must be true to confirm removing this member"),
    },
    annotations: DESTRUCTIVE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      await ctx.api.delete(`/workspaces/${slug}/members/${args.membership_id}/`);
      return { removed: true, membership_id: args.membership_id };
    },
  }),
  defineTool({
    name: "list_workspace_webhooks",
    title: "List workspace webhooks",
    description:
      "Lists outbound webhooks configured in the workspace (secret keys are never returned). Requires Workspace Admin.",
    scope: "workspace:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      return ctx.api.get(`/workspaces/${slug}/webhooks/`);
    },
  }),
  defineTool({
    name: "create_workspace_webhook",
    title: "Create workspace webhook",
    description: "Creates an outbound webhook for workspace events (URL is SSRF-validated). Requires Workspace Admin.",
    scope: "workspace:admin",
    input: {
      url: z.string().url().max(1024),
      is_active: z.boolean().optional(),
      project: z.boolean().optional(),
      issue: z.boolean().optional(),
      cycle: z.boolean().optional(),
      module: z.boolean().optional(),
      issue_comment: z.boolean().optional(),
    },
    annotations: WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const body: Record<string, unknown> = { url: args.url };
      for (const key of ["is_active", "project", "issue", "cycle", "module", "issue_comment"] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      return ctx.api.post(`/workspaces/${slug}/webhooks/`, body);
    },
  }),
  defineTool({
    name: "delete_workspace_webhook",
    title: "Delete workspace webhook",
    description: "Deletes an outbound workspace webhook. Requires Workspace Admin and confirm: true.",
    scope: "workspace:admin",
    input: {
      webhook_id: z.string().uuid(),
      confirm: z.literal(true).describe("Must be true to confirm deleting this webhook"),
    },
    annotations: DESTRUCTIVE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      await ctx.api.delete(`/workspaces/${slug}/webhooks/${args.webhook_id}/`);
      return { deleted: true, webhook_id: args.webhook_id };
    },
  }),
];
