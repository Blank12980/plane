import { createHash } from "node:crypto";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export type QueryValue = string | number | boolean | undefined | null;

const MAX_AUTO_RETRY_WAIT_MS = 5000;
const MAX_429_RETRIES = 2;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function isDrfRateLimitBody(body: unknown): boolean {
  return (
    typeof body === "object" &&
    body !== null &&
    (body as Record<string, unknown>).error_message === "RATE_LIMIT_EXCEEDED"
  );
}

export function parseRetryAfterSeconds(header: string | null, body: unknown): number | undefined {
  if (header) {
    const trimmed = header.trim();
    if (/^\d+$/.test(trimmed)) return Math.max(1, Number(trimmed));
    const parsedDate = Date.parse(trimmed);
    if (!Number.isNaN(parsedDate)) {
      const diff = Math.ceil((parsedDate - Date.now()) / 1000);
      if (diff > 0) return diff;
    }
  }
  if (body && typeof body === "object") {
    const retryAfter = (body as Record<string, unknown>).retry_after;
    if (typeof retryAfter === "number" && Number.isFinite(retryAfter) && retryAfter > 0) {
      return Math.ceil(retryAfter);
    }
  }
  return undefined;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly body: unknown,
    public readonly path: string,
    public readonly retryAfterSeconds?: number
  ) {
    super(ApiError.describe(status, body, retryAfterSeconds));
    this.name = "ApiError";
  }

  static describe(status: number, body: unknown, retryAfterSeconds?: number): string {
    let detail = "";
    if (body && typeof body === "object") {
      const record = body as Record<string, unknown>;
      const message = record.error ?? record.detail ?? record.message;
      detail = typeof message === "string" ? message : JSON.stringify(body);
    } else if (typeof body === "string" && body.length > 0) {
      detail = body.slice(0, 300);
    }
    const retryHint = retryAfterSeconds ? `retry after ${retryAfterSeconds} seconds.` : "retry later.";
    const hint =
      status === 401
        ? "The API token is missing, invalid or expired."
        : status === 403
          ? "Access denied: check the token scopes, workspace binding and your role in the project."
          : status === 404
            ? "Not found (or not visible to this token)."
            : status === 429
              ? `Rate limit of this API token exceeded, ${retryHint}`
              : "";
    return [`Gizmo API returned ${status}.`, hint, detail].filter(Boolean).join(" ");
  }
}

export interface ApiClientOptions {
  baseUrl: string;
  apiKey: string;
  fetch?: FetchLike;
  timeoutMs?: number;
  /** Maximum Retry-After wait (ms) to automatically sleep & retry on 429 for safe GET requests */
  max429RetryWaitMs?: number;
  /** Name of the MCP tool doing the call, forwarded for the API audit log */
  toolName?: string;
}

/** Thin client for the Gizmo public REST API (/api/v1). */
export class GizmoApiClient {
  private readonly fetchImpl: FetchLike;
  private readonly timeoutMs: number;
  private readonly max429RetryWaitMs: number;
  readonly tokenKey: string;

  constructor(private readonly options: ApiClientOptions) {
    this.fetchImpl = options.fetch ?? ((input, init) => fetch(input, init));
    this.timeoutMs = options.timeoutMs ?? 20000;
    this.max429RetryWaitMs = options.max429RetryWaitMs ?? MAX_AUTO_RETRY_WAIT_MS;
    this.tokenKey = createHash("sha256").update(options.apiKey).digest("hex");
  }

  withTool(toolName: string): GizmoApiClient {
    return new GizmoApiClient({ ...this.options, fetch: this.fetchImpl, toolName });
  }

  buildUrl(path: string, query?: Record<string, QueryValue>): string {
    const cleanPath = path.startsWith("/") ? path : `/${path}`;
    const url = new URL(`${this.options.baseUrl}/api/v1${cleanPath}`);
    for (const [key, value] of Object.entries(query ?? {})) {
      if (value === undefined || value === null || value === "") continue;
      url.searchParams.set(key, String(value));
    }
    return url.toString();
  }

  async request<T = unknown>(
    method: string,
    path: string,
    { query, body }: { query?: Record<string, QueryValue>; body?: unknown } = {}
  ): Promise<T> {
    const headers: Record<string, string> = {
      "X-Api-Key": this.options.apiKey,
      Accept: "application/json",
      "User-Agent": "gizmo-mcp",
    };
    if (this.options.toolName) headers["X-Mcp-Tool"] = this.options.toolName;
    if (body !== undefined) headers["Content-Type"] = "application/json";

    const url = this.buildUrl(path, query);
    const upperMethod = method.toUpperCase();
    const canRetry429 = upperMethod === "GET" || upperMethod === "HEAD";
    const serializedBody = body === undefined ? undefined : JSON.stringify(body);
    return this.executeWithRetry<T>(method, path, url, headers, serializedBody, canRetry429, 0);
  }

  private async executeWithRetry<T>(
    method: string,
    path: string,
    url: string,
    headers: Record<string, string>,
    serializedBody: string | undefined,
    canRetry429: boolean,
    attempt: number
  ): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    let response: Response;
    let text: string;
    try {
      response = await this.fetchImpl(url, {
        method,
        headers,
        body: serializedBody,
        signal: controller.signal,
        redirect: "error",
      });
      // The timeout covers the response body too, not just receipt of the headers.
      text = await response.text();
    } catch (error) {
      if ((error as Error)?.name === "AbortError") {
        throw new ApiError(504, `Gizmo API did not answer within ${this.timeoutMs} ms`, path);
      }
      throw new ApiError(502, `Gizmo API is unreachable: ${(error as Error)?.message ?? error}`, path);
    } finally {
      clearTimeout(timer);
    }

    let data: unknown = undefined;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = text;
      }
    }
    if (!response.ok) {
      const retryAfter =
        response.status === 429 ? parseRetryAfterSeconds(response.headers.get("retry-after"), data) : undefined;
      if (
        response.status === 429 &&
        (canRetry429 || isDrfRateLimitBody(data)) &&
        attempt < MAX_429_RETRIES &&
        this.max429RetryWaitMs > 0
      ) {
        const waitMs = retryAfter !== undefined ? retryAfter * 1000 : 1000 * (attempt + 1);
        if (waitMs <= this.max429RetryWaitMs) {
          await sleep(waitMs);
          return this.executeWithRetry<T>(method, path, url, headers, serializedBody, canRetry429, attempt + 1);
        }
      }
      throw new ApiError(response.status, data, path, retryAfter);
    }
    return data as T;
  }

  get<T = unknown>(path: string, query?: Record<string, QueryValue>) {
    return this.request<T>("GET", path, { query });
  }
  post<T = unknown>(path: string, body?: unknown) {
    return this.request<T>("POST", path, { body: body ?? {} });
  }
  patch<T = unknown>(path: string, body: unknown) {
    return this.request<T>("PATCH", path, { body });
  }
  put<T = unknown>(path: string, body: unknown) {
    return this.request<T>("PUT", path, { body });
  }
  delete<T = unknown>(path: string) {
    return this.request<T>("DELETE", path);
  }
}
