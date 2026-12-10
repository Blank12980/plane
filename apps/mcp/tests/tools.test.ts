import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { InMemoryTransport } from "@modelcontextprotocol/sdk/inMemory.js";
import { afterEach, describe, expect, it } from "vitest";

import { GizmoApiClient } from "../src/api-client";
import { loadConfig } from "../src/env";
import { allTools, createMcpServer, filterToolsForToken } from "../src/server";
import { ISSUE_ID, PROJECT_ID, STATE_ID, TAG_ID, USER_ID, WS, baseRoutes, issue, mockApi } from "./mock-api";

let activeClient: Client | undefined;

async function connect(routes: Parameters<typeof mockApi>[0] = {}, opts: { workspace?: string | null } = {}) {
  const api = mockApi({ ...baseRoutes, ...routes });
  const config = {
    ...loadConfig({ APP_BASE_URL: "https://pm.example.com" }),
    defaultWorkspaceSlug: opts.workspace === null ? undefined : (opts.workspace ?? WS),
  };
  const server = createMcpServer({
    api: new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "plane_api_test", fetch: api.fetch }),
    config,
  });
  const [clientTransport, serverTransport] = InMemoryTransport.createLinkedPair();
  await server.connect(serverTransport);
  const client = new Client({ name: "test", version: "1.0.0" });
  await client.connect(clientTransport);
  activeClient = client;
  return { client, api };
}

const call = async (c: Client, name: string, args: Record<string, unknown> = {}) => {
  const result = (await c.callTool({ name, arguments: args })) as {
    isError?: boolean;
    content: { type: string; text: string }[];
  };
  const text = result.content[0]?.text ?? "";
  let data: any = text;
  try {
    data = JSON.parse(text);
  } catch {
    // plain text error
  }
  return { isError: Boolean(result.isError), data, text };
};

const hasPropertyNames = (node: unknown): boolean => {
  if (!node || typeof node !== "object") return false;
  if (Array.isArray(node)) return node.some(hasPropertyNames);
  const record = node as Record<string, unknown>;
  if ("propertyNames" in record) return true;
  return Object.values(record).some(hasPropertyNames);
};

afterEach(async () => {
  await activeClient?.close();
  activeClient = undefined;
});

describe("tool catalogue", () => {
  it("exposes the planned tools with safety annotations", async () => {
    const { client } = await connect();
    const { tools } = await client.listTools();
    const names = tools.map((tool) => tool.name).toSorted();
    expect(names).toEqual(
      [
        "add_comment",
        "add_link",
        "add_work_items_to_cycle",
        "add_work_items_to_module",
        "admin_list_users",
        "admin_list_workspaces",
        "admin_manage_workspace",
        "admin_manage_workspace_members",
        "admin_update_user",
        "bulk_update_work_items",
        "create_cycle",
        "create_label",
        "create_module",
        "create_tag",
        "create_work_item",
        "create_workspace_webhook",
        "delete_work_item",
        "delete_worklog",
        "delete_workspace_webhook",
        "get_instance_settings",
        "get_mcp_settings",
        "get_my_notifications",
        "get_my_settings",
        "get_my_telegram",
        "get_project",
        "get_smtp_settings",
        "get_telegram_settings",
        "get_time_budget",
        "get_work_item",
        "get_workspace_settings",
        "list_activity",
        "list_comments",
        "list_cycle_work_items",
        "list_cycles",
        "list_intake",
        "list_labels",
        "list_members",
        "list_module_work_items",
        "list_modules",
        "list_projects",
        "list_states",
        "list_tags",
        "list_telegram_links",
        "list_work_items",
        "list_workspaces",
        "list_worklogs",
        "list_workspace_webhooks",
        "log_time",
        "manage_telegram_webhook",
        "remove_work_items_from_cycle",
        "remove_work_items_from_module",
        "remove_workspace_member",
        "search_comments",
        "search_work_items",
        "send_test_smtp_email",
        "set_deadline",
        "set_work_item_tags",
        "start_telegram_link",
        "test_my_telegram",
        "time_report",
        "transfer_cycle_work_items",
        "triage_intake",
        "unlink_my_telegram",
        "unlink_user_telegram",
        "update_comment",
        "update_instance_settings",
        "update_mcp_settings",
        "update_module",
        "update_my_notifications",
        "update_my_settings",
        "update_project_settings",
        "update_smtp_settings",
        "update_telegram_settings",
        "update_work_item",
        "update_worklog",
        "update_workspace_member_role",
        "update_workspace_settings",
        "verify_telegram_bot",
        "whoami",
      ].toSorted()
    );
    const byName = Object.fromEntries(tools.map((tool) => [tool.name, tool]));
    expect(byName.list_projects.annotations?.readOnlyHint).toBe(true);
    expect(byName.delete_work_item.annotations?.destructiveHint).toBe(true);
    expect(byName.delete_worklog.annotations?.destructiveHint).toBe(true);
    expect(byName.unlink_my_telegram.annotations?.destructiveHint).toBe(true);
    expect(byName.remove_workspace_member.annotations?.destructiveHint).toBe(true);
    expect(byName.unlink_user_telegram.annotations?.destructiveHint).toBe(true);
    expect(byName.create_work_item.annotations?.readOnlyHint).toBe(false);
    expect(byName.create_work_item.annotations?.destructiveHint).toBe(false);
    expect(byName.delete_work_item.description).toContain("issues:delete");
    expect(byName.update_my_notifications.description).toContain("user:settings");
    expect(byName.update_workspace_settings.description).toContain("workspace:admin");
    expect(byName.update_smtp_settings.description).toContain("instance:admin");
    // every tool accepts an explicit workspace and never emits propertyNames in JSON Schema
    for (const tool of tools) {
      expect(Object.keys(tool.inputSchema.properties ?? {})).toContain("workspace_slug");
      expect(hasPropertyNames(tool.inputSchema)).toBe(false);
    }
  });

  it("filters tools by token scopes, policy, and admin role", () => {
    const readOnly = filterToolsForToken(allTools, {
      source: "mcp",
      scopes: ["read"],
      workspace: WS,
      workspaces: [WS],
      admin_workspaces: [],
      is_instance_super_admin: false,
    }).map((t) => t.name);
    expect(readOnly).toContain("get_my_settings");
    expect(readOnly).toContain("list_module_work_items");
    expect(readOnly).not.toContain("update_my_settings");
    expect(readOnly).not.toContain("bulk_update_work_items");
    expect(readOnly).not.toContain("get_instance_settings");

    const assistant = filterToolsForToken(allTools, {
      source: "oauth",
      scopes: ["read", "issues:write", "comments:write", "worklogs:write", "user:settings"],
      workspace: null,
      workspaces: [WS],
      admin_workspaces: [],
      is_instance_super_admin: false,
      policy_allowed_scopes: ["read", "issues:write", "comments:write", "worklogs:write", "user:settings"],
    }).map((t) => t.name);
    expect(assistant).toContain("update_my_settings");
    expect(assistant).toContain("update_my_notifications");
    expect(assistant).toContain("bulk_update_work_items");
    expect(assistant).not.toContain("update_workspace_settings");
    expect(assistant).not.toContain("get_instance_settings");
    expect(assistant.indexOf("update_my_settings")).toBeLessThan(25);
    expect(assistant.indexOf("update_my_notifications")).toBeLessThan(25);
    expect(assistant.length).toBeLessThan(45);

    const wsAdmin = filterToolsForToken(allTools, {
      source: "mcp",
      scopes: ["read", "workspace:admin"],
      workspace: WS,
      workspaces: [WS],
      admin_workspaces: [WS],
      is_instance_super_admin: false,
    }).map((t) => t.name);
    expect(wsAdmin).toContain("update_workspace_settings");
    expect(wsAdmin).not.toContain("get_instance_settings");

    const nonAdminWithWsScope = filterToolsForToken(allTools, {
      source: "mcp",
      scopes: ["read", "workspace:admin"],
      workspace: WS,
      workspaces: [WS],
      admin_workspaces: [],
      is_instance_super_admin: false,
    }).map((t) => t.name);
    expect(nonAdminWithWsScope).not.toContain("update_workspace_settings");

    const boundSuper = filterToolsForToken(allTools, {
      source: "mcp",
      scopes: ["read", "instance:admin"],
      workspace: WS,
      workspaces: [WS],
      admin_workspaces: [WS],
      is_instance_super_admin: true,
    }).map((t) => t.name);
    expect(boundSuper).not.toContain("get_instance_settings");

    const unboundSuper = filterToolsForToken(allTools, {
      source: "mcp",
      scopes: ["read", "instance:admin"],
      workspace: null,
      workspaces: [WS],
      admin_workspaces: [WS],
      is_instance_super_admin: true,
    }).map((t) => t.name);
    expect(unboundSuper).toContain("get_instance_settings");

    const legacyUnscoped = filterToolsForToken(allTools, {
      source: "api",
      scopes: [],
      workspace: null,
      workspaces: [WS],
      admin_workspaces: [WS],
      is_instance_super_admin: true,
    }).map((t) => t.name);
    expect(legacyUnscoped).toContain("update_my_settings");
    expect(legacyUnscoped).toContain("update_workspace_settings");
    expect(legacyUnscoped).not.toContain("get_instance_settings");
  });

  it("exposes prompts and resource templates", async () => {
    const { client } = await connect();
    const { prompts } = await client.listPrompts();
    expect(prompts.map((p) => p.name).toSorted()).toEqual(
      ["daily_standup", "log_my_day", "plan_cycle", "summarize_work_item", "triage_inbox"].toSorted()
    );
    const { resourceTemplates } = await client.listResourceTemplates();
    expect(resourceTemplates.map((r) => r.uriTemplate)).toContain("gizmo://work-item/{key}");
    const prompt = await client.getPrompt({ name: "summarize_work_item", arguments: { work_item: "WEB-12" } });
    expect(JSON.stringify(prompt.messages)).toContain("WEB-12");
  });

  it("reads a work item resource", async () => {
    const { client } = await connect();
    const resource = await client.readResource({ uri: "gizmo://work-item/WEB-12" });
    const content = resource.contents[0] as { text: string };
    expect(JSON.parse(content.text)).toMatchObject({ key: "WEB-12", name: "Fix login" });
  });
});

describe("context tools", () => {
  it("whoami returns the token user and workspace", async () => {
    const { client } = await connect();
    const { data } = await call(client, "whoami");
    expect(data).toMatchObject({ user: { id: USER_ID, is_bot: true }, workspace_slug: WS });
  });

  it("errors clearly when no workspace is known", async () => {
    const { client } = await connect({}, { workspace: null });
    const result = await call(client, "list_projects");
    expect(result.isError).toBe(true);
    expect(result.text).toContain("workspace_slug");
  });

  it("list_projects clamps page size and returns the cursor", async () => {
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/`]: () => ({
        results: [{ id: PROJECT_ID, identifier: "WEB", name: "Web", secret_field: "x" }],
        next_page_results: true,
        next_cursor: "100:1:0",
        total_results: 150,
      }),
    });
    const { data } = await call(client, "list_projects", { per_page: 100 });
    expect(api.calls.at(-1)?.query.per_page).toBe("100");
    expect(data.next_cursor).toBe("100:1:0");
    expect(data.results[0]).toEqual({ id: PROJECT_ID, identifier: "WEB", name: "Web" });
  });

  it("rejects page sizes above the limit", async () => {
    const { client } = await connect();
    const result = await call(client, "list_projects", { per_page: 1000 });
    expect(result.isError).toBe(true);
  });
});

describe("work item tools", () => {
  it("get_work_item resolves a key and adds tags, time and link", async () => {
    const base = `/workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}`;
    const { client } = await connect({
      [`GET ${base}/tags/`]: () => ({ tag_ids: [TAG_ID], tags: [{ id: TAG_ID, name: "Backend" }] }),
      [`GET ${base}/worklogs/`]: () => ({ total_minutes: 95, results: [] }),
    });
    const { data } = await call(client, "get_work_item", {
      work_item: "web-12",
      include_tags: true,
      include_time: true,
    });
    expect(data).toMatchObject({
      id: ISSUE_ID,
      key: "WEB-12",
      description: "Steps to reproduce",
      tags: [{ id: TAG_ID, name: "Backend" }],
      logged_minutes: 95,
      url: "https://pm.example.com/acme/browse/WEB-12/",
    });
  });

  it("requires the project for UUID references", async () => {
    const { client } = await connect();
    const failed = await call(client, "get_work_item", { work_item: ISSUE_ID });
    expect(failed.isError).toBe(true);
    const ok = await call(client, "get_work_item", { work_item: ISSUE_ID, project: "WEB" });
    expect(ok.data.id).toBe(ISSUE_ID);
  });

  it("create_work_item resolves state by name and converts description and deadline", async () => {
    const { client, api } = await connect({
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/work-items/`]: (c) => ({
        status: 201,
        body: { ...issue, ...(c.body as object) },
      }),
    });
    const { data, isError } = await call(client, "create_work_item", {
      project: "WEB",
      name: "New task",
      description: "Line <1>",
      state: "in progress",
      priority: "urgent",
      deadline_at: "2026-10-20",
    });
    expect(isError).toBe(false);
    const post = api.calls.find((c) => c.method === "POST");
    expect(post?.body).toEqual({
      name: "New task",
      description_html: "<p>Line &lt;1&gt;</p>",
      state: STATE_ID,
      priority: "urgent",
      deadline_at: "2026-10-20T23:59:59Z",
    });
    expect(data.name).toBe("New task");
  });

  it("set_deadline can clear the deadline", async () => {
    const { client, api } = await connect({
      [`PATCH /workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}/`]: () => ({
        ...issue,
        deadline_at: null,
      }),
    });
    const { data } = await call(client, "set_deadline", { work_item: "WEB-12", deadline_at: null });
    expect(api.calls.at(-1)?.body).toEqual({ deadline_at: null });
    expect(data.deadline_at).toBeNull();
  });

  it("delete_work_item needs explicit confirmation", async () => {
    const { client, api } = await connect({
      [`DELETE /workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}/`]: () => ({ status: 204 }),
    });
    const refused = await call(client, "delete_work_item", { work_item: "WEB-12" });
    expect(refused.isError).toBe(true);
    expect(api.calls.some((c) => c.method === "DELETE")).toBe(false);

    const { data } = await call(client, "delete_work_item", { work_item: "WEB-12", confirm: true });
    expect(data).toMatchObject({ deleted: true, id: ISSUE_ID });
  });

  it("surfaces scope errors from the API as tool errors", async () => {
    const { client } = await connect({
      [`DELETE /workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}/`]: () => ({
        status: 403,
        body: { detail: "This API token is missing the 'issues:delete' scope." },
      }),
    });
    const result = await call(client, "delete_work_item", { work_item: "WEB-12", confirm: true });
    expect(result.isError).toBe(true);
    expect(result.text).toContain("issues:delete");
  });

  it("search_work_items maps results to keys and links", async () => {
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/work-items/search/`]: () => ({
        issues: [
          { id: ISSUE_ID, name: "Fix login", sequence_id: 12, project__identifier: "WEB", project_id: PROJECT_ID },
        ],
      }),
    });
    const { data } = await call(client, "search_work_items", { query: "login", limit: 50 });
    expect(api.calls.at(-1)?.query).toMatchObject({ search: "login", limit: "50", workspace_search: "true" });
    expect(data[0]).toMatchObject({ key: "WEB-12", url: "https://pm.example.com/acme/browse/WEB-12/" });
  });

  it("get_work_item can include comments and adds key even for UUID lookups", async () => {
    const base = `/workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}`;
    const { client } = await connect({
      [`GET ${base}/comments/`]: () => ({
        results: [
          {
            id: "c1",
            actor: { id: USER_ID, display_name: "Danila" },
            comment_html: "<p>Hello</p>",
            parent: null,
          },
        ],
        next_page_results: false,
      }),
    });
    const { data } = await call(client, "get_work_item", {
      work_item: ISSUE_ID,
      project: "WEB",
      include_comments: true,
    });
    expect(data).toMatchObject({
      id: ISSUE_ID,
      key: "WEB-12",
      url: "https://pm.example.com/acme/browse/WEB-12/",
      comments: [{ id: "c1", actor: { id: USER_ID, display_name: "Danila" }, comment: "Hello" }],
    });
  });

  it("list_work_items resolves module, cycle, tag, assignee='none', supports all:true, and caches project lookup", async () => {
    const MODULE_ID = "77777777-7777-4777-8777-777777777777";
    const CYCLE_ID = "88888888-8888-4888-8888-888888888888";
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/`]: () => ({
        results: [{ id: MODULE_ID, name: "Административная панель" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/cycles/`]: () => ({
        results: [{ id: CYCLE_ID, name: "Sprint 1" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/work-items/`]: ({ query }) =>
        query.cursor
          ? {
              results: [{ ...issue, id: "99999999-9999-4999-8999-999999999999", sequence_id: 13 }],
              next_page_results: false,
            }
          : {
              results: [{ ...issue, comment_count: 4, module_ids: [MODULE_ID], cycle_id: CYCLE_ID }],
              next_page_results: true,
              next_cursor: "p2",
              total_results: 2,
            },
    });
    const { data, isError } = await call(client, "list_work_items", {
      project: "WEB",
      module: "Административная панель",
      cycle: "Sprint 1",
      tag: "Backend",
      assignee: "none",
      has_comments: true,
      state_group: "started",
      all: true,
    });
    expect(isError).toBe(false);
    expect(data.results).toHaveLength(2);
    expect(data.results[0]).toMatchObject({
      id: ISSUE_ID,
      key: "WEB-12",
      comment_count: 4,
      module_ids: [MODULE_ID],
      cycle_id: CYCLE_ID,
      url: "https://pm.example.com/acme/browse/WEB-12/",
    });
    const listCall = api.calls.find((c) => c.path.endsWith("/work-items/"));
    expect(listCall?.query).toMatchObject({
      module: MODULE_ID,
      cycle: CYCLE_ID,
      tag: TAG_ID,
      assignee: "none",
      has_comments: "true",
      state_group: "started",
    });
    await call(client, "list_work_items", { project: "WEB" });
    expect(api.calls.filter((c) => c.path === `/workspaces/${WS}/projects/`)).toHaveLength(1);
  });

  it("bulk_update_work_items supports filter, dry_run, expected_count, and incremental/direct updates", async () => {
    const MODULE_ID = "77777777-7777-4777-8777-777777777777";
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/`]: () => ({
        results: [{ id: MODULE_ID, name: "Административная панель" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/members/`]: () => [
        { id: USER_ID, username: "igor.nikolaev", display_name: "Игорь Николаев", email: "igor@example.com" },
      ],
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/work-items/bulk-update/`]: ({ body }) => ({
        dry_run: Boolean((body as Record<string, unknown>).dry_run),
        matched_count: 77,
        updated_count: (body as Record<string, unknown>).dry_run ? undefined : 77,
      }),
    });

    const conflicting = await call(client, "bulk_update_work_items", {
      project: "WEB",
      work_items: ["WEB-12"],
      assignees: [USER_ID],
      add_assignees: [USER_ID],
    });
    expect(conflicting.isError).toBe(true);

    const dry = await call(client, "bulk_update_work_items", {
      project: "WEB",
      filter: { module: "Административная панель" },
      state: "In Progress",
      assignees: ["igor.nikolaev"],
      dry_run: true,
    });
    expect(dry.isError).toBe(false);
    expect(dry.data.matched_count).toBe(77);
    expect(api.calls.at(-1)?.body).toEqual({
      filter: { module: MODULE_ID },
      updates: { state: STATE_ID, assignees: [USER_ID] },
      dry_run: true,
    });

    const applied = await call(client, "bulk_update_work_items", {
      project: "WEB",
      filter: { module: "Административная панель" },
      state: "In Progress",
      add_assignees: ["Игорь Николаев"],
      expected_count: 77,
    });
    expect(applied.isError).toBe(false);
    expect(applied.data.updated_count).toBe(77);
    expect(api.calls.at(-1)?.body).toEqual({
      filter: { module: MODULE_ID },
      updates: { state: STATE_ID, add_assignees: [USER_ID] },
      expected_count: 77,
    });
  });
});

describe("comments, tags and time", () => {
  const base = `/workspaces/${WS}/projects/${PROJECT_ID}/work-items/${ISSUE_ID}`;

  it("add_comment sends HTML", async () => {
    const { client, api } = await connect({
      [`POST ${base}/comments/`]: (c) => ({ status: 201, body: { id: "c1", ...(c.body as object) } }),
    });
    const { data } = await call(client, "add_comment", { work_item: "WEB-12", comment: "Looks good" });
    expect(api.calls.at(-1)?.body).toEqual({ comment_html: "<p>Looks good</p>" });
    expect(data).toMatchObject({ id: "c1", comment: "Looks good" });
  });

  it("add_comment replies inside a thread when reply_to_comment_id is given", async () => {
    const parent = "66666666-6666-4666-8666-666666666666";
    const { client, api } = await connect({
      [`POST ${base}/comments/`]: (c) => ({ status: 201, body: { id: "c2", ...(c.body as object) } }),
    });
    const { data } = await call(client, "add_comment", {
      work_item: "WEB-12",
      comment: "Done",
      reply_to_comment_id: parent,
    });
    expect(api.calls.at(-1)?.body).toEqual({ comment_html: "<p>Done</p>", parent });
    expect(data).toMatchObject({ id: "c2", reply_to_comment_id: parent, comment: "Done" });
  });

  it("list_comments exposes the thread of every comment", async () => {
    const { client, api } = await connect({
      [`GET ${base}/comments/`]: () => ({
        results: [
          { id: "c1", comment_html: "<p>Root</p>", parent: null, actor: { id: USER_ID, display_name: "Danila" } },
          { id: "c2", comment_html: "<p>Reply</p>", parent: "c1", actor: { id: USER_ID, display_name: "Danila" } },
        ],
      }),
    });
    const { data } = await call(client, "list_comments", { work_item: "WEB-12" });
    expect(data.results.map((item: any) => [item.id, item.reply_to_comment_id])).toEqual([
      ["c1", null],
      ["c2", "c1"],
    ]);
    expect(data.results[0].actor).toMatchObject({ id: USER_ID, display_name: "Danila" });
    expect(api.calls.at(-1)?.query.expand).toBe("actor,mentions,attachments");
  });

  it("list_comments skips extra work item fetch when UUID + project UUID are given and supports all:true", async () => {
    const { client, api } = await connect({
      [`GET ${base}/comments/`]: ({ query }) =>
        query.cursor
          ? { results: [{ id: "c2", comment_html: "<p>Second</p>", parent: null }], next_page_results: false }
          : {
              results: [{ id: "c1", comment_html: "<p>First</p>", parent: null }],
              next_page_results: true,
              next_cursor: "next",
            },
    });
    const { data } = await call(client, "list_comments", {
      work_item: ISSUE_ID,
      project: PROJECT_ID,
      all: true,
    });
    expect(data.results.map((c: any) => c.id)).toEqual(["c1", "c2"]);
    expect(api.calls.map((c) => c.path)).toEqual([`${base}/comments/`, `${base}/comments/`]);
  });

  it("search_comments queries project or workspace comments in one call", async () => {
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/comments/`]: () => ({
        results: [
          {
            id: "c10",
            actor_detail: { id: USER_ID, display_name: "Danila", email: "d@example.com" },
            issue_detail: { id: ISSUE_ID, key: "WEB-12", name: "Fix login", project_id: PROJECT_ID },
            comment_html: "<p>Checked</p>",
            parent: null,
          },
        ],
        next_page_results: false,
        total_results: 1,
      }),
      [`GET /workspaces/${WS}/comments/`]: () => ({
        results: [],
        next_page_results: false,
        total_results: 0,
      }),
    });
    const { data, isError } = await call(client, "search_comments", {
      project: "WEB",
      author: "Danila",
      query: "Checked",
      work_items: ["WEB-12"],
    });
    expect(isError).toBe(false);
    expect(api.calls.at(-1)?.query).toMatchObject({
      author: "Danila",
      search: "Checked",
      issue_ids: ISSUE_ID,
      order_by: "-created_at",
    });
    expect(data.results[0]).toMatchObject({
      id: "c10",
      actor: { id: USER_ID, display_name: "Danila" },
      work_item: { id: ISSUE_ID, key: "WEB-12", url: "https://pm.example.com/acme/browse/WEB-12/" },
      comment: "Checked",
    });

    await call(client, "search_comments", { author: "Danila" });
    expect(api.calls.at(-1)?.path).toBe(`/workspaces/${WS}/comments/`);
  });

  it("set_work_item_tags resolves names", async () => {
    const { client, api } = await connect({
      [`PUT ${base}/tags/`]: (c) => ({ tag_ids: (c.body as any).tag_ids, tags: [{ id: TAG_ID, name: "Backend" }] }),
    });
    const { data } = await call(client, "set_work_item_tags", { work_item: "WEB-12", tags: ["backend"] });
    expect(api.calls.at(-1)?.body).toEqual({ tag_ids: [TAG_ID] });
    expect(data.tags).toEqual([{ id: TAG_ID, name: "Backend", color: undefined }]);
  });

  it("set_work_item_tags reports unknown tags without calling PUT", async () => {
    const { client, api } = await connect();
    const result = await call(client, "set_work_item_tags", { work_item: "WEB-12", tags: ["nope"] });
    expect(result.isError).toBe(true);
    expect(result.text).toContain("list_tags");
    expect(api.calls.some((c) => c.method === "PUT")).toBe(false);
  });

  it("log_time parses durations", async () => {
    const { client, api } = await connect({
      [`POST ${base}/worklogs/`]: (c) => ({ status: 201, body: { id: "w1", ...(c.body as object) } }),
    });
    const { data } = await call(client, "log_time", {
      work_item: "WEB-12",
      duration: "1h30m",
      description: "review",
      logged_on: "2026-10-08",
    });
    expect(api.calls.at(-1)?.body).toEqual({ duration_minutes: 90, description: "review", logged_on: "2026-10-08" });
    expect(data.duration_minutes).toBe(90);
  });

  it("log_time rejects invalid durations before calling the API", async () => {
    const { client, api } = await connect();
    const result = await call(client, "log_time", { work_item: "WEB-12", duration: "forever" });
    expect(result.isError).toBe(true);
    expect(api.calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("time_report passes filters", async () => {
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/time-report/`]: () => ({ total_minutes: 30, results: [] }),
    });
    await call(client, "time_report", { project: "WEB", user: "me", group_by: "day", date_from: "2026-10-01" });
    expect(api.calls.at(-1)?.query).toEqual({
      project_id: PROJECT_ID,
      user_id: "me",
      group_by: "day",
      date_from: "2026-10-01",
    });
  });
});

describe("planning tools", () => {
  it("add_work_items_to_cycle resolves keys and cycle names", async () => {
    const cycleId = "66666666-6666-4666-8666-666666666666";
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/cycles/`]: () => ({
        results: [{ id: cycleId, name: "Sprint 5" }],
      }),
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/cycles/${cycleId}/cycle-issues/`]: () => ({
        status: 201,
        body: [],
      }),
    });
    const { data } = await call(client, "add_work_items_to_cycle", {
      project: "WEB",
      cycle: "Sprint 5",
      work_items: ["WEB-12"],
    });
    expect(api.calls.at(-1)?.body).toEqual({ issues: [ISSUE_ID] });
    expect(data.added).toEqual([ISSUE_ID]);
  });

  it("triage_intake maps actions to statuses", async () => {
    const { client, api } = await connect({
      [`PATCH /workspaces/${WS}/projects/${PROJECT_ID}/intake-issues/${ISSUE_ID}/`]: (c) => ({ body: c.body }),
    });
    const snoozeWithoutDate = await call(client, "triage_intake", {
      project: "WEB",
      work_item: ISSUE_ID,
      action: "snooze",
    });
    expect(snoozeWithoutDate.isError).toBe(true);
    const { data } = await call(client, "triage_intake", { project: "WEB", work_item: ISSUE_ID, action: "accept" });
    expect(api.calls.at(-1)?.body).toEqual({ status: 1 });
    expect(data.status).toBe(1);
  });

  it("supports module and cycle listing, creation, update, and bulk removal", async () => {
    const MODULE_ID = "77777777-7777-4777-8777-777777777777";
    const CYCLE_ID = "88888888-8888-4888-8888-888888888888";
    const { client, api } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/`]: () => ({
        results: [{ id: MODULE_ID, name: "Административная панель" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/cycles/`]: () => ({
        results: [{ id: CYCLE_ID, name: "Sprint 5" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/${MODULE_ID}/module-issues/`]: ({ query }) =>
        query.cursor
          ? {
              results: [{ ...issue, id: "99999999-9999-4999-8999-999999999999", sequence_id: 13 }],
              next_page_results: false,
            }
          : { results: [issue], next_page_results: true, next_cursor: "p2" },
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/cycles/${CYCLE_ID}/cycle-issues/`]: () => ({
        results: [issue],
        next_page_results: false,
      }),
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/modules/`]: ({ body }) => ({
        status: 201,
        body: { id: MODULE_ID, ...(body as object) },
      }),
      [`PATCH /workspaces/${WS}/projects/${PROJECT_ID}/modules/${MODULE_ID}/`]: ({ body }) => ({
        status: 200,
        body: { id: MODULE_ID, ...(body as object) },
      }),
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/modules/${MODULE_ID}/module-issues/bulk-remove/`]: () => ({
        module_id: MODULE_ID,
        removed_ids: [ISSUE_ID],
        removed_count: 1,
      }),
      [`POST /workspaces/${WS}/projects/${PROJECT_ID}/cycles/${CYCLE_ID}/cycle-issues/bulk-remove/`]: () => ({
        cycle_id: CYCLE_ID,
        removed_ids: [ISSUE_ID],
        removed_count: 1,
      }),
    });

    const modItems = await call(client, "list_module_work_items", {
      project: "WEB",
      module: "Административная панель",
      all: true,
    });
    expect(modItems.isError).toBe(false);
    expect(modItems.data.module_id).toBe(MODULE_ID);
    expect(modItems.data.results).toHaveLength(2);
    expect(modItems.data.results[0].key).toBe("WEB-12");

    const cycItems = await call(client, "list_cycle_work_items", { project: "WEB", cycle: "Sprint 5" });
    expect(cycItems.isError).toBe(false);
    expect(cycItems.data.cycle_id).toBe(CYCLE_ID);
    expect(cycItems.data.results).toHaveLength(1);

    const createdMod = await call(client, "create_module", { project: "WEB", name: "Billing", lead: "me" });
    expect(createdMod.isError).toBe(false);
    expect(api.calls.at(-1)?.body).toMatchObject({ name: "Billing", lead: USER_ID });

    const updatedMod = await call(client, "update_module", {
      project: "WEB",
      module: "Административная панель",
      status: "in-progress",
    });
    expect(updatedMod.isError).toBe(false);
    expect(api.calls.at(-1)?.body).toEqual({ status: "in-progress" });

    const removedMod = await call(client, "remove_work_items_from_module", {
      project: "WEB",
      module: "Административная панель",
      work_items: ["WEB-12"],
    });
    expect(removedMod.isError).toBe(false);
    expect(removedMod.data.removed_count).toBe(1);

    const removedCyc = await call(client, "remove_work_items_from_cycle", {
      project: "WEB",
      cycle: "Sprint 5",
      work_items: ["WEB-12"],
    });
    expect(removedCyc.isError).toBe(false);
    expect(removedCyc.data.removed_count).toBe(1);
  });
});

describe("monthly hours limits", () => {
  const MODULE_ID = "77777777-7777-4777-8777-777777777777";

  it("get_time_budget reports the project limit and what counts towards it", async () => {
    const { client } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/time-budget/`]: () => ({
        month: "2026-10-01",
        limit_minutes: 600,
        count_module_tasks: true,
        count_other_tasks: false,
        include_subtasks: true,
        total_minutes: 450,
        module_minutes: 450,
        other_minutes: 90,
        reached: false,
      }),
    });
    const { data } = await call(client, "get_time_budget", { project: "WEB" });
    expect(data).toMatchObject({
      scope: "project",
      month: "2026-10",
      limit_hours: 10,
      used_hours: 7.5,
      remaining_hours: 2.5,
      reached: false,
      counts_module_tasks: true,
      counts_other_tasks: false,
      module_hours: 7.5,
      other_hours: 1.5,
    });
  });

  it("get_time_budget reads a module by name and handles a missing limit", async () => {
    const { client } = await connect({
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/`]: () => ({
        results: [{ id: MODULE_ID, name: "Billing" }],
      }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/modules/${MODULE_ID}/time-budget/`]: () => ({
        month: "2026-10-01",
        limit_minutes: null,
        include_subtasks: true,
        total_minutes: 90,
        reached: false,
      }),
    });
    const { data } = await call(client, "get_time_budget", { project: "WEB", module: "Billing" });
    expect(data).toMatchObject({ scope: "module", limit_hours: null, remaining_hours: null, used_hours: 1.5 });
    expect(data.counts_module_tasks).toBeUndefined();
  });
});

describe("tokens for several workspaces", () => {
  it("list_workspaces tells the agent which workspaces it can use", async () => {
    const { client } = await connect(
      {
        "GET /users/me/workspaces/": () => [
          { slug: "acme", name: "Acme", extra: 1 },
          { slug: "beta", name: "Beta" },
        ],
      },
      { workspace: null }
    );
    const { data } = await call(client, "list_workspaces");
    expect(data).toEqual([
      { slug: "acme", name: "Acme" },
      { slug: "beta", name: "Beta" },
    ]);
  });

  it("without a workspace the error points to list_workspaces", async () => {
    const { client } = await connect({}, { workspace: null });
    const result = await call(client, "list_projects");
    expect(result.isError).toBe(true);
    expect(result.text).toContain("list_workspaces");
  });
});

describe("user settings, workspace admin, and instance superadmin tools", () => {
  it("reads and updates profile settings, notifications, and Telegram linking", async () => {
    const { client, api } = await connect({
      "GET /users/me/settings/": () => ({
        id: USER_ID,
        username: "agent",
        display_name: "Agent",
        user_timezone: "UTC",
        language: "ru",
      }),
      "PATCH /users/me/settings/": ({ body }) => ({
        id: USER_ID,
        ...(body as Record<string, unknown>),
      }),
      "GET /users/me/notification-preferences/": () => ({
        email_enabled: true,
        telegram_enabled: false,
      }),
      "GET /users/me/notification-scopes/": () => ({
        workspaces: [{ id: "11111111-1111-4111-8111-111111111111", slug: WS, name: "Acme" }],
        projects: [],
      }),
      "PATCH /users/me/notification-preferences/": ({ body }) => ({
        email_enabled: true,
        telegram_enabled: true,
        echo: body,
      }),
      "POST /users/me/telegram/link/": () => ({
        deep_link: "https://t.me/gizmo_bot?start=abc123",
        command: "/start abc123",
        bot_username: "gizmo_bot",
      }),
      "DELETE /users/me/telegram/": () => ({ unlinked: true }),
    });

    const mySettings = await call(client, "get_my_settings");
    expect(mySettings.isError).toBe(false);
    expect(mySettings.data.username).toBe("agent");

    const updatedSettings = await call(client, "update_my_settings", {
      display_name: "Иван Иванов",
      user_timezone: "Europe/Moscow",
      theme: { theme: "dark", primary: "#3f76ff", sidebarBackground: "#111111", palette: "ocean", darkPalette: true },
    });
    expect(updatedSettings.isError).toBe(false);
    expect(updatedSettings.data.theme).toMatchObject({ sidebarBackground: "#111111", palette: "ocean" });

    const prefs = await call(client, "get_my_notifications", { include_scopes: true });
    expect(prefs.isError).toBe(false);
    expect(prefs.data.available_scopes.workspaces).toHaveLength(1);

    const badOverrideKey = await call(client, "update_my_notifications", {
      email_preferences: {
        workspace_overrides: {
          "not-a-uuid": { enabled: false },
        },
      },
    });
    expect(badOverrideKey.isError).toBe(true);
    expect(badOverrideKey.text).toContain("Invalid UUID key");

    const updated = await call(client, "update_my_notifications", {
      telegram_enabled: true,
      telegram_preferences: {
        events: { mention: true, property_change: false },
        delivery_mode: "immediate",
        quiet_hours: { enabled: true, start: "22:00", end: "08:00", mute: true },
        workspace_overrides: {
          "11111111-1111-4111-8111-111111111111": { enabled: true },
        },
      },
    });
    expect(updated.isError).toBe(false);
    expect(api.calls.at(-1)?.path).toBe("/users/me/notification-preferences/");

    const link = await call(client, "start_telegram_link");
    expect(link.isError).toBe(false);
    expect(link.data.deep_link).toContain("t.me/gizmo_bot");

    const unlinked = await call(client, "unlink_my_telegram", { confirm: true });
    expect(unlinked.isError).toBe(false);
    expect(unlinked.data.unlinked).toBe(true);
  });

  it("updates workspace settings and enforces confirmation on destructive workspace actions", async () => {
    const membershipId = "22222222-2222-4222-8222-222222222222";
    const { client, api } = await connect({
      [`PATCH /workspaces/${WS}/settings/`]: ({ body }) => ({ slug: WS, ...(body as Record<string, unknown>) }),
      [`DELETE /workspaces/${WS}/members/${membershipId}/`]: () => undefined,
    });

    const updated = await call(client, "update_workspace_settings", { name: "Acme Corp", timezone: "Europe/Moscow" });
    expect(updated.isError).toBe(false);
    expect(updated.data).toMatchObject({ slug: WS, name: "Acme Corp", timezone: "Europe/Moscow" });

    const removed = await call(client, "remove_workspace_member", { membership_id: membershipId, confirm: true });
    expect(removed.isError).toBe(false);
    expect(api.calls.at(-1)?.method).toBe("DELETE");
  });

  it("manages instance settings and guards destructive superadmin operations", async () => {
    const wsId = "33333333-3333-4333-8333-333333333333";
    const { client } = await connect({
      "GET /instance/smtp/": () => ({ active: true, smtp: { has_password: true, email_host: "smtp.example.com" } }),
      "PATCH /instance/smtp/": ({ body }) => ({ ok: true, received: body }),
      "PATCH /instance/mcp/": ({ body }) => ({ settings: body }),
      "DELETE /instance/workspaces/33333333-3333-4333-8333-333333333333/": () => undefined,
    });

    const smtp = await call(client, "get_smtp_settings");
    expect(smtp.isError).toBe(false);
    expect(smtp.data.smtp.has_password).toBe(true);

    // Disabling MCP without explicit confirmation must fail client-side before calling API
    const blockedDisable = await call(client, "update_mcp_settings", { enabled: false });
    expect(blockedDisable.isError).toBe(true);
    expect(blockedDisable.text).toContain("confirm_disable_mcp");

    const allowedDisable = await call(client, "update_mcp_settings", { enabled: false, confirm_disable_mcp: true });
    expect(allowedDisable.isError).toBe(false);

    // Deleting a workspace without confirm: true must fail
    const blockedWsDelete = await call(client, "admin_manage_workspace", { action: "delete", workspace_id: wsId });
    expect(blockedWsDelete.isError).toBe(true);

    const deletedWs = await call(client, "admin_manage_workspace", {
      action: "delete",
      workspace_id: wsId,
      confirm: true,
    });
    expect(deletedWs.isError).toBe(false);
    expect(deletedWs.data.deleted).toBe(true);
  });

  it("forwards Telegram Bot API proxy settings in superadmin Telegram tools", async () => {
    const { client, api } = await connect({
      "PATCH /instance/telegram/": ({ body }) => ({ settings: body }),
      "POST /instance/telegram/verify/": ({ body }) => ({ ok: true, proxy_used: true, echo: body }),
    });

    const updated = await call(client, "update_telegram_settings", {
      proxy_url: "socks5h://u:p@127.0.0.1:1080",
      clear_proxy_url: false,
    });
    expect(updated.isError).toBe(false);
    expect(api.calls.at(-1)).toMatchObject({
      method: "PATCH",
      path: "/instance/telegram/",
      body: { proxy_url: "socks5h://u:p@127.0.0.1:1080", clear_proxy_url: false },
    });

    const verified = await call(client, "verify_telegram_bot", {
      proxy_url: "https://proxy.example.com:8443",
    });
    expect(verified.isError).toBe(false);
    expect(verified.data.proxy_used).toBe(true);
    expect(api.calls.at(-1)).toMatchObject({
      method: "POST",
      path: "/instance/telegram/verify/",
      body: { proxy_url: "https://proxy.example.com:8443" },
    });
  });
});
