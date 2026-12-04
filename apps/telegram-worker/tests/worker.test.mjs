import assert from "node:assert/strict";
import crypto from "node:crypto";
import test from "node:test";
import worker from "../src/index.ts";

// Polyfill Cloudflare's crypto.subtle.timingSafeEqual under Node.js
if (typeof globalThis.crypto?.subtle?.timingSafeEqual !== "function") {
  globalThis.crypto.subtle.timingSafeEqual = (a, b) => {
    const bufA = Buffer.from(ArrayBuffer.isView(a) ? a.buffer.slice(a.byteOffset, a.byteOffset + a.byteLength) : a);
    const bufB = Buffer.from(ArrayBuffer.isView(b) ? b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) : b);
    if (bufA.length !== bufB.length) return false;
    return crypto.timingSafeEqual(bufA, bufB);
  };
}

class MockD1Database {
  constructor() {
    this.rows = new Map();
  }

  prepare(query) {
    const db = this;
    return {
      _args: [],
      bind(...args) {
        this._args = args;
        return this;
      },
      async first() {
        const sql = query.replace(/\s+/g, " ").trim();
        if (sql.startsWith("SELECT state FROM receipts WHERE id=?")) {
          const row = db.rows.get(this._args[0]);
          return row ? { state: row.state } : null;
        }
        throw new Error(`Unsupported first() SQL in mock: ${sql}`);
      },
      async run() {
        const sql = query.replace(/\s+/g, " ").trim();
        if (sql.startsWith("INSERT INTO receipts")) {
          const [id, leaseToken, leaseUntil, updatedAt, checkNow] = this._args;
          const existing = db.rows.get(id);
          if (!existing) {
            db.rows.set(id, {
              id,
              state: "pending",
              lease_token: leaseToken,
              lease_until: leaseUntil,
              updated_at: updatedAt,
            });
            return { success: true, meta: { changes: 1 } };
          }
          if (existing.state === "pending" && existing.lease_until <= checkNow) {
            existing.lease_token = leaseToken;
            existing.lease_until = leaseUntil;
            existing.updated_at = updatedAt;
            return { success: true, meta: { changes: 1 } };
          }
          return { success: true, meta: { changes: 0 } };
        }
        if (sql.startsWith("UPDATE receipts SET lease_until=0,updated_at=?")) {
          const [updatedAt, id, leaseToken] = this._args;
          const existing = db.rows.get(id);
          if (existing && existing.lease_token === leaseToken && existing.state === "pending") {
            existing.lease_until = 0;
            existing.updated_at = updatedAt;
            return { success: true, meta: { changes: 1 } };
          }
          return { success: true, meta: { changes: 0 } };
        }
        if (sql.startsWith("UPDATE receipts SET state=?,lease_until=0,updated_at=?")) {
          const [newState, updatedAt, id, leaseToken] = this._args;
          const existing = db.rows.get(id);
          if (existing && existing.lease_token === leaseToken && existing.state === "pending") {
            existing.state = newState;
            existing.lease_until = 0;
            existing.updated_at = updatedAt;
            return { success: true, meta: { changes: 1 } };
          }
          return { success: true, meta: { changes: 0 } };
        }
        if (sql.startsWith("DELETE FROM receipts")) {
          const [cutoff] = this._args;
          let deleted = 0;
          for (const [id, row] of db.rows.entries()) {
            if (row.updated_at < cutoff) {
              db.rows.delete(id);
              deleted += 1;
            }
          }
          return { success: true, meta: { changes: deleted } };
        }
        throw new Error(`Unsupported run() SQL in mock: ${sql}`);
      },
      async all() {
        return { success: true, results: [], meta: {} };
      },
    };
  }
}

function makeEnv(overrides = {}) {
  return {
    DB: new MockD1Database(),
    TRACKER_BASE_URL: "https://tracker.example.com",
    TRACKER_ACTION_PATH: "/api/integrations/telegram/worker/action/",
    BOT_TOKEN: "123456:TEST_BOT_TOKEN_SECRET_VALUE",
    TELEGRAM_WEBHOOK_SECRET: "tg-webhook-secret-token-1234567890",
    TRACKER_API_KEY: "tracker-api-key-1234567890",
    TRACKER_HMAC_SECRET: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    ...overrides,
  };
}

function signTrackerBody(secret, bodyBytes, ts = String(Math.floor(Date.now() / 1000))) {
  const sig = crypto
    .createHmac("sha256", secret)
    .update(Buffer.concat([Buffer.from(`${ts}.`, "ascii"), Buffer.from(bodyBytes)]))
    .digest("hex");
  return { ts, sig: `v1=${sig}` };
}

test("health, 404, 405, and 415 routing checks", async () => {
  const env = makeEnv();
  const health = await worker.fetch(new Request("https://worker.test/health"), env);
  assert.equal(health.status, 200);
  assert.equal(health.headers.get("Cache-Control"), "no-store");
  assert.deepEqual(await health.json(), { ok: true });

  const notFound = await worker.fetch(new Request("https://worker.test/unknown"), env);
  assert.equal(notFound.status, 404);

  const wrongMethod = await worker.fetch(new Request("https://worker.test/webhooks/telegram", { method: "GET" }), env);
  assert.equal(wrongMethod.status, 405);

  const wrongType = await worker.fetch(
    new Request("https://worker.test/webhooks/telegram", {
      method: "POST",
      headers: { "Content-Type": "text/plain" },
      body: "{}",
    }),
    env
  );
  assert.equal(wrongType.status, 415);
});

test("telegram webhook rejects missing/wrong secret and ignores group chats", async () => {
  const env = makeEnv();
  const unauth = await worker.fetch(
    new Request("https://worker.test/webhooks/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ update_id: 1 }),
    }),
    env
  );
  assert.equal(unauth.status, 401);

  let fetchCalled = false;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    fetchCalled = true;
    return Response.json({ ok: true, result: {} });
  };
  try {
    const groupResp = await worker.fetch(
      new Request("https://worker.test/webhooks/telegram", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 2,
          message: {
            chat: { id: -100123, type: "group" },
            from: { id: 12345, is_bot: false },
            text: "/tasks",
          },
        }),
      }),
      env
    );
    assert.equal(groupResp.status, 200);
    assert.equal(fetchCalled, false);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("telegram webhook handles /start link, /tasks, /issue, and deduplicates update_id", async () => {
  const env = makeEnv();
  const calls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    const target = String(url);
    const body = JSON.parse(init.body);
    calls.push({ url: target, headers: init.headers, body });
    if (target.endsWith("/api/integrations/telegram/worker/action/")) {
      if (body.action === "link") return Response.json({ kind: "linked" });
      if (body.action === "list_issues") {
        return Response.json({
          kind: "issues",
          issues: [{ key: "WEB-12", title: "Fix bug", status: "In progress" }],
        });
      }
      if (body.action === "get_issue") {
        return Response.json({ kind: "not_found" });
      }
    }
    if (target.includes("api.telegram.org")) {
      return Response.json({ ok: true, result: { message_id: 99 } });
    }
    throw new Error(`Unexpected URL: ${target}`);
  };

  try {
    const code43 = "A".repeat(43);
    const linkReq = new Request("https://worker.test/webhooks/telegram", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
      },
      body: JSON.stringify({
        update_id: 100,
        message: {
          chat: { id: 777, type: "private" },
          from: { id: 777, is_bot: false, username: "alice" },
          text: `/start ${code43}`,
        },
      }),
    });
    const res1 = await worker.fetch(linkReq, env);
    assert.equal(res1.status, 200);
    assert.equal(calls.length, 2);
    assert.equal(calls[0].body.action, "link");
    assert.equal(calls[0].body.code, code43);
    assert.equal(calls[0].headers["Idempotency-Key"], "tg:100");
    assert.match(calls[1].body.text, /Telegram подключён/);

    // Duplicate update_id=100 must NOT call backend or Telegram again
    const resDup = await worker.fetch(
      new Request("https://worker.test/webhooks/telegram", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 100,
          message: {
            chat: { id: 777, type: "private" },
            from: { id: 777, is_bot: false },
            text: `/start ${code43}`,
          },
        }),
      }),
      env
    );
    assert.equal(resDup.status, 200);
    assert.equal(calls.length, 2);

    // /tasks
    const resTasks = await worker.fetch(
      new Request("https://worker.test/webhooks/telegram", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 101,
          message: {
            chat: { id: 777, type: "private" },
            from: { id: 777, is_bot: false },
            text: "/tasks",
          },
        }),
      }),
      env
    );
    assert.equal(resTasks.status, 200);
    assert.match(calls[3].body.text, /WEB-12 · In progress/);

    // /issue WEB-999 -> not_found
    const resIssue = await worker.fetch(
      new Request("https://worker.test/webhooks/telegram", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Telegram-Bot-Api-Secret-Token": env.TELEGRAM_WEBHOOK_SECRET,
        },
        body: JSON.stringify({
          update_id: 102,
          message: {
            chat: { id: 777, type: "private" },
            from: { id: 777, is_bot: false },
            text: "/issue web-999",
          },
        }),
      }),
      env
    );
    assert.equal(resIssue.status, 200);
    assert.equal(calls[4].body.issue_key, "WEB-999");
    assert.match(calls[5].body.text, /не найдена/);
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("tracker webhook validates HMAC, deduplicates delivery_id, handles 429/403, and verifies bot", async () => {
  const env = makeEnv();
  const deliveryId = "4ec82dbc-b930-4fd8-b95f-0ec20a7b3873";
  const payload = JSON.stringify({
    delivery_id: deliveryId,
    type: "issue.assigned",
    chat_id: 555,
    issue_key: "WEB-123",
    title: "Настроить Worker",
    status: "Open",
  });
  const rawBytes = new TextEncoder().encode(payload);

  // Bad signature -> 401
  const badSig = await worker.fetch(
    new Request("https://worker.test/webhooks/tracker", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Gizmo-Timestamp": String(Math.floor(Date.now() / 1000)),
        "X-Gizmo-Signature": "v1=" + "0".repeat(64),
      },
      body: rawBytes,
    }),
    env
  );
  assert.equal(badSig.status, 401);

  // Stale timestamp -> 401
  const oldTs = String(Math.floor(Date.now() / 1000) - 600);
  const stale = signTrackerBody(env.TRACKER_HMAC_SECRET, rawBytes, oldTs);
  const staleResp = await worker.fetch(
    new Request("https://worker.test/webhooks/tracker", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Gizmo-Timestamp": stale.ts,
        "X-Gizmo-Signature": stale.sig,
      },
      body: rawBytes,
    }),
    env
  );
  assert.equal(staleResp.status, 401);

  let sendCount = 0;
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    const target = String(url);
    if (target.endsWith("/sendMessage")) {
      sendCount += 1;
      if (sendCount === 1) {
        return Response.json({ ok: true, result: { message_id: 1 } });
      }
      if (sendCount === 2) {
        return new Response(JSON.stringify({ ok: false, error_code: 429, parameters: { retry_after: 17 } }), {
          status: 429,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({ ok: false, error_code: 403, description: "Forbidden: bot was blocked by the user" }),
        { status: 403, headers: { "Content-Type": "application/json" } }
      );
    }
    if (target.endsWith("/getMe")) {
      return Response.json({
        ok: true,
        result: { id: 123, username: "gizmo_cf_bot", first_name: "Gizmo", can_join_groups: false },
      });
    }
    if (target.endsWith("/getWebhookInfo")) {
      return Response.json({
        ok: true,
        result: { url: "https://worker.test/webhooks/telegram", pending_update_count: 0, last_error_message: "" },
      });
    }
    throw new Error(`Unexpected fetch: ${target}`);
  };

  try {
    // First delivery succeeds
    const valid = signTrackerBody(env.TRACKER_HMAC_SECRET, rawBytes);
    const okResp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": valid.ts,
          "X-Gizmo-Signature": valid.sig,
        },
        body: rawBytes,
      }),
      env
    );
    assert.equal(okResp.status, 200);
    assert.deepEqual(await okResp.json(), { status: "sent" });
    assert.equal(sendCount, 1);

    // Retry same delivery_id returns 200 without calling Telegram again
    const dupResp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": valid.ts,
          "X-Gizmo-Signature": valid.sig,
        },
        body: rawBytes,
      }),
      env
    );
    assert.equal(dupResp.status, 200);
    assert.equal(sendCount, 1);

    // Second event hits 429 -> returns 429 with Retry-After and releases lease
    const id2 = "5ec82dbc-b930-4fd8-b95f-0ec20a7b3873";
    const raw2 = new TextEncoder().encode(
      JSON.stringify({ delivery_id: id2, type: "issue.commented", chat_id: 555, issue_key: "WEB-124" })
    );
    const sig2 = signTrackerBody(env.TRACKER_HMAC_SECRET, raw2);
    const rateResp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": sig2.ts,
          "X-Gizmo-Signature": sig2.sig,
        },
        body: raw2,
      }),
      env
    );
    assert.equal(rateResp.status, 429);
    assert.equal(rateResp.headers.get("Retry-After"), "17");

    // Retry of id2 hits 403 -> marked dead (422)
    const deadResp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": sig2.ts,
          "X-Gizmo-Signature": sig2.sig,
        },
        body: raw2,
      }),
      env
    );
    assert.equal(deadResp.status, 422);
    assert.deepEqual(await deadResp.json(), { status: "dead" });

    // Verify endpoint calls getMe + getWebhookInfo
    const verifyBody = new TextEncoder().encode("{}");
    const sigV = signTrackerBody(env.TRACKER_HMAC_SECRET, verifyBody);
    const verifyResp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker/verify", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": sigV.ts,
          "X-Gizmo-Signature": sigV.sig,
        },
        body: verifyBody,
      }),
      env
    );
    assert.equal(verifyResp.status, 200);
    const verifyJson = await verifyResp.json();
    assert.equal(verifyJson.ok, true);
    assert.equal(verifyJson.bot.username, "gizmo_cf_bot");
  } finally {
    globalThis.fetch = origFetch;
  }
});

test("scheduled cleanup deletes receipts older than 14 days", async () => {
  const env = makeEnv();
  const old = Date.now() - 20 * 86_400_000;
  const fresh = Date.now() - 1_000;
  env.DB.rows.set("evt:old", { id: "evt:old", state: "sent", lease_token: "t", lease_until: 0, updated_at: old });
  env.DB.rows.set("evt:fresh", { id: "evt:fresh", state: "sent", lease_token: "t", lease_until: 0, updated_at: fresh });

  await worker.scheduled({ cron: "15 3 * * *", scheduledTime: Date.now(), noRetry() {} }, env);
  assert.equal(env.DB.rows.has("evt:old"), false);
  assert.equal(env.DB.rows.has("evt:fresh"), true);
});

test("tracker register-webhook calls setWebhook, setMyCommands, getMe, and getWebhookInfo", async () => {
  const env = makeEnv();
  const tgCalls = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    const target = String(url);
    const body = JSON.parse(init.body);
    tgCalls.push({ target, body });
    if (target.endsWith("/setWebhook") || target.endsWith("/setMyCommands")) {
      return Response.json({ ok: true, result: true });
    }
    if (target.endsWith("/getMe")) {
      return Response.json({
        ok: true,
        result: { id: 99, username: "gizmo_cf_bot", first_name: "Gizmo", can_join_groups: false },
      });
    }
    if (target.endsWith("/getWebhookInfo")) {
      return Response.json({
        ok: true,
        result: {
          url: "https://worker.test/webhooks/telegram",
          pending_update_count: 0,
          last_error_message: "",
        },
      });
    }
    throw new Error(`Unexpected fetch: ${target}`);
  };
  try {
    const body = new TextEncoder().encode("{}");
    const sig = signTrackerBody(env.TRACKER_HMAC_SECRET, body);
    const resp = await worker.fetch(
      new Request("https://worker.test/webhooks/tracker/register-webhook", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Gizmo-Timestamp": sig.ts,
          "X-Gizmo-Signature": sig.sig,
        },
        body,
      }),
      env
    );
    assert.equal(resp.status, 200);
    const json = await resp.json();
    assert.equal(json.ok, true);
    assert.equal(json.bot.username, "gizmo_cf_bot");
    assert.equal(json.webhook.url, "https://worker.test/webhooks/telegram");

    const setWh = tgCalls.find((c) => c.target.endsWith("/setWebhook"));
    assert.ok(setWh);
    assert.equal(setWh.body.url, "https://worker.test/webhooks/telegram");
    assert.equal(setWh.body.secret_token, env.TELEGRAM_WEBHOOK_SECRET);

    const setCmd = tgCalls.find((c) => c.target.endsWith("/setMyCommands"));
    assert.ok(setCmd);
    assert.ok(setCmd.body.commands.some((c) => c.command === "tasks"));
  } finally {
    globalThis.fetch = origFetch;
  }
});
