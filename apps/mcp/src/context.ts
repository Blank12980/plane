import type { GizmoApiClient } from "./api-client";
import type { McpConfig } from "./env";
import type { TokenInfo } from "./oauth";

export interface CachedEntry<T = unknown> {
  until: number;
  value: T;
}

/** Short-lived in-memory cache keyed by caller token digest to avoid redundant lookup API calls. */
export class LookupCache {
  private readonly store = new Map<string, CachedEntry>();

  constructor(
    private readonly ttlMs = 30_000,
    private readonly maxEntries = 1000
  ) {}

  get<T>(key: string): T | undefined {
    const entry = this.store.get(key);
    if (!entry) return undefined;
    if (entry.until <= Date.now()) {
      this.store.delete(key);
      return undefined;
    }
    return entry.value as T;
  }

  set<T>(key: string, value: T): T {
    if (this.store.size >= this.maxEntries) this.store.clear();
    this.store.set(key, { until: Date.now() + this.ttlMs, value });
    return value;
  }

  delete(key: string): void {
    this.store.delete(key);
  }

  deletePrefix(prefix: string): void {
    for (const key of this.store.keys()) {
      if (key.startsWith(prefix)) this.store.delete(key);
    }
  }
}

/** Per-request context: every MCP request is served with the caller's own API token. */
export interface ToolContext {
  api: GizmoApiClient;
  config: McpConfig;
  /** Workspace slug sent by the client in the X-Workspace-Slug header, if any */
  headerWorkspaceSlug?: string;
  /** Optional shared per-token lookup cache (projects, work item key -> id) */
  lookupCache?: LookupCache;
  /** Optional token metadata (scopes, workspace binding, admin flags) */
  tokenInfo?: TokenInfo;
}

/** An error whose message is safe and useful to show to the model. */
export class ToolInputError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ToolInputError";
  }
}
