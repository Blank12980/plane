import { z } from "zod";

import { ToolInputError } from "../context";
import {
  collectPages,
  MAX_PER_PAGE,
  MAX_SEARCH_RESULTS,
  pageQuery,
  paginated,
  resolveCycle,
  resolveLabels,
  resolveMember,
  resolveMembers,
  resolveModule,
  resolveProject,
  resolveProjectInfo,
  resolveState,
  resolveTags,
  resolveWorkItem,
  resolveWorkItemIds,
  resolveWorkItemRef,
  resolveWorkspace,
  summarizeComment,
  summarizeWorkItem,
  textToHtml,
  workItemUrl,
} from "../helpers";
import type { ToolContext } from "../context";
import { DESTRUCTIVE, READ_ONLY, WRITE, IDEMPOTENT_WRITE, defineTool } from "./define";

export const workItemRef = z.string().describe("Work item key like WEB-123, or its UUID (then also pass project)");
const project = z.string().describe("Project id (UUID) or identifier, e.g. WEB");
const priority = z.enum(["urgent", "high", "medium", "low", "none"]);
const date = z
  .string()
  .regex(/^\d{4}-\d{2}-\d{2}$/)
  .describe("Date in YYYY-MM-DD");
const deadline = z
  .string()
  .datetime({ offset: true })
  .or(date)
  .describe("Deadline as ISO date-time (2026-10-20T18:00:00+03:00) or date (YYYY-MM-DD, end of day UTC)");

export function normalizeDeadline(value: string | null | undefined): string | null | undefined {
  if (value === undefined || value === null) return value;
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T23:59:59Z` : value;
}

const editableFields = {
  description: z.string().optional().describe("Description as plain text/markdown or HTML"),
  state: z.string().optional().describe("State id or name (see list_states)"),
  priority: priority.optional(),
  assignees: z
    .array(z.string())
    .max(20)
    .optional()
    .describe("User ids, 'me', or member names/emails/usernames (see list_members)"),
  labels: z.array(z.string()).max(20).optional().describe("Label ids or names (see list_labels)"),
  start_date: date.nullable().optional(),
  target_date: date.nullable().optional(),
  deadline_at: deadline.nullable().optional(),
  parent: z.string().nullable().optional().describe("Parent work item key (WEB-10), UUID, or null"),
};

type EditableArgs = {
  name?: string;
  description?: string;
  state?: string;
  priority?: string;
  assignees?: string[];
  labels?: string[];
  start_date?: string | null;
  target_date?: string | null;
  deadline_at?: string | null;
  parent?: string | null;
};

async function buildPayload(ctx: ToolContext, slug: string, projectId: string, args: EditableArgs) {
  const payload: Record<string, unknown> = {};
  if (args.name !== undefined) payload.name = args.name;
  if (args.description !== undefined) payload.description_html = textToHtml(args.description);
  if (args.state !== undefined) payload.state = await resolveState(ctx, slug, projectId, args.state);
  if (args.priority !== undefined) payload.priority = args.priority;
  if (args.assignees !== undefined) payload.assignees = await resolveMembers(ctx, slug, projectId, args.assignees);
  if (args.labels !== undefined) payload.labels = await resolveLabels(ctx, slug, projectId, args.labels);
  if (args.start_date !== undefined) payload.start_date = args.start_date;
  if (args.target_date !== undefined) payload.target_date = args.target_date;
  if (args.deadline_at !== undefined) payload.deadline_at = normalizeDeadline(args.deadline_at);
  if (args.parent !== undefined) {
    if (args.parent === null) {
      payload.parent = null;
    } else {
      const parentRef = await resolveWorkItemRef(ctx, slug, args.parent, projectId);
      if (parentRef.projectId !== projectId) throw new ToolInputError("Parent work item belongs to another project.");
      payload.parent = parentRef.id;
    }
  }
  return payload;
}

const filterFields = {
  module: z.string().optional().describe("Module id, name, or 'none' (unassigned to any module)"),
  cycle: z.string().optional().describe("Cycle id, name, or 'none' (unassigned to any cycle)"),
  state: z.string().optional().describe("State id or name (see list_states)"),
  state_group: z
    .enum(["backlog", "unstarted", "started", "completed", "cancelled"])
    .optional()
    .describe("Only keep items in this state group"),
  priority: priority.optional(),
  assignee: z.string().optional().describe("User id, 'me', 'none' (unassigned), or member name/email/username"),
  label: z.string().optional().describe("Label id or name (see list_labels)"),
  tag: z.string().optional().describe("Workspace tag id or name (see list_tags)"),
  parent: z.string().optional().describe("Parent work item key (WEB-10), UUID, or 'none' (top-level only)"),
  search: z.string().max(200).optional().describe("Filter by work item title or key/sequence number"),
  has_comments: z.boolean().optional().describe("When true, only return items that have at least one comment"),
  created_after: z.string().max(40).optional().describe("ISO date or date-time"),
  created_before: z.string().max(40).optional().describe("ISO date or date-time"),
  updated_after: z.string().max(40).optional().describe("ISO date or date-time"),
  updated_before: z.string().max(40).optional().describe("ISO date or date-time"),
};

type FilterArgs = {
  module?: string;
  cycle?: string;
  state?: string;
  state_group?: string;
  priority?: string;
  assignee?: string;
  label?: string;
  tag?: string;
  parent?: string;
  search?: string;
  has_comments?: boolean;
  created_after?: string;
  created_before?: string;
  updated_after?: string;
  updated_before?: string;
};

async function resolveFilterParams(ctx: ToolContext, slug: string, projectId: string, args: FilterArgs) {
  const query: Record<string, string | boolean | undefined> = {
    state_group: args.state_group,
    priority: args.priority,
    search: args.search,
    has_comments: args.has_comments,
    created_after: args.created_after,
    created_before: args.created_before,
    updated_after: args.updated_after,
    updated_before: args.updated_before,
  };
  if (args.module !== undefined) {
    query.module =
      args.module.trim().toLowerCase() === "none" ? "none" : await resolveModule(ctx, slug, projectId, args.module);
  }
  if (args.cycle !== undefined) {
    query.cycle =
      args.cycle.trim().toLowerCase() === "none" ? "none" : await resolveCycle(ctx, slug, projectId, args.cycle);
  }
  if (args.state !== undefined) {
    query.state = await resolveState(ctx, slug, projectId, args.state);
  }
  if (args.assignee !== undefined) {
    query.assignee =
      args.assignee.trim().toLowerCase() === "none" ? "none" : await resolveMember(ctx, slug, projectId, args.assignee);
  }
  if (args.label !== undefined) {
    const [labelId] = await resolveLabels(ctx, slug, projectId, [args.label]);
    query.label = labelId;
  }
  if (args.tag !== undefined) {
    const [tagId] = await resolveTags(ctx, slug, [args.tag]);
    query.tag = tagId;
  }
  if (args.parent !== undefined) {
    if (args.parent.trim().toLowerCase() === "none") {
      query.parent = "none";
    } else {
      const parentRef = await resolveWorkItemRef(ctx, slug, args.parent, projectId);
      if (parentRef.projectId !== projectId) throw new ToolInputError("Parent work item belongs to another project.");
      query.parent = parentRef.id;
    }
  }
  return query;
}

export const workItemTools = [
  defineTool({
    name: "search_work_items",
    title: "Search work items",
    description: "Full text search over work item names and keys (e.g. 'login bug' or 'WEB-12').",
    scope: "read",
    input: {
      query: z.string().min(1).max(200),
      project: project.optional().describe("Limit the search to one project"),
      limit: z.number().int().min(1).max(MAX_SEARCH_RESULTS).optional(),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = args.project ? await resolveProject(ctx, slug, args.project) : undefined;
      const data = await ctx.api.get<{ issues?: Record<string, unknown>[] }>(`/workspaces/${slug}/work-items/search/`, {
        search: args.query,
        limit: Math.min(args.limit ?? 10, MAX_SEARCH_RESULTS),
        project_id: projectId,
        workspace_search: projectId ? "false" : "true",
      });
      return (data?.issues ?? []).map((issue) => {
        const key = `${issue.project__identifier}-${issue.sequence_id}`;
        return { id: issue.id, key, name: issue.name, project_id: issue.project_id, url: workItemUrl(ctx, slug, key) };
      });
    },
  }),
  defineTool({
    name: "get_work_item",
    title: "Get work item",
    description:
      "Returns a work item with its description. Accepts a key like WEB-123 or a UUID + project. " +
      "Optionally includes comments (up to 100), tags, and logged time.",
    scope: "read",
    input: {
      work_item: workItemRef,
      project: project.optional(),
      include_comments: z.boolean().optional().describe("Include comments (up to 100, oldest first) with authors"),
      include_tags: z.boolean().optional(),
      include_time: z.boolean().optional().describe("Include total logged minutes"),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const resolved = await resolveWorkItem(ctx, slug, args.work_item, args.project);
      const result: Record<string, unknown> = {
        ...summarizeWorkItem(resolved.item, { withDescription: true }),
        ...(resolved.key ? { key: resolved.key } : {}),
      };
      const key = (result.key as string | undefined) ?? resolved.key;
      if (key) result.url = workItemUrl(ctx, slug, key);
      const base = `/workspaces/${slug}/projects/${resolved.projectId}/work-items/${resolved.id}`;
      if (args.include_comments) {
        const commentsData = await ctx.api.get(`${base}/comments/`, {
          per_page: MAX_PER_PAGE,
          order_by: "created_at",
          expand: "actor,mentions,attachments",
        });
        const page = paginated(commentsData, (comment) =>
          summarizeComment(comment, { workspaceSlug: slug, appBaseUrl: ctx.config.appBaseUrl })
        );
        result.comments = page.results;
        if (page.next_cursor) result.comments_next_cursor = page.next_cursor;
      }
      if (args.include_tags) {
        const tags = await ctx.api.get<{ tags?: Record<string, unknown>[] }>(`${base}/tags/`);
        result.tags = (tags?.tags ?? []).map((tag) => ({ id: tag.id, name: tag.name }));
      }
      if (args.include_time) {
        const logs = await ctx.api.get<{ total_minutes?: number }>(`${base}/worklogs/`);
        result.logged_minutes = logs?.total_minutes ?? 0;
      }
      return result;
    },
  }),
  defineTool({
    name: "list_work_items",
    title: "List work items",
    description:
      "Lists work items of a project, newest first by default, with cursor pagination, item keys (WEB-12), module_ids, cycle_id, and comment counts. " +
      "Supports server-side filtering by module, cycle, state, state_group, priority, assignee, label, tag, parent, search, has_comments, and dates, plus `all: true` to fetch up to 1,000 items in one call. For full-text search across projects, use search_work_items.",
    scope: "read",
    input: {
      project,
      ...filterFields,
      per_page: z.number().int().min(1).max(MAX_PER_PAGE).optional(),
      cursor: z.string().optional(),
      order_by: z
        .enum([
          "-created_at",
          "created_at",
          "-updated_at",
          "updated_at",
          "priority",
          "-priority",
          "sequence_id",
          "-sequence_id",
          "name",
          "-name",
          "start_date",
          "-start_date",
          "target_date",
          "-target_date",
          "deadline_at",
          "-deadline_at",
        ])
        .optional(),
      all: z
        .boolean()
        .optional()
        .describe("Set true to automatically collect up to 10 pages (1,000 matching items) in one call"),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectInfo = await resolveProjectInfo(ctx, slug, args.project, { needIdentifier: true });
      const resolvedFilters = await resolveFilterParams(ctx, slug, projectInfo.id, args);
      const path = `/workspaces/${slug}/projects/${projectInfo.id}/work-items/`;
      const mapItem = (item: Record<string, unknown>) => {
        const summary = summarizeWorkItem(item, { identifier: projectInfo.identifier });
        const url = workItemUrl(ctx, slug, summary.key as string | undefined);
        if (url) summary.url = url;
        return summary;
      };
      if (args.all) {
        return collectPages(
          (nextCursor) =>
            ctx.api.get(path, {
              ...pageQuery(args.per_page ?? MAX_PER_PAGE, nextCursor),
              order_by: args.order_by,
              ...resolvedFilters,
            }),
          mapItem,
          { initialCursor: args.cursor }
        );
      }
      const data = await ctx.api.get(path, {
        ...pageQuery(args.per_page, args.cursor),
        order_by: args.order_by,
        ...resolvedFilters,
      });
      return paginated(data, mapItem);
    },
  }),
  defineTool({
    name: "bulk_update_work_items",
    title: "Bulk update work items",
    description:
      "Updates up to 500 work items in a project in a single atomic call, targeted either by `work_items` (keys/UUIDs) or by `filter` (e.g. `{ module: 'Admin' }`). " +
      "Supports setting state, priority, dates/deadline, parent, replacing or incrementally adding/removing assignees, labels, workspace tags (needs tags:write), modules (needs modules:write), and cycle (needs cycles:write). " +
      "Always prefer this over calling update_work_item in a loop. Use dry_run: true first to preview matched items and expected_count to prevent unintended edits.",
    scope: "issues:write",
    input: {
      project,
      work_items: z
        .array(z.string())
        .min(1)
        .max(500)
        .optional()
        .describe("Explicit work item keys (WEB-12) or UUIDs. Provide either work_items or filter, not both."),
      filter: z
        .object(filterFields)
        .strict()
        .optional()
        .describe("Server-side selector (must have at least one field, e.g. { module: '...' }). Max 500 matches."),
      state: z.string().optional().describe("State id or name (see list_states)"),
      priority: priority.optional(),
      assignees: z
        .array(z.string())
        .max(20)
        .optional()
        .describe("Replace assignees (ids, 'me', or names/emails/usernames)"),
      add_assignees: z.array(z.string()).max(20).optional().describe("Add assignees without removing existing ones"),
      remove_assignees: z.array(z.string()).max(20).optional().describe("Remove specific assignees"),
      labels: z.array(z.string()).max(20).optional().describe("Replace labels (ids or names)"),
      add_labels: z.array(z.string()).max(20).optional().describe("Add labels without removing existing ones"),
      remove_labels: z.array(z.string()).max(20).optional().describe("Remove specific labels"),
      tags: z.array(z.string()).max(30).optional().describe("Replace workspace tags (requires tags:write)"),
      add_tags: z.array(z.string()).max(30).optional().describe("Add workspace tags (requires tags:write)"),
      remove_tags: z.array(z.string()).max(30).optional().describe("Remove workspace tags (requires tags:write)"),
      add_modules: z
        .array(z.string())
        .max(20)
        .optional()
        .describe("Add to modules by id or name (requires modules:write)"),
      remove_modules: z
        .array(z.string())
        .max(20)
        .optional()
        .describe("Remove from modules by id or name (requires modules:write)"),
      cycle: z
        .string()
        .nullable()
        .optional()
        .describe("Move to cycle (id/name) or null to remove (requires cycles:write)"),
      start_date: date.nullable().optional(),
      target_date: date.nullable().optional(),
      deadline_at: deadline.nullable().optional(),
      parent: z.string().nullable().optional().describe("Parent work item key (WEB-10), UUID, or null"),
      dry_run: z.boolean().optional().describe("When true, returns match count and preview without modifying anything"),
      expected_count: z
        .number()
        .int()
        .min(0)
        .max(500)
        .optional()
        .describe("Safety guard: aborts with 409 if the number of matched items differs from expected_count"),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const hasList = Boolean(args.work_items && args.work_items.length > 0);
      const hasFilter = Boolean(args.filter);
      if (hasList === hasFilter) {
        throw new ToolInputError("Provide exactly one of 'work_items' or 'filter'.");
      }
      if (args.assignees !== undefined && (args.add_assignees !== undefined || args.remove_assignees !== undefined)) {
        throw new ToolInputError("Cannot combine 'assignees' with 'add_assignees' or 'remove_assignees'.");
      }
      if (args.labels !== undefined && (args.add_labels !== undefined || args.remove_labels !== undefined)) {
        throw new ToolInputError("Cannot combine 'labels' with 'add_labels' or 'remove_labels'.");
      }
      if (args.tags !== undefined && (args.add_tags !== undefined || args.remove_tags !== undefined)) {
        throw new ToolInputError("Cannot combine 'tags' with 'add_tags' or 'remove_tags'.");
      }

      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);

      const updates: Record<string, unknown> = {};
      if (args.state !== undefined) updates.state = await resolveState(ctx, slug, projectId, args.state);
      if (args.priority !== undefined) updates.priority = args.priority;
      if (args.assignees !== undefined) updates.assignees = await resolveMembers(ctx, slug, projectId, args.assignees);
      if (args.add_assignees !== undefined) {
        updates.add_assignees = await resolveMembers(ctx, slug, projectId, args.add_assignees);
      }
      if (args.remove_assignees !== undefined) {
        updates.remove_assignees = await resolveMembers(ctx, slug, projectId, args.remove_assignees);
      }
      if (args.labels !== undefined) updates.labels = await resolveLabels(ctx, slug, projectId, args.labels);
      if (args.add_labels !== undefined)
        updates.add_labels = await resolveLabels(ctx, slug, projectId, args.add_labels);
      if (args.remove_labels !== undefined) {
        updates.remove_labels = await resolveLabels(ctx, slug, projectId, args.remove_labels);
      }
      if (args.tags !== undefined) {
        updates.tag_ids = args.tags.length ? await resolveTags(ctx, slug, args.tags) : [];
      }
      if (args.add_tags !== undefined) updates.add_tag_ids = await resolveTags(ctx, slug, args.add_tags);
      if (args.remove_tags !== undefined) updates.remove_tag_ids = await resolveTags(ctx, slug, args.remove_tags);
      if (args.add_modules !== undefined) {
        updates.add_module_ids = await Promise.all(args.add_modules.map((m) => resolveModule(ctx, slug, projectId, m)));
      }
      if (args.remove_modules !== undefined) {
        updates.remove_module_ids = await Promise.all(
          args.remove_modules.map((m) => resolveModule(ctx, slug, projectId, m))
        );
      }
      if (args.cycle !== undefined) {
        updates.cycle_id = args.cycle === null ? null : await resolveCycle(ctx, slug, projectId, args.cycle);
      }
      if (args.start_date !== undefined) updates.start_date = args.start_date;
      if (args.target_date !== undefined) updates.target_date = args.target_date;
      if (args.deadline_at !== undefined) updates.deadline_at = normalizeDeadline(args.deadline_at);
      if (args.parent !== undefined) {
        if (args.parent === null) {
          updates.parent = null;
        } else {
          const parentRef = await resolveWorkItemRef(ctx, slug, args.parent, projectId);
          if (parentRef.projectId !== projectId)
            throw new ToolInputError("Parent work item belongs to another project.");
          updates.parent = parentRef.id;
        }
      }

      if (Object.keys(updates).length === 0) {
        throw new ToolInputError("Provide at least one field to update.");
      }

      const body: Record<string, unknown> = {
        updates,
        ...(args.dry_run !== undefined ? { dry_run: args.dry_run } : {}),
        ...(args.expected_count !== undefined ? { expected_count: args.expected_count } : {}),
      };

      if (args.work_items) {
        body.issue_ids = await resolveWorkItemIds(ctx, slug, args.work_items, projectId);
      } else if (args.filter) {
        const resolvedFilter = await resolveFilterParams(ctx, slug, projectId, args.filter);
        const cleanedFilter: Record<string, unknown> = {};
        for (const [k, v] of Object.entries(resolvedFilter)) {
          if (v !== undefined && v !== "") cleanedFilter[k] = v;
        }
        if (Object.keys(cleanedFilter).length === 0) {
          throw new ToolInputError("filter must include at least one non-empty selector.");
        }
        body.filter = cleanedFilter;
      }

      return ctx.api.post(`/workspaces/${slug}/projects/${projectId}/work-items/bulk-update/`, body);
    },
  }),
  defineTool({
    name: "create_work_item",
    title: "Create work item",
    description: "Creates a work item in a project.",
    scope: "issues:write",
    input: { project, name: z.string().min(1).max(255), ...editableFields },
    annotations: WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const projectId = await resolveProject(ctx, slug, args.project);
      const payload = await buildPayload(ctx, slug, projectId, args);
      const created = await ctx.api.post<Record<string, unknown>>(
        `/workspaces/${slug}/projects/${projectId}/work-items/`,
        payload
      );
      return summarizeWorkItem(created ?? {});
    },
  }),
  defineTool({
    name: "update_work_item",
    title: "Update work item",
    description:
      "Updates fields of a work item (name, description, state, priority, assignees, labels, dates, deadline_at).",
    scope: "issues:write",
    input: {
      work_item: workItemRef,
      project: project.optional(),
      name: z.string().min(1).max(255).optional(),
      ...editableFields,
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const resolved = await resolveWorkItemRef(ctx, slug, args.work_item, args.project);
      const payload = await buildPayload(ctx, slug, resolved.projectId, args);
      if (Object.keys(payload).length === 0) throw new ToolInputError("Nothing to update.");
      const updated = await ctx.api.patch<Record<string, unknown>>(
        `/workspaces/${slug}/projects/${resolved.projectId}/work-items/${resolved.id}/`,
        payload
      );
      return summarizeWorkItem(updated ?? {});
    },
  }),
  defineTool({
    name: "set_deadline",
    title: "Set deadline",
    description: "Sets or clears (deadline_at: null) the deadline of a work item.",
    scope: "issues:write",
    input: { work_item: workItemRef, project: project.optional(), deadline_at: deadline.nullable() },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const resolved = await resolveWorkItemRef(ctx, slug, args.work_item, args.project);
      const updated = await ctx.api.patch<Record<string, unknown>>(
        `/workspaces/${slug}/projects/${resolved.projectId}/work-items/${resolved.id}/`,
        { deadline_at: normalizeDeadline(args.deadline_at) }
      );
      return { id: resolved.id, deadline_at: updated?.deadline_at ?? null, target_date: updated?.target_date ?? null };
    },
  }),
  defineTool({
    name: "delete_work_item",
    title: "Delete work item",
    description:
      "Deletes a work item. Irreversible from the agent's point of view: only use when the user explicitly asked. " +
      "Pass confirm: true.",
    scope: "issues:delete",
    input: { work_item: workItemRef, project: project.optional(), confirm: z.literal(true) },
    annotations: DESTRUCTIVE,
    run: async (args, ctx) => {
      const slug = resolveWorkspace(ctx, args.workspace_slug);
      const resolved = await resolveWorkItem(ctx, slug, args.work_item, args.project);
      await ctx.api.delete(`/workspaces/${slug}/projects/${resolved.projectId}/work-items/${resolved.id}/`);
      return { deleted: true, id: resolved.id, name: resolved.item.name };
    },
  }),
];
