import { z } from "zod";

import {
  invalidateLookup,
  listOf,
  pageQuery,
  paginated,
  resolveProject,
  resolveWorkspace,
  summarizeProject,
  MAX_PER_PAGE,
} from "../helpers";
import { READ_ONLY, WRITE, defineTool } from "./define";

const project = z.string().describe("Project id (UUID) or identifier, e.g. WEB");
const perPage = z.number().int().min(1).max(MAX_PER_PAGE).optional().describe(`Page size (max ${MAX_PER_PAGE})`);
const cursor = z.string().optional().describe("Cursor from next_cursor of a previous call");

export const contextTools = [
  defineTool({
    name: "whoami",
    title: "Who am I",
    description: "Returns the user that owns the API token and the workspace the tools will use by default.",
    scope: "read",
    input: {},
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const me = (await ctx.api.get<Record<string, unknown>>("/users/me/")) ?? {};
      let workspace: string | null = null;
      try {
        workspace = resolveWorkspace(ctx, args.workspace_slug);
      } catch {
        workspace = null;
      }
      const tokenScopes = me.token_scopes ?? ctx.tokenInfo?.scopes;
      const tokenWorkspace =
        me.token_workspace !== undefined ? me.token_workspace : (ctx.tokenInfo?.workspace ?? undefined);
      return {
        user: {
          id: me.id,
          ...(me.username !== undefined ? { username: me.username } : {}),
          display_name: me.display_name,
          first_name: me.first_name,
          last_name: me.last_name,
          email: me.email,
          is_bot: me.is_bot,
          ...(me.user_timezone !== undefined ? { user_timezone: me.user_timezone } : {}),
          ...(me.is_instance_admin !== undefined ? { is_instance_admin: me.is_instance_admin } : {}),
          ...(me.is_instance_super_admin !== undefined ? { is_instance_super_admin: me.is_instance_super_admin } : {}),
          ...(me.instance_admin_role !== undefined ? { instance_admin_role: me.instance_admin_role } : {}),
        },
        workspace_slug: workspace,
        ...(tokenScopes !== undefined ? { token_scopes: tokenScopes } : {}),
        ...(tokenWorkspace !== undefined ? { token_workspace: tokenWorkspace } : {}),
      };
    },
  }),
  defineTool({
    name: "list_workspaces",
    title: "List workspaces",
    description:
      "Lists the workspaces this token can work in (a token for all workspaces returns every workspace of the user). Use the slug as workspace_slug in the other tools.",
    scope: "read",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) =>
      listOf(await ctx.api.get("/users/me/workspaces/")).map((workspace) => {
        const entry: Record<string, unknown> = {
          slug: workspace.slug,
          name: workspace.name,
        };
        if (workspace.id !== undefined) entry.id = workspace.id;
        if (workspace.role !== undefined) entry.role = workspace.role;
        return entry;
      }),
  }),
  defineTool({
    name: "list_projects",
    title: "List projects",
    description: "Lists projects of the workspace that the token's user can see.",
    scope: "read",
    input: { per_page: perPage, cursor },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const data = await ctx.api.get(`/workspaces/${slug}/projects/`, pageQuery(args.per_page, args.cursor));
      return paginated(data, summarizeProject);
    },
  }),
  defineTool({
    name: "get_project",
    title: "Get project",
    description: "Returns details of one project.",
    scope: "read",
    input: { project },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      return ctx.api.get(`/workspaces/${slug}/projects/${projectId}/`);
    },
  }),
  defineTool({
    name: "list_members",
    title: "List members",
    description:
      "Lists members of a project (when project is given) or of the whole workspace (workspace admin only). Use the ids as assignees or author filters.",
    scope: "read",
    input: {
      project: project.optional(),
      query: z.string().max(100).optional().describe("Optional name or email filter"),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const path = args.project
        ? `/workspaces/${slug}/projects/${await resolveProject(ctx, slug, args.project)}/members/`
        : `/workspaces/${slug}/members/`;
      const q = args.query?.trim().toLowerCase();
      return listOf(await ctx.api.get(path))
        .map((member) => {
          const entry: Record<string, unknown> = {
            id: member.id ?? member.member,
            display_name: member.display_name,
            first_name: member.first_name,
            last_name: member.last_name,
            email: member.email,
            role: member.role,
          };
          if (member.username !== undefined) entry.username = member.username;
          if (member.membership_id !== undefined) entry.membership_id = member.membership_id;
          return entry;
        })
        .filter((member) => {
          if (!q) return true;
          return [member.username, member.display_name, member.first_name, member.last_name, member.email].some(
            (field) => typeof field === "string" && field.toLowerCase().includes(q)
          );
        });
    },
  }),
  defineTool({
    name: "list_states",
    title: "List states",
    description: "Lists workflow states of a project (id, name, group: backlog/unstarted/started/completed/cancelled).",
    scope: "read",
    input: { project },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      const data = await ctx.api.get(`/workspaces/${slug}/projects/${projectId}/states/`, { per_page: MAX_PER_PAGE });
      return listOf(data).map((state) => ({
        id: state.id,
        name: state.name,
        group: state.group,
        color: state.color,
        default: state.default,
      }));
    },
  }),
  defineTool({
    name: "list_labels",
    title: "List labels",
    description: "Lists labels of a project.",
    scope: "read",
    input: { project },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      const data = await ctx.api.get(`/workspaces/${slug}/projects/${projectId}/labels/`, { per_page: MAX_PER_PAGE });
      return listOf(data).map((label) => ({
        id: label.id,
        name: label.name,
        color: label.color,
        parent: label.parent,
      }));
    },
  }),
  defineTool({
    name: "create_label",
    title: "Create label",
    description: "Creates a label in a project.",
    scope: "issues:write",
    input: {
      project,
      name: z.string().min(1).max(255),
      color: z
        .string()
        .regex(/^#[0-9a-fA-F]{6}$/)
        .optional()
        .describe("Hex color like #3a86ff"),
      description: z.string().optional(),
    },
    annotations: WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      const created = await ctx.api.post(`/workspaces/${slug}/projects/${projectId}/labels/`, {
        name: args.name,
        color: args.color,
        description: args.description,
      });
      invalidateLookup(ctx, `/workspaces/${slug}/projects/${projectId}/labels/`);
      return created;
    },
  }),
];
