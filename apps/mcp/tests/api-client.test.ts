import { describe, expect, it, vi } from "vitest";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";

import { ApiError, GizmoApiClient } from "../src/api-client";
import { mockApi } from "./mock-api";

describe("GizmoApiClient", () => {
  it("forwards the token as X-Api-Key and tags the tool name", async () => {
    const api = mockApi({ "GET /users/me/": () => ({ id: "u1" }) });
    const client = new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "plane_api_x", fetch: api.fetch });
    await client.withTool("whoami").get("/users/me/", { per_page: 10, cursor: undefined });
    expect(api.calls[0].headers["x-api-key"]).toBe("plane_api_x");
    expect(api.calls[0].headers["x-mcp-tool"]).toBe("whoami");
    expect(api.calls[0].query).toEqual({ per_page: "10" });
  });

  it("maps API errors to helpful messages", async () => {
    const api = mockApi({
      "POST /x/": () => ({ status: 403, body: { detail: "This API token is missing the 'issues:write' scope." } }),
    });
    const client = new GizmoApiClient({ baseUrl: "http://api:8000", apiKey: "k", fetch: api.fetch });
    const error = (await client.post("/x/", {}).catch((e: unknown) => e)) as ApiError;
    expect(error).toBeInstanceOf(ApiError);
    expect(error.status).toBe(403);
    expect(error.message).toContain("issues:write");
    expect(error.message).toContain("scopes");
  });

  it("retries short 429 rate limits on GET and surfaces retry_after when wait exceeds budget", async () => {
    vi.useFakeTimers();
    try {
      let okAttempts = 0;
      const retrying = new GizmoApiClient({
        baseUrl: "http://api:8000",
        apiKey: "k",
        max429RetryWaitMs: 2000,
        fetch: async () => {
          okAttempts++;
          if (okAttempts === 1) {
            return new Response(
              JSON.stringify({ error_code: 5900, error_message: "RATE_LIMIT_EXCEEDED", retry_after: 1 }),
              { status: 429 }
            );
          }
          return new Response(JSON.stringify({ ok: true }), { status: 200 });
        },
      });
      const promise = retrying.get<{ ok: boolean }>("/x/");
      await vi.advanceTimersByTimeAsync(1000);
      await expect(promise).resolves.toEqual({ ok: true });
      expect(okAttempts).toBe(2);
    } finally {
      vi.useRealTimers();
    }

    const longWait = new GizmoApiClient({
      baseUrl: "http://api:8000",
      apiKey: "k",
      max429RetryWaitMs: 100,
      fetch: async () =>
        new Response(JSON.stringify({ error_code: 5900, error_message: "RATE_LIMIT_EXCEEDED" }), {
          status: 429,
          headers: { "Retry-After": "12" },
        }),
    });
    const error = (await longWait.get("/x/").catch((e: unknown) => e)) as ApiError;
    expect(error.status).toBe(429);
    expect(error.retryAfterSeconds).toBe(12);
    expect(error.message).toContain("retry after 12 seconds");

    vi.useFakeTimers();
    try {
      let patchAttempts = 0;
      const patchClient = new GizmoApiClient({
        baseUrl: "http://api:8000",
        apiKey: "k",
        max429RetryWaitMs: 2000,
        fetch: async () => {
          patchAttempts++;
          if (patchAttempts === 1) {
            return new Response(
              JSON.stringify({ error_code: 5900, error_message: "RATE_LIMIT_EXCEEDED", retry_after: 1 }),
              { status: 429 }
            );
          }
          return new Response(JSON.stringify({ patched: true }), { status: 200 });
        },
      });
      const patchPromise = patchClient.patch("/x/", { name: "ok" });
      await vi.advanceTimersByTimeAsync(1000);
      await expect(patchPromise).resolves.toEqual({ patched: true });
      expect(patchAttempts).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports unreachable API and timeouts", async () => {
    const failing = new GizmoApiClient({
      baseUrl: "http://api:8000",
      apiKey: "k",
      fetch: async () => {
        throw new Error("ECONNREFUSED");
      },
    });
    await expect(failing.get("/x/")).rejects.toMatchObject({ status: 502 });

    const slow = new GizmoApiClient({
      baseUrl: "http://api:8000",
      apiKey: "k",
      timeoutMs: 10,
      fetch: (_input, init) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () =>
            reject(Object.assign(new Error("aborted"), { name: "AbortError" }))
          );
        }),
    });
    await expect(slow.get("/x/")).rejects.toMatchObject({ status: 504 });
  });

  it("times out when response headers arrive but the body stalls", async () => {
    const client = new GizmoApiClient({
      baseUrl: "http://api:8000",
      apiKey: "k",
      timeoutMs: 20,
      fetch: async (_input, init) =>
        new Response(
          new ReadableStream({
            start(controller) {
              init?.signal?.addEventListener("abort", () =>
                controller.error(Object.assign(new Error("aborted"), { name: "AbortError" }))
              );
            },
          })
        ),
    });
    await expect(client.get("/x/")).rejects.toMatchObject({ status: 504 });
  });

  it("does not follow redirects carrying the API key", async () => {
    let redirectedRequests = 0;
    const server = createServer((req, res) => {
      if (req.url === "/target") {
        redirectedRequests++;
        res.end("{}");
      } else {
        res.writeHead(302, { Location: "/target" });
        res.end();
      }
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    try {
      const client = new GizmoApiClient({
        baseUrl: `http://127.0.0.1:${(server.address() as AddressInfo).port}`,
        apiKey: "secret",
      });
      await expect(client.get("/x/")).rejects.toMatchObject({ status: 502 });
      expect(redirectedRequests).toBe(0);
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => {
          if (error) {
            reject(error);
            return;
          }
          resolve();
        })
      );
    }
  });
});
