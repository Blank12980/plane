import { describe, expect, it } from "vitest";

import { LookupCache, ToolInputError, type ToolContext } from "../src/context";
import { GizmoApiClient } from "../src/api-client";
import { loadConfig } from "../src/env";
import {
  clampPerPage,
  collectPages,
  invalidateLookup,
  paginated,
  parseDuration,
  resolveMember,
  resolveMembers,
  resolveModule,
  resolveProject,
  resolveState,
  resolveWorkspace,
  stripHtml,
  summarizeComment,
  summarizeWorkItem,
  textToHtml,
} from "../src/helpers";
import { mockApi, PROJECT_ID, STATE_ID, USER_ID, WS } from "./mock-api";

const ctx = (defaultWorkspaceSlug?: string, headerWorkspaceSlug?: string) =>
  ({ config: { ...loadConfig({}), defaultWorkspaceSlug }, headerWorkspaceSlug }) as unknown as ToolContext;

describe("parseDuration", () => {
  it.each([
    [90, 90],
    ["45", 45],
    ["45m", 45],
    ["1h", 60],
    ["1h30m", 90],
    ["1.5h", 90],
    ["1,5h", 90],
    ["1:30", 90],
    ["2h 15m", 135],
  ])("parses %s", (input, expected) => {
    expect(parseDuration(input)).toBe(expected);
  });

  it.each(["", "abc", "0", "25h", "-1", "1:60", 0, -1, 1441, 1.5, NaN, Infinity])("rejects %s", (input) => {
    expect(() => parseDuration(input)).toThrow(ToolInputError);
  });
});

describe("text helpers", () => {
  it("converts plain text to escaped HTML paragraphs", () => {
    expect(textToHtml("Hello <script>\nworld\n\nNext")).toBe("<p>Hello &lt;script&gt;<br />world</p><p>Next</p>");
  });
  it("keeps HTML as is", () => {
    expect(textToHtml("<p>ok</p>")).toBe("<p>ok</p>");
  });
  it("strips HTML", () => {
    expect(stripHtml("<p>a &amp; b</p><p>c</p>")).toBe("a & b\nc");
  });
  it("preserves mentions, links, images and lists when stripping HTML", () => {
    const uid = "11111111-1111-4111-8111-111111111111";
    const html =
      '<p><mention-component id="danila" entity_identifier="' +
      uid +
      '" entity_name="user_mention"></mention-component> check <a href="https://example.com/spec">the spec</a></p>' +
      '<ul><li>One</li><li>Two</li></ul><img src="https://cdn.example.com/a.png" alt="Shot" />';
    const text = stripHtml(html, { [uid]: { id: uid, display_name: "Danila" } });
    expect(text).toContain("@Danila check the spec (https://example.com/spec)");
    expect(text).toContain("- One\n- Two");
    expect(text).toContain("[image: Shot](https://cdn.example.com/a.png)");
  });
  it("converts markdown formatting while keeping plain text compatible", () => {
    expect(textToHtml("**Bold** and `code` and [doc](https://example.com)")).toBe(
      '<p><strong>Bold</strong> and <code>code</code> and <a href="https://example.com">doc</a></p>'
    );
    expect(textToHtml("- a\n- b")).toBe("<ul><li>a</li><li>b</li></ul>");
  });
  it("summarizes comments and work items with author, mentions, work item and key", () => {
    const comment = summarizeComment(
      {
        id: "c1",
        actor_detail: { id: "u1", display_name: "Danila", first_name: "Danila", last_name: "K", email: "d@x.ru" },
        issue_detail: { id: "i1", key: "MM-42", name: "Checkout", project_id: "p1" },
        comment_html:
          '<p><mention-component entity_identifier="22222222-2222-4222-8222-222222222222"></mention-component> done</p>',
        mentions: {
          "22222222-2222-4222-8222-222222222222": { id: "22222222-2222-4222-8222-222222222222", display_name: "Ivan" },
        },
        attachment_details: [{ id: "a1", name: "log.txt", asset_url: "https://cdn/log.txt" }],
        parent: null,
      },
      { workspaceSlug: "mesto", appBaseUrl: "https://pm.example.com" }
    );
    expect(comment).toMatchObject({
      id: "c1",
      actor: { id: "u1", display_name: "Danila" },
      work_item: { id: "i1", key: "MM-42", url: "https://pm.example.com/mesto/browse/MM-42/" },
      comment: "@Ivan done",
      attachments: [{ id: "a1", name: "log.txt" }],
    });

    const wi = summarizeWorkItem({
      id: "i1",
      sequence_id: 42,
      project: { id: "p1", identifier: "MM" },
      module_ids: ["m1"],
      cycle_id: "c1",
      comment_count: 3,
    });
    expect(wi).toMatchObject({
      id: "i1",
      project: "p1",
      key: "MM-42",
      module_ids: ["m1"],
      cycle_id: "c1",
      comment_count: 3,
    });
  });
});

describe("pagination", () => {
  function lookupContext(routes: Parameters<typeof mockApi>[0]) {
    const api = mockApi(routes);
    return {
      api,
      context: {
        config: loadConfig({}),
        api: new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "test", fetch: api.fetch }),
      },
    };
  }

  it("resolves projects and named resources on later pages", async () => {
    const { context } = lookupContext({
      [`GET /workspaces/${WS}/projects/`]: ({ query }) =>
        query.cursor
          ? { results: [{ id: PROJECT_ID, identifier: "WEB" }] }
          : { results: [], next_cursor: "next", next_page_results: true },
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/states/`]: ({ query }) =>
        query.cursor
          ? { results: [{ id: STATE_ID, name: "Done" }] }
          : { results: [], next_cursor: "next", next_page_results: true },
    });
    expect(await resolveProject(context, WS, "WEB")).toBe(PROJECT_ID);
    expect(await resolveState(context, WS, PROJECT_ID, "Done")).toBe(STATE_ID);
  });

  it("stops when the API repeats a pagination cursor", async () => {
    const { context, api } = lookupContext({
      [`GET /workspaces/${WS}/projects/`]: () => ({ results: [], next_cursor: "same", next_page_results: true }),
    });
    await expect(resolveProject(context, WS, "WEB")).rejects.toThrow("pagination limit");
    expect(api.calls).toHaveLength(2);
  });

  it("clamps page size", () => {
    expect(clampPerPage(undefined)).toBe(25);
    expect(clampPerPage(5000)).toBe(100);
  });
  it("exposes next_cursor only when there is a next page", () => {
    expect(paginated({ results: [1], next_page_results: true, next_cursor: "25:1:0" }).next_cursor).toBe("25:1:0");
    expect(paginated({ results: [1], next_page_results: false, next_cursor: "25:1:0" }).next_cursor).toBeNull();
  });
  it("collectPages gathers pages up to maxPages and stops on repeated cursors", async () => {
    const pages: Record<string, unknown> = {
      first: { results: [{ id: 1 }], next_cursor: "p2", next_page_results: true, total_results: 3 },
      p2: { results: [{ id: 2 }], next_cursor: "p3", next_page_results: true },
      p3: { results: [{ id: 3 }], next_cursor: "p3", next_page_results: true },
    };
    const collected = await collectPages(
      async (cursor) => pages[cursor ?? "first"],
      (item) => item.id,
      {
        maxPages: 5,
      }
    );
    expect(collected).toEqual({ results: [1, 2, 3], total_results: 3, next_cursor: null });
  });

  it("caches full lookup lists, invalidates cleanly, and detects ambiguous names", async () => {
    const modPath = `/workspaces/${WS}/projects/${PROJECT_ID}/modules/`;
    const dupMod = "77777777-7777-4777-8777-777777777777";
    let calls = 0;
    const api = mockApi({
      [`GET ${modPath}`]: () => {
        calls++;
        return {
          results: [
            { id: dupMod, name: "Admin" },
            { id: "88888888-8888-4888-8888-888888888888", name: "Billing" },
          ],
          next_page_results: false,
        };
      },
    });
    const context: ToolContext = {
      config: loadConfig({}),
      api: new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "test", fetch: api.fetch }),
      lookupCache: new LookupCache(),
    };
    expect(await resolveModule(context, WS, PROJECT_ID, "Admin")).toBe(dupMod);
    expect(await resolveModule(context, WS, PROJECT_ID, "Billing")).toBe("88888888-8888-4888-8888-888888888888");
    expect(calls).toBe(1);
    invalidateLookup(context, modPath);
    expect(await resolveModule(context, WS, PROJECT_ID, "Admin")).toBe(dupMod);
    expect(calls).toBe(2);

    const ambApi = mockApi({
      [`GET ${modPath}`]: () => ({
        results: [
          { id: dupMod, name: "Admin" },
          { id: "99999999-9999-4999-8999-999999999999", name: "admin" },
        ],
        next_page_results: false,
      }),
    });
    const ambCtx: ToolContext = {
      config: loadConfig({}),
      api: new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "test2", fetch: ambApi.fetch }),
      lookupCache: new LookupCache(),
    };
    await expect(resolveModule(ambCtx, WS, PROJECT_ID, "Admin")).rejects.toThrow("Multiple modules match");
  });

  it("resolves members by UUID, 'me', username, full name, display name, or email", async () => {
    const u2 = "66666666-6666-4666-8666-666666666666";
    const u3 = "77777777-7777-4777-8777-777777777777";
    const api = mockApi({
      "GET /users/me/": () => ({ id: USER_ID }),
      [`GET /workspaces/${WS}/projects/${PROJECT_ID}/members/`]: () => [
        {
          id: u2,
          username: "igor.nikolaev",
          first_name: "Игорь",
          last_name: "Николаев",
          display_name: "Игорь Н.",
          email: "igor@example.com",
        },
        {
          id: u3,
          username: "ivan.petrov",
          first_name: "Иван",
          last_name: "Петров",
          display_name: "Иван П.",
          email: "ivan@example.com",
        },
      ],
    });
    const context: ToolContext = {
      config: loadConfig({}),
      api: new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "test", fetch: api.fetch }),
      lookupCache: new LookupCache(),
    };
    expect(await resolveMember(context, WS, PROJECT_ID, "me")).toBe(USER_ID);
    expect(
      await resolveMembers(context, WS, PROJECT_ID, ["igor.nikolaev", "Игорь Николаев", "ivan@example.com"])
    ).toEqual([u2, u2, u3]);
    await expect(resolveMember(context, WS, PROJECT_ID, "@example.com")).rejects.toThrow("Multiple members match");
  });
});

describe("resolveWorkspace", () => {
  it("prefers argument, then header, then default", () => {
    expect(resolveWorkspace(ctx("def", "hdr"), "arg")).toBe("arg");
    expect(resolveWorkspace(ctx("def", "hdr"))).toBe("hdr");
    expect(resolveWorkspace(ctx("def"))).toBe("def");
  });
  it("fails without any workspace and on invalid slugs", () => {
    expect(() => resolveWorkspace(ctx())).toThrow(ToolInputError);
    expect(() => resolveWorkspace(ctx(), "../etc")).toThrow(ToolInputError);
  });
});

describe("loadConfig", () => {
  it.each([
    { PORT: "abc" },
    { PORT: "65536" },
    { API_TIMEOUT_MS: "0" },
    { API_TIMEOUT_MS: "NaN" },
    { API_BASE_URL: "file:///tmp/api" },
    { API_BASE_URL: "http://user:pass@api" },
    { APP_BASE_URL: "javascript:alert(1)" },
    { MCP_ALLOWED_ORIGINS: "https://app.test/path" },
  ])("rejects invalid configuration %o", (env) => {
    expect(() => loadConfig(env)).toThrow();
  });
  it("adds the app origin to allowed origins", () => {
    const config = loadConfig({ APP_BASE_URL: "https://pm.example.com/", MCP_ALLOWED_ORIGINS: "https://a.test" });
    expect(config.allowedOrigins).toEqual(["https://a.test", "https://pm.example.com"]);
    expect(config.apiBaseUrl).toBe("http://api:8000");
  });
});
