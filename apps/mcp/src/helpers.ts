import type { QueryValue } from "./api-client";
import { LookupCache, ToolInputError, type ToolContext } from "./context";

export const MAX_PER_PAGE = 100;
export const DEFAULT_PER_PAGE = 25;
export const MAX_SEARCH_RESULTS = 50;
export const MAX_AUTO_PAGES = 10;
const MAX_LOOKUP_PAGES = 20;
const MAX_DESCRIPTION_CHARS = 4000;
const RESOLVE_CONCURRENCY = 5;

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const WORK_ITEM_KEY_RE = /^([A-Za-z0-9]{1,12})-(\d+)$/;

export const isUuid = (value: string) => UUID_RE.test(value.trim());

type Json = Record<string, unknown>;

const fallbackCaches = new WeakMap<object, LookupCache>();

function getCache(ctx: ToolContext): LookupCache {
  if (ctx.lookupCache) return ctx.lookupCache;
  let cache = fallbackCaches.get(ctx.config);
  if (!cache) {
    cache = new LookupCache();
    fallbackCaches.set(ctx.config, cache);
  }
  return cache;
}

const cacheKey = (ctx: ToolContext, ...parts: string[]) => `${ctx.api.tokenKey}:${parts.join(":")}`;

export function resolveWorkspace(ctx: ToolContext, explicit?: string): string {
  const slug = explicit?.trim() || ctx.headerWorkspaceSlug?.trim() || ctx.config.defaultWorkspaceSlug;
  if (!slug) {
    throw new ToolInputError(
      "No workspace given. Pass workspace_slug, send the X-Workspace-Slug header or set DEFAULT_WORKSPACE_SLUG. Call list_workspaces to see which workspaces this token can use."
    );
  }
  if (!/^[a-z0-9_-]+$/i.test(slug)) throw new ToolInputError(`Invalid workspace slug: ${slug}`);
  return slug;
}

export function clampPerPage(perPage?: number): number {
  if (!perPage || perPage < 1) return DEFAULT_PER_PAGE;
  return Math.min(Math.floor(perPage), MAX_PER_PAGE);
}

export function pageQuery(perPage?: number, cursor?: string): Record<string, QueryValue> {
  return { per_page: clampPerPage(perPage), cursor };
}

/** Normalises the API's cursor pagination envelope (or a plain list) into a compact shape. */
export function paginated<T>(data: unknown, map: (item: Json) => T = (item) => item as T) {
  if (Array.isArray(data)) return { results: data.map((item) => map(item as Json)), next_cursor: null };
  const envelope = (data ?? {}) as Json;
  const results = Array.isArray(envelope.results) ? (envelope.results as Json[]) : [];
  return {
    results: results.map(map),
    total_results: envelope.total_results ?? envelope.total_count,
    next_cursor: envelope.next_page_results ? envelope.next_cursor : null,
  };
}

/** Collects up to `maxPages` cursor pages when a tool is asked to return everything (`all: true`). */
export async function collectPages<T>(
  fetchPage: (cursor?: string) => Promise<unknown>,
  map: (item: Json) => T,
  { initialCursor, maxPages = MAX_AUTO_PAGES }: { initialCursor?: string; maxPages?: number } = {}
) {
  const results: T[] = [];
  const seen = new Set<string>();
  let cursor = initialCursor;
  let totalResults: unknown;
  let nextCursor: unknown = null;

  for (let page = 0; page < maxPages; page++) {
    // eslint-disable-next-line no-await-in-loop
    const raw = await fetchPage(cursor);
    const parsed = paginated(raw, map);
    results.push(...parsed.results);
    if (totalResults === undefined && parsed.total_results !== undefined) totalResults = parsed.total_results;
    nextCursor = parsed.next_cursor;
    if (!nextCursor) break;
    const cursorStr = String(nextCursor);
    if (seen.has(cursorStr)) {
      nextCursor = null;
      break;
    }
    seen.add(cursorStr);
    cursor = cursorStr;
  }

  return {
    results,
    ...(totalResults !== undefined ? { total_results: totalResults } : {}),
    next_cursor: nextCursor ?? null,
  };
}

export function listOf(data: unknown): Json[] {
  if (Array.isArray(data)) return data as Json[];
  const envelope = (data ?? {}) as Json;
  return Array.isArray(envelope.results) ? (envelope.results as Json[]) : [];
}

function decodeHtmlEntities(text: string): string {
  return text
    .replace(/&nbsp;/gi, " ")
    .replace(/&lt;/gi, "<")
    .replace(/&gt;/gi, ">")
    .replace(/&quot;/gi, '"')
    .replace(/&#(?:39|x27);/gi, "'")
    .replace(/&#(\d+);/g, (_m, dec) => String.fromCodePoint(Number(dec)))
    .replace(/&#x([0-9a-f]+);/gi, (_m, hex) => String.fromCodePoint(parseInt(hex, 16)))
    .replace(/&amp;/gi, "&");
}

function readAttr(attrs: string, name: string): string | undefined {
  const match = attrs.match(new RegExp(`\\b${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)')`, "i"));
  return match ? decodeHtmlEntities(match[1] ?? match[2] ?? "") : undefined;
}

function formatMentionName(user: Json | undefined, fallbackId?: string): string {
  if (user) {
    const display =
      (typeof user.display_name === "string" && user.display_name.trim()) ||
      [user.first_name, user.last_name]
        .filter((v) => typeof v === "string" && v.trim())
        .join(" ")
        .trim() ||
      (typeof user.email === "string" && user.email.trim());
    if (display) return `@${display}`;
  }
  return fallbackId ? `@${fallbackId}` : "@user";
}

export function stripHtml(html: unknown, mentions?: Record<string, Json>): string {
  if (typeof html !== "string") return "";
  let text = html;

  // Replace editor mention custom elements before stripping tags so @mentions are preserved.
  text = text.replace(/<mention-component\b([^>]*)(?:\/>|>\s*<\/mention-component>)/gi, (_m, attrs: string) => {
    const entityId = readAttr(attrs, "entity_identifier")?.toLowerCase();
    const fallbackLabel = readAttr(attrs, "id");
    const resolved = entityId ? (mentions?.[entityId] ?? mentions?.[entityId.toUpperCase()]) : undefined;
    return formatMentionName(resolved, fallbackLabel ?? entityId);
  });

  // Preserve image URLs / alt text and link targets when meaningful.
  text = text.replace(/<img\b([^>]*)\/?>/gi, (_m, attrs: string) => {
    const src = readAttr(attrs, "src");
    const alt = readAttr(attrs, "alt");
    if (alt && src) return `[image: ${alt}](${src})`;
    if (src) return `[image](${src})`;
    return alt ? `[image: ${alt}]` : "[image]";
  });

  text = text.replace(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi, (_m, attrs: string, inner: string) => {
    const href = readAttr(attrs, "href");
    const label = decodeHtmlEntities(inner.replace(/<[^>]+>/g, "")).trim();
    if (!href) return label;
    if (!label) return href;
    if (label === href || href.includes(label)) return label;
    return `${label} (${href})`;
  });

  text = text
    .replace(
      /<pre\b[^>]*>\s*<code\b[^>]*>([\s\S]*?)<\/code>\s*<\/pre>/gi,
      (_m, code: string) => `\n\`\`\`\n${code}\n\`\`\`\n`
    )
    .replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, (_m, code: string) => `\`${code}\``)
    .replace(/<li\b[^>]*>/gi, "\n- ")
    .replace(/<\/li>/gi, "")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|ul|ol|h[1-6]|blockquote|tr)>/gi, "\n")
    .replace(/<[^>]+>/g, "");

  return decodeHtmlEntities(text)
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

const escapeHtml = (text: string) =>
  text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function renderInlineMarkdown(escapedLine: string): string {
  let tokenPrefix = "@@GIZMO_CODE";
  while (escapedLine.includes(tokenPrefix)) tokenPrefix += "_";
  const codeSpans: string[] = [];
  let line = escapedLine.replace(/`([^`\n]+)`/g, (_m, code: string) => {
    const idx = codeSpans.push(`<code>${code}</code>`) - 1;
    return `${tokenPrefix}_${idx}@@`;
  });
  line = line.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>');
  line = line.replace(/\*\*([^\n*]+?)\*\*/g, "<strong>$1</strong>");
  const tokenRe = new RegExp(`${tokenPrefix}_(\\d+)@@`, "g");
  return line.replace(tokenRe, (_m, idx: string) => codeSpans[Number(idx)] ?? "");
}

/** Plain text (or simple markdown) to the HTML the editor stores. HTML input is passed through. */
export function textToHtml(text: string): string {
  const trimmed = text.trim();
  if (/^<([a-z][a-z0-9]*)[\s>]/i.test(trimmed)) return trimmed;
  const blocks = trimmed.split(/\n{2,}/);
  return blocks
    .map((block) => {
      const fence = block.match(/^```[^\n]*\n([\s\S]*?)\n?```$/);
      if (fence) return `<pre><code>${escapeHtml(fence[1])}</code></pre>`;

      const lines = block.split("\n");
      if (lines.every((line) => /^[-*]\s+/.test(line))) {
        return `<ul>${lines.map((line) => `<li>${renderInlineMarkdown(escapeHtml(line.replace(/^[-*]\s+/, "")))}</li>`).join("")}</ul>`;
      }
      if (lines.every((line) => /^\d+\.\s+/.test(line))) {
        return `<ol>${lines.map((line) => `<li>${renderInlineMarkdown(escapeHtml(line.replace(/^\d+\.\s+/, "")))}</li>`).join("")}</ol>`;
      }
      const heading = lines.length === 1 ? block.match(/^(#{1,3})\s+(.+)$/) : null;
      if (heading) {
        const level = heading[1].length;
        return `<h${level}>${renderInlineMarkdown(escapeHtml(heading[2]))}</h${level}>`;
      }
      return `<p>${lines.map((line) => renderInlineMarkdown(escapeHtml(line))).join("<br />")}</p>`;
    })
    .join("");
}

/** Accepts 90, "90", "90m", "1h", "1h30m", "1.5h", "1:30" and returns minutes. */
export function parseDuration(value: string | number): number {
  const input = String(value).trim().toLowerCase().replace(/\s+/g, "");
  let minutes: number | undefined = typeof value === "number" ? value : undefined;
  if (/^\d+$/.test(input)) minutes = Number(input);
  else if (/^\d+:\d{1,2}$/.test(input)) {
    const [h, m] = input.split(":").map(Number);
    if (m < 60) minutes = h * 60 + m;
  } else {
    const match = input.match(/^(?:(\d+(?:[.,]\d+)?)h)?(?:(\d+)m(?:in)?)?$/);
    if (match && (match[1] || match[2])) {
      minutes = Math.round(Number((match[1] ?? "0").replace(",", ".")) * 60) + Number(match[2] ?? 0);
    }
  }
  if (minutes === undefined || !Number.isInteger(minutes) || minutes < 1 || minutes > 24 * 60) {
    throw new ToolInputError(
      `Invalid duration "${value}". Use minutes (90) or forms like 1h30m, 1.5h, 1:30 (max 24h).`
    );
  }
  return minutes;
}

export function workItemUrl(ctx: ToolContext, slug: string, key: string | undefined): string | undefined {
  if (!ctx.config.appBaseUrl || !key) return undefined;
  return `${ctx.config.appBaseUrl}/${slug}/browse/${key}/`;
}

const pick = (item: Json, keys: string[]) => {
  const out: Json = {};
  for (const key of keys) if (item[key] !== undefined) out[key] = item[key];
  return out;
};

export function summarizeWorkItem(item: Json, opts: { identifier?: string; withDescription?: boolean } = {}) {
  const expandedProject = item.project && typeof item.project === "object" ? (item.project as Json) : undefined;
  const summary: Json = pick(item, [
    "id",
    "sequence_id",
    "name",
    "state",
    "priority",
    "assignees",
    "labels",
    "parent",
    "start_date",
    "target_date",
    "deadline_at",
    "completed_at",
    "estimate_point",
    "project",
    "module_ids",
    "cycle_id",
    "comment_count",
    "created_at",
    "updated_at",
  ]);
  if (expandedProject?.id !== undefined) summary.project = expandedProject.id;
  const projectIdentifier =
    opts.identifier ??
    ((item.project_detail as Json | undefined)?.identifier as string | undefined) ??
    (expandedProject?.identifier as string | undefined);
  if (projectIdentifier && item.sequence_id !== undefined) summary.key = `${projectIdentifier}-${item.sequence_id}`;
  if (opts.withDescription) {
    const text = stripHtml(item.description_html);
    summary.description =
      text.length > MAX_DESCRIPTION_CHARS ? `${text.slice(0, MAX_DESCRIPTION_CHARS)}… [truncated]` : text;
  }
  return summary;
}

export function summarizeProject(project: Json) {
  return pick(project, [
    "id",
    "identifier",
    "name",
    "description",
    "network",
    "cycle_view",
    "module_view",
    "intake_view",
    "archived_at",
    "total_members",
  ]);
}

function summarizeActor(comment: Json): unknown {
  const actorObj =
    comment.actor_detail && typeof comment.actor_detail === "object"
      ? (comment.actor_detail as Json)
      : comment.actor && typeof comment.actor === "object"
        ? (comment.actor as Json)
        : undefined;
  if (!actorObj) return comment.actor ?? null;
  if (actorObj.id === null || actorObj.id === undefined) return null;
  return pick(actorObj, ["id", "display_name", "first_name", "last_name", "email"]);
}

export function summarizeComment(comment: Json, opts: { workspaceSlug?: string; appBaseUrl?: string } = {}) {
  const mentions =
    comment.mentions && typeof comment.mentions === "object" ? (comment.mentions as Record<string, Json>) : undefined;
  const issueObj =
    comment.issue_detail && typeof comment.issue_detail === "object" ? (comment.issue_detail as Json) : undefined;
  const key = typeof issueObj?.key === "string" ? issueObj.key : undefined;
  const workItem = issueObj
    ? {
        id: issueObj.id,
        ...(key ? { key } : {}),
        name: issueObj.name,
        project_id: issueObj.project_id,
        ...(opts.appBaseUrl && opts.workspaceSlug && key
          ? { url: `${opts.appBaseUrl}/${opts.workspaceSlug}/browse/${key}/` }
          : {}),
      }
    : undefined;
  const attachments =
    Array.isArray(comment.attachment_details) && comment.attachment_details.length > 0
      ? comment.attachment_details
      : Array.isArray(comment.attachments) && comment.attachments.length > 0
        ? comment.attachments
        : undefined;

  return {
    ...pick(comment, ["id", "created_at", "updated_at", "edited_at", "access"]),
    actor: summarizeActor(comment),
    ...(workItem ? { work_item: workItem } : {}),
    // set on replies: the id of the comment this one answers (null for the first comment of a thread)
    reply_to_comment_id: comment.parent ?? null,
    comment: stripHtml(comment.comment_html, mentions),
    ...(attachments ? { attachments } : {}),
  };
}

/** Lookups must follow cursors: a name on a later page is still a valid reference. */
async function findOnPages(
  ctx: ToolContext,
  path: string,
  matches: (item: Json) => boolean,
  onItem?: (item: Json) => void
): Promise<Json | undefined> {
  const seen = new Set<string>();
  let cursor: string | undefined;
  for (let page = 0; page < MAX_LOOKUP_PAGES; page++) {
    // Each cursor is supplied by the preceding response.
    // eslint-disable-next-line no-await-in-loop
    const data = paginated<Json>(await ctx.api.get(path, pageQuery(MAX_PER_PAGE, cursor)));
    if (onItem) for (const item of data.results) onItem(item);
    const match = data.results.find(matches);
    if (match) return match;
    if (!data.next_cursor) return undefined;
    const nextCursor = String(data.next_cursor);
    if (seen.has(nextCursor)) break;
    seen.add(nextCursor);
    cursor = nextCursor;
  }
  throw new ToolInputError("Name lookup exceeded its pagination limit. Pass the resource UUID instead.");
}

export interface ProjectRefInfo {
  id: string;
  identifier?: string;
  name?: string;
}

export async function resolveProjectInfo(
  ctx: ToolContext,
  slug: string,
  ref: string,
  opts: { needIdentifier?: boolean } = {}
): Promise<ProjectRefInfo> {
  const value = ref.trim();
  const cache = getCache(ctx);
  const key = cacheKey(ctx, "project", slug, value.toLowerCase());
  const cached = cache.get<ProjectRefInfo>(key);
  if (cached && (!opts.needIdentifier || cached.identifier)) return cached;

  if (isUuid(value)) {
    if (!opts.needIdentifier) return { id: value };
    try {
      const proj = await ctx.api.get<Json>(`/workspaces/${slug}/projects/${value}/`);
      const info: ProjectRefInfo = {
        id: String(proj.id ?? value),
        identifier: typeof proj.identifier === "string" ? proj.identifier : undefined,
        name: typeof proj.name === "string" ? proj.name : undefined,
      };
      cache.set(key, info);
      if (info.identifier) cache.set(cacheKey(ctx, "project", slug, info.identifier.toLowerCase()), info);
      return info;
    } catch {
      return { id: value };
    }
  }

  const cacheProject = (project: Json) => {
    const info: ProjectRefInfo = {
      id: String(project.id),
      identifier: typeof project.identifier === "string" ? project.identifier : undefined,
      name: typeof project.name === "string" ? project.name : undefined,
    };
    cache.set(cacheKey(ctx, "project", slug, info.id.toLowerCase()), info);
    if (info.identifier) cache.set(cacheKey(ctx, "project", slug, info.identifier.toLowerCase()), info);
    if (info.name) cache.set(cacheKey(ctx, "project", slug, info.name.toLowerCase()), info);
  };

  const match = await findOnPages(
    ctx,
    `/workspaces/${slug}/projects/`,
    (project) => String(project.identifier).toLowerCase() === value.toLowerCase() || project.name === value,
    cacheProject
  );
  if (!match) throw new ToolInputError(`Project "${ref}" not found. Use list_projects to see available projects.`);
  return {
    id: String(match.id),
    identifier: typeof match.identifier === "string" ? match.identifier : undefined,
    name: typeof match.name === "string" ? match.name : undefined,
  };
}

export async function resolveProject(ctx: ToolContext, slug: string, ref: string): Promise<string> {
  return (await resolveProjectInfo(ctx, slug, ref)).id;
}

export interface ResolvedWorkItem {
  id: string;
  projectId: string;
  item: Json;
  key?: string;
}

export interface ResolvedWorkItemRef {
  id: string;
  projectId: string;
  key?: string;
  item?: Json;
}

/**
 * Resolves a work item key (PROJ-123) or UUID+project into `{ id, projectId, key }` without fetching the full
 * work item when a UUID and project are already given (avoiding an extra API request per call).
 */
export async function resolveWorkItemRef(
  ctx: ToolContext,
  slug: string,
  ref: string,
  project?: string
): Promise<ResolvedWorkItemRef> {
  const value = ref.trim();
  const keyMatch = value.match(WORK_ITEM_KEY_RE);
  if (keyMatch) {
    const normalizedKey = `${keyMatch[1].toUpperCase()}-${keyMatch[2]}`;
    const cache = getCache(ctx);
    const k = cacheKey(ctx, "workitem", slug, normalizedKey);
    const cached = cache.get<{ id: string; projectId: string; key: string }>(k);
    if (cached) return cached;
    const item = await ctx.api.get<Json>(`/workspaces/${slug}/work-items/${normalizedKey}/`);
    const resolved = {
      id: String(item.id),
      projectId: String(item.project ?? item.project_id),
      key: normalizedKey,
    };
    cache.set(k, resolved);
    return { ...resolved, item };
  }
  if (!isUuid(value)) throw new ToolInputError(`"${ref}" is neither a work item key like PROJ-123 nor a UUID.`);
  if (!project) throw new ToolInputError("When the work item is given as UUID, pass project (id or identifier) too.");
  const projectId = await resolveProject(ctx, slug, project);
  return { id: value, projectId };
}

/** Resolves a work item given as PROJ-123 or as UUID (the UUID form needs the project) and returns its body. */
export async function resolveWorkItem(
  ctx: ToolContext,
  slug: string,
  ref: string,
  project?: string
): Promise<ResolvedWorkItem> {
  const value = ref.trim();
  const keyMatch = value.match(WORK_ITEM_KEY_RE);
  if (keyMatch) {
    const normalizedKey = `${keyMatch[1].toUpperCase()}-${keyMatch[2]}`;
    const item = await ctx.api.get<Json>(`/workspaces/${slug}/work-items/${normalizedKey}/`);
    const resolved = {
      id: String(item.id),
      projectId: String(item.project ?? item.project_id),
      item,
      key: normalizedKey,
    };
    getCache(ctx).set(cacheKey(ctx, "workitem", slug, normalizedKey), {
      id: resolved.id,
      projectId: resolved.projectId,
      key: normalizedKey,
    });
    return resolved;
  }
  if (!isUuid(value)) throw new ToolInputError(`"${ref}" is neither a work item key like PROJ-123 nor a UUID.`);
  if (!project) throw new ToolInputError("When the work item is given as UUID, pass project (id or identifier) too.");
  const projectInfo = await resolveProjectInfo(ctx, slug, project);
  const item = await ctx.api.get<Json>(`/workspaces/${slug}/projects/${projectInfo.id}/work-items/${value}/`);
  const key =
    projectInfo.identifier && item.sequence_id !== undefined
      ? `${projectInfo.identifier}-${item.sequence_id}`
      : undefined;
  return { id: value, projectId: projectInfo.id, item, ...(key ? { key } : {}) };
}

export async function mapWithConcurrency<T, R>(items: T[], limit: number, fn: (item: T) => Promise<R>): Promise<R[]> {
  const results = Array.from<R>({ length: items.length });
  let next = 0;
  const workers = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (next < items.length) {
      const idx = next++;
      // eslint-disable-next-line no-await-in-loop
      results[idx] = await fn(items[idx]);
    }
  });
  await Promise.all(workers);
  return results;
}

export function invalidateLookup(ctx: ToolContext, path: string): void {
  getCache(ctx).delete(cacheKey(ctx, "lookup", path));
}

export async function resolveCurrentUserId(ctx: ToolContext): Promise<string> {
  const cache = getCache(ctx);
  const k = cacheKey(ctx, "me");
  const cached = cache.get<string>(k);
  if (cached) return cached;
  const me = await ctx.api.get<{ id?: string }>("/users/me/");
  if (!me?.id) throw new ToolInputError("Could not determine the authenticated user's id.");
  return cache.set(k, String(me.id));
}

export async function resolveWorkItemIds(
  ctx: ToolContext,
  slug: string,
  refs: string[],
  projectId?: string
): Promise<string[]> {
  const uniqueRefs = [...new Set(refs.map((ref) => ref.trim()).filter(Boolean))];
  return mapWithConcurrency(uniqueRefs, RESOLVE_CONCURRENCY, async (ref) => {
    if (isUuid(ref)) return ref;
    const resolved = await resolveWorkItemRef(ctx, slug, ref);
    if (projectId && resolved.projectId !== projectId) throw new ToolInputError(`${ref} belongs to another project.`);
    return resolved.id;
  });
}

async function loadAllLookupItems(ctx: ToolContext, path: string): Promise<Json[]> {
  const cache = getCache(ctx);
  const key = cacheKey(ctx, "lookup", path);
  const cached = cache.get<Json[]>(key);
  if (cached) return cached;

  const collected: Json[] = [];
  const seen = new Set<string>();
  let cursor: string | undefined;
  for (let page = 0; page < MAX_LOOKUP_PAGES; page++) {
    // eslint-disable-next-line no-await-in-loop
    const data = paginated<Json>(await ctx.api.get(path, pageQuery(MAX_PER_PAGE, cursor)));
    collected.push(...data.results);
    if (!data.next_cursor) {
      cache.set(key, collected);
      return collected;
    }
    const nextCursor = String(data.next_cursor);
    if (seen.has(nextCursor)) break;
    seen.add(nextCursor);
    cursor = nextCursor;
  }
  throw new ToolInputError("Name lookup exceeded its pagination limit. Pass the resource UUID instead.");
}

async function resolveByName(
  ctx: ToolContext,
  path: string,
  refs: string[],
  kind: string,
  listTool: string
): Promise<string[]> {
  if (refs.every(isUuid)) return refs.map((ref) => ref.trim());
  const cache = getCache(ctx);
  const key = cacheKey(ctx, "lookup", path);
  const cachedItems = cache.get<Json[]>(key);

  let items: Json[];
  if (cachedItems) {
    items = cachedItems;
  } else {
    const names = new Set(refs.filter((value) => !isUuid(value)).map((ref) => ref.trim().toLowerCase()));
    const matchedCounts = new Map<string, number>();
    const collected: Json[] = [];
    let foundAll = false;

    const seen = new Set<string>();
    let cursor: string | undefined;
    let completedAllPages = false;
    for (let page = 0; page < MAX_LOOKUP_PAGES; page++) {
      // eslint-disable-next-line no-await-in-loop
      const data = paginated<Json>(await ctx.api.get(path, pageQuery(MAX_PER_PAGE, cursor)));
      collected.push(...data.results);
      for (const item of data.results) {
        const name = String(item.name).toLowerCase();
        if (names.has(name)) matchedCounts.set(name, (matchedCounts.get(name) ?? 0) + 1);
      }
      if (!data.next_cursor) {
        completedAllPages = true;
        break;
      }
      if (names.size > 0 && [...names].every((n) => matchedCounts.has(n))) {
        // Still check if there is ambiguity only when all pages are read; for single-page results completedAllPages is true.
        // Keep scanning only if we haven't checked later pages? If we stop early on first match, preserve fast lookup unless cache already complete.
        foundAll = true;
        break;
      }
      const nextCursor = String(data.next_cursor);
      if (seen.has(nextCursor)) break;
      seen.add(nextCursor);
      cursor = nextCursor;
    }
    if (completedAllPages) {
      cache.set(key, collected);
    } else if (!foundAll) {
      throw new ToolInputError("Name lookup exceeded its pagination limit. Pass the resource UUID instead.");
    }
    items = collected;
  }

  return refs.map((ref) => {
    if (isUuid(ref)) return ref.trim();
    const target = ref.trim().toLowerCase();
    const matches = items.filter((item) => String(item.name).toLowerCase() === target);
    if (matches.length === 0) {
      throw new ToolInputError(`${kind} "${ref}" not found. Use ${listTool} to see available values.`);
    }
    if (matches.length > 1) {
      const candidates = matches
        .slice(0, 5)
        .map((m) => `${String(m.name)} (${String(m.id)})`)
        .join(", ");
      throw new ToolInputError(`Multiple ${kind.toLowerCase()}s match "${ref}": ${candidates}. Pass the UUID instead.`);
    }
    return String(matches[0].id);
  });
}

function memberDisplayFields(member: Json): string[] {
  const fullName = [member.first_name, member.last_name]
    .filter((v) => typeof v === "string" && v.trim())
    .join(" ")
    .trim();
  const candidates = [member.display_name, fullName, member.username, member.email];
  return candidates
    .filter((v): v is string => typeof v === "string" && v.trim().length > 0)
    .map((v) => v.trim().toLowerCase());
}

export async function resolveMembers(
  ctx: ToolContext,
  slug: string,
  projectId: string,
  refs: string[]
): Promise<string[]> {
  if (refs.every(isUuid)) return refs.map((ref) => ref.trim());
  const needsDirectory = refs.some((ref) => !isUuid(ref) && ref.trim().toLowerCase() !== "me");
  const members = needsDirectory
    ? await loadAllLookupItems(ctx, `/workspaces/${slug}/projects/${projectId}/members/`)
    : [];

  const resolved: string[] = [];
  for (const ref of refs) {
    const trimmed = ref.trim();
    if (isUuid(trimmed)) {
      resolved.push(trimmed);
      continue;
    }
    if (trimmed.toLowerCase() === "me") {
      // eslint-disable-next-line no-await-in-loop
      resolved.push(await resolveCurrentUserId(ctx));
      continue;
    }
    const needle = trimmed.toLowerCase();
    const exactMatches = members.filter((m) => memberDisplayFields(m).includes(needle));
    const matches =
      exactMatches.length > 0
        ? exactMatches
        : members.filter((m) => memberDisplayFields(m).some((field) => field.includes(needle)));
    if (matches.length === 0) {
      throw new ToolInputError(`Member "${ref}" not found in project. Use list_members to see available members.`);
    }
    if (matches.length > 1) {
      const candidates = matches
        .slice(0, 5)
        .map((m) => `${String(m.display_name || m.email || m.username)} (${String(m.id ?? m.member)})`)
        .join(", ");
      throw new ToolInputError(`Multiple members match "${ref}": ${candidates}. Pass the user UUID instead.`);
    }
    resolved.push(String(matches[0].id ?? matches[0].member));
  }
  return resolved;
}

export async function resolveMember(ctx: ToolContext, slug: string, projectId: string, ref: string): Promise<string> {
  const [id] = await resolveMembers(ctx, slug, projectId, [ref]);
  return id;
}

export async function resolveState(ctx: ToolContext, slug: string, projectId: string, ref: string) {
  const [id] = await resolveByName(
    ctx,
    `/workspaces/${slug}/projects/${projectId}/states/`,
    [ref],
    "State",
    "list_states"
  );
  return id;
}

export function resolveLabels(ctx: ToolContext, slug: string, projectId: string, refs: string[]) {
  return resolveByName(ctx, `/workspaces/${slug}/projects/${projectId}/labels/`, refs, "Label", "list_labels");
}

export function resolveTags(ctx: ToolContext, slug: string, refs: string[]) {
  return resolveByName(ctx, `/workspaces/${slug}/tags/`, refs, "Tag", "list_tags");
}

export function resolveCycle(ctx: ToolContext, slug: string, projectId: string, ref: string) {
  return resolveByName(ctx, `/workspaces/${slug}/projects/${projectId}/cycles/`, [ref], "Cycle", "list_cycles").then(
    ([id]) => id
  );
}

export function resolveModule(ctx: ToolContext, slug: string, projectId: string, ref: string) {
  return resolveByName(ctx, `/workspaces/${slug}/projects/${projectId}/modules/`, [ref], "Module", "list_modules").then(
    ([id]) => id
  );
}
