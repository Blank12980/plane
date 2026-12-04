export interface Env {
  DB: D1Database;
  TRACKER_BASE_URL: string;
  TRACKER_ACTION_PATH?: string;
  BOT_TOKEN: string;
  TELEGRAM_WEBHOOK_SECRET: string;
  TRACKER_API_KEY: string;
  TRACKER_HMAC_SECRET: string;
}

type Dict = Record<string, unknown>;
type FinalState = "sent" | "dead";

const enc = new TextEncoder();
const dec = new TextDecoder("utf-8", { fatal: true });
const LEASE_MS = 90_000;
const DAY_MS = 86_400_000;
const DEFAULT_ACTION_PATH = "/api/integrations/telegram/worker/action/";
const ISSUE_KEY_RE = /^[A-Z][A-Z0-9_-]{0,23}-[0-9]{1,7}$/;
const UUID_V4_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const LINK_CODE_RE = /^[A-Za-z0-9_-]{32,64}$/;

const HELP =
  "Команды Gizmo:\n" +
  "/tasks — мои назначенные задачи\n" +
  "/issue WEB-123 — карточка задачи\n" +
  "/status — статус привязки и уведомлений\n" +
  "/pause — приостановить уведомления\n" +
  "/resume — возобновить уведомления\n" +
  "/unlink — отключить Telegram\n" +
  "/help — показать эту справку\n\n" +
  "Подключение: Настройки профиля Gizmo → Уведомления → Telegram.";

const ISSUE_REQUIRED_EVENT_LABELS: Record<string, string> = {
  "issue.assigned": "Вам назначена задача",
  "issue.status_changed": "Изменился статус задачи",
  "issue.commented": "Новый комментарий к задаче",
  "issue.due_soon": "Приближается срок задачи",
  "issue.mentioned": "Вас упомянули в задаче",
  "issue.updated": "Обновление задачи",
};

const GENERAL_EVENT_LABELS: Record<string, string> = {
  "time_budget.alert": "Достигнут лимит бюджета времени",
  "system.test": "Тестовое уведомление Gizmo",
  "system.unlinked": "Аккаунт Gizmo отвязан от Telegram",
};

export class HttpError extends Error {
  status: number;
  retryAfter?: number;

  constructor(status: number, retryAfter?: number) {
    super(`http_${status}`);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

function reply(status: number, body: Dict, retryAfter?: number): Response {
  const headers: Record<string, string> = { "Cache-Control": "no-store" };
  if (retryAfter !== undefined) headers["Retry-After"] = String(retryAfter);
  return Response.json(body, { status, headers });
}

function record(v: unknown): Dict | null {
  return v !== null && typeof v === "object" && !Array.isArray(v) ? (v as Dict) : null;
}

function positiveId(v: unknown): v is number {
  return typeof v === "number" && Number.isSafeInteger(v) && v > 0;
}

export function isKey(v: unknown): v is string {
  return typeof v === "string" && ISSUE_KEY_RE.test(v);
}

function stripControlChars(input: string, preserveNewlines: boolean): string {
  const normalized = preserveNewlines ? input.replace(/\r\n?/g, "\n") : input;
  let out = "";
  for (let i = 0; i < normalized.length; i++) {
    const code = normalized.charCodeAt(i);
    if ((code < 0x20 || code === 0x7f) && !(preserveNewlines && code === 0x0a)) {
      out += " ";
    } else {
      out += normalized[i];
    }
  }
  return out;
}

function field(v: unknown, n: number): string {
  return typeof v === "string" ? stripControlChars(v, false).slice(0, n) : "";
}

function multilineField(v: unknown, n: number): string {
  if (typeof v !== "string") return "";
  return stripControlChars(v, true).trim().slice(0, n);
}

function required(v: unknown, n: number): string {
  if (typeof v !== "string" || v.length < 1 || v.length > n) throw new HttpError(400);
  return field(v, n);
}

function optionalProfileField(v: unknown, n: number): string {
  return field(v, n).trim();
}

function validateTrackerBaseUrl(rawUrl: string): URL {
  const base = new URL(rawUrl);
  if (
    base.protocol !== "https:" ||
    base.username ||
    base.password ||
    base.pathname !== "/" ||
    base.search ||
    base.hash
  ) {
    throw new Error("bad_tracker_base_url");
  }
  return base;
}

function safeIssueUrl(v: unknown, trackerBaseUrl: string): string {
  if (v === undefined || v === null || v === "") return "";
  if (typeof v !== "string" || v.length > 500) throw new HttpError(400);
  let parsed: URL;
  let expectedOrigin: string;
  try {
    parsed = new URL(v);
    expectedOrigin = validateTrackerBaseUrl(trackerBaseUrl).origin;
  } catch {
    throw new HttpError(400);
  }
  if (parsed.protocol !== "https:" || parsed.origin !== expectedOrigin) {
    throw new HttpError(400);
  }
  return parsed.toString();
}

async function bytes(r: Request | Response, limit: number): Promise<Uint8Array> {
  const size = Number(r.headers.get("Content-Length"));
  if (Number.isFinite(size) && size > limit) throw new HttpError(413);
  if (!r.body) throw new HttpError(400);
  const reader = r.body.getReader();
  const parts: Uint8Array[] = [];
  let total = 0;
  async function readNext(): Promise<void> {
    const { done, value } = await reader.read();
    if (done) return;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel();
      throw new HttpError(413);
    }
    parts.push(value);
    return readNext();
  }
  try {
    await readNext();
  } finally {
    reader.releaseLock();
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

function objectFrom(raw: Uint8Array): Dict {
  try {
    const obj = record(JSON.parse(dec.decode(raw)));
    if (!obj) throw new Error("invalid");
    return obj;
  } catch {
    throw new HttpError(400);
  }
}

export async function equalSecret(given: string, expected: string): Promise<boolean> {
  if (!expected || given.length > 256) return false;
  const [a, b] = await Promise.all([
    crypto.subtle.digest("SHA-256", enc.encode(given)),
    crypto.subtle.digest("SHA-256", enc.encode(expected)),
  ]);
  return crypto.subtle.timingSafeEqual(a, b);
}

export async function verifyTracker(request: Request, raw: Uint8Array, env: Env): Promise<void> {
  const ts = request.headers.get("X-Gizmo-Timestamp") ?? "";
  const sig = request.headers.get("X-Gizmo-Signature") ?? "";
  if (
    !/^\d{10}$/.test(ts) ||
    Math.abs(Date.now() / 1000 - Number(ts)) > 300 ||
    !/^v1=[0-9a-f]{64}$/.test(sig) ||
    !env.TRACKER_HMAC_SECRET
  ) {
    throw new HttpError(401);
  }
  const prefix = enc.encode(ts + ".");
  const message = new Uint8Array(prefix.length + raw.length);
  message.set(prefix);
  message.set(raw, prefix.length);
  const signature = new Uint8Array(32);
  for (let i = 0; i < 32; i++) {
    signature[i] = Number.parseInt(sig.slice(3 + 2 * i, 5 + 2 * i), 16);
  }
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode(env.TRACKER_HMAC_SECRET),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["verify"]
  );
  if (!(await crypto.subtle.verify("HMAC", key, signature, message))) {
    throw new HttpError(401);
  }
}

// Атомарный захват; повтор готового события не вызывает Telegram повторно.
export async function once(env: Env, id: string, work: () => Promise<FinalState>): Promise<FinalState> {
  const now = Date.now();
  const token = crypto.randomUUID();
  const claim = await env.DB.prepare(
    `
    INSERT INTO receipts(id,state,lease_token,lease_until,updated_at)
    VALUES (?,'pending',?,?,?)
    ON CONFLICT(id) DO UPDATE SET lease_token=excluded.lease_token,
      lease_until=excluded.lease_until, updated_at=excluded.updated_at
    WHERE receipts.state='pending' AND receipts.lease_until<=?
  `
  )
    .bind(id, token, now + LEASE_MS, now, now)
    .run();

  if (claim.meta.changes !== 1) {
    const row = await env.DB.prepare("SELECT state FROM receipts WHERE id=?").bind(id).first<{ state: string }>();
    if (row?.state === "sent" || row?.state === "dead") return row.state;
    throw new HttpError(503, 5);
  }

  let outcome: FinalState;
  try {
    outcome = await work();
  } catch (err) {
    // Временная ошибка: освобождаем lease; при сбое D1 она истечёт сама.
    try {
      await env.DB.prepare(
        `UPDATE receipts SET lease_until=0,updated_at=?
        WHERE id=? AND lease_token=? AND state='pending'`
      )
        .bind(Date.now(), id, token)
        .run();
    } catch {
      console.warn("lease_release_failed");
    }
    throw err;
  }

  // Если после sendMessage не удалось сохранить результат, lease остаётся до истечения.
  const done = await env.DB.prepare(
    `UPDATE receipts SET state=?,lease_until=0,updated_at=?
    WHERE id=? AND lease_token=? AND state='pending'`
  )
    .bind(outcome, Date.now(), id, token)
    .run();
  if (done.meta.changes !== 1) throw new HttpError(503, 5);
  return outcome;
}

async function callTelegramApi(env: Env, method: string, payload?: Dict): Promise<Dict> {
  if (!env.BOT_TOKEN) throw new HttpError(503);
  let response: Response;
  try {
    response = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
      method: "POST",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload ?? {}),
      signal: AbortSignal.timeout(8000),
    });
  } catch {
    throw new HttpError(503);
  }
  let data: Dict | null = null;
  try {
    data = objectFrom(await bytes(response, 32 * 1024));
  } catch {
    /* invalid upstream response */
  }
  if (response.ok && data?.ok === true) {
    return data;
  }
  const code = typeof data?.error_code === "number" ? data.error_code : response.status;
  if (code === 429) {
    const retry = record(data?.parameters)?.retry_after;
    throw new HttpError(429, positiveId(retry) ? retry : 30);
  }
  if (data?.ok === false && (code === 400 || code === 403)) {
    console.warn("telegram_api_permanent", method, code);
    const err = new HttpError(422);
    err.message = typeof data.description === "string" ? data.description.slice(0, 200) : `telegram_${code}`;
    throw err;
  }
  console.warn("telegram_api_failed", method, code);
  throw new HttpError(503);
}

async function sendMessage(env: Env, chatId: number, text: string): Promise<FinalState> {
  if (!env.BOT_TOKEN) throw new HttpError(503);
  // Нет parse_mode: пользовательские заголовки не интерпретируются как HTML/Markdown.
  let response: Response;
  try {
    response = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendMessage`, {
      method: "POST",
      redirect: "error",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        chat_id: chatId,
        text: text.slice(0, 3800),
        link_preview_options: { is_disabled: true },
      }),
      signal: AbortSignal.timeout(8000),
    });
  } catch {
    throw new HttpError(503);
  }
  let data: Dict | null = null;
  try {
    data = objectFrom(await bytes(response, 32 * 1024));
  } catch {
    /* invalid upstream response */
  }
  if (response.ok && data?.ok === true) return "sent";
  const code = typeof data?.error_code === "number" ? data.error_code : response.status;
  if (code === 429) {
    const retry = record(data?.parameters)?.retry_after;
    throw new HttpError(429, positiveId(retry) ? retry : 30);
  }
  if (data?.ok === false && (code === 400 || code === 403)) {
    console.warn("telegram_delivery_permanent", code);
    return "dead";
  }
  // 401, неожиданный ответ, 5xx: ошибка конфигурации или временный сбой.
  console.warn("telegram_delivery_failed", code);
  throw new HttpError(503);
}

function resolveActionUrl(env: Env): URL {
  const base = validateTrackerBaseUrl(env.TRACKER_BASE_URL);
  const rawPath = (env.TRACKER_ACTION_PATH ?? DEFAULT_ACTION_PATH).trim() || DEFAULT_ACTION_PATH;
  if (!rawPath.startsWith("/") || rawPath.startsWith("//") || rawPath.includes("..") || rawPath.includes("://")) {
    throw new Error("bad_action_path");
  }
  const target = new URL(rawPath, base);
  if (target.origin !== base.origin) {
    throw new Error("bad_action_origin");
  }
  return target;
}

async function trackerAction(env: Env, id: number, body: Dict): Promise<Dict> {
  try {
    if (!env.TRACKER_API_KEY) throw new Error("missing_api_key");
    const actionUrl = resolveActionUrl(env);
    const response = await fetch(actionUrl, {
      method: "POST",
      redirect: "error",
      signal: AbortSignal.timeout(6000),
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${env.TRACKER_API_KEY}`,
        "Idempotency-Key": `tg:${id}`,
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      console.warn("tracker_http_error", response.status);
      await response.body?.cancel();
      throw new Error("upstream");
    }
    return objectFrom(await bytes(response, 32 * 1024));
  } catch {
    throw new HttpError(503);
  }
}

function issueLine(value: unknown): string {
  const issue = record(value);
  if (!issue || !isKey(issue.key) || typeof issue.title !== "string" || typeof issue.status !== "string") {
    throw new HttpError(503);
  }
  return `${issue.key} · ${field(issue.status, 60)}\n${field(issue.title, 160)}`;
}

export function formatAction(action: string, result: Dict): string {
  switch (result.kind) {
    case "linked":
      if (action === "link") {
        return (
          "Telegram подключён к Gizmo.\n\n" +
          "Доступные команды: /tasks, /issue WEB-123, /status, /resume, /pause, /unlink, /help"
        );
      }
      break;
    case "unlinked":
      if (action === "unlink") return "Telegram отключён. Уведомления остановлены.";
      break;
    case "invalid_code":
      if (action === "link") return "Код недействителен или истёк. Создайте новый в настройках Gizmo.";
      break;
    case "not_linked":
      return "Сначала подключите Telegram в настройках профиля Gizmo.";
    case "not_found":
      if (action === "get_issue") return "Задача не найдена или недоступна.";
      break;
    case "issue":
      if (action === "get_issue") return issueLine(result.issue);
      break;
    case "issues":
      if (action === "list_issues" && Array.isArray(result.issues) && result.issues.length <= 10) {
        return result.issues.length
          ? "Мои задачи:\n\n" + result.issues.map(issueLine).join("\n\n")
          : "Нет назначенных задач.";
      }
      break;
    case "status":
      if (action === "status") {
        const account = field(result.account, 120) || "Gizmo";
        const enabled = result.enabled === true;
        const mode = result.delivery_mode === "immediate" ? "Мгновенно" : "Сводка (каждые 5 мин)";
        const events = Array.isArray(result.active_events)
          ? result.active_events
              .filter((e): e is string => typeof e === "string")
              .slice(0, 12)
              .map((e) => field(e, 40))
          : [];
        return (
          `Аккаунт: ${account}\n` +
          `Уведомления: ${enabled ? "Включены" : "Выключены"}\n` +
          `Режим доставки: ${mode}\n` +
          `Активные события (${events.length}): ${events.length ? events.join(", ") : "нет"}`
        );
      }
      break;
    case "paused":
      if (action === "pause") return "Уведомления в Telegram приостановлены. Для включения отправьте /resume.";
      break;
    case "resumed":
      if (action === "resume") return "Уведомления в Telegram включены согласно вашим настройкам в Gizmo.";
      break;
  }
  throw new HttpError(503);
}

export function formatTrackerEvent(event: Dict, trackerBaseUrl: string): string {
  const type = event.type as string;
  const issueLabel = ISSUE_REQUIRED_EVENT_LABELS[type];
  const generalLabel = GENERAL_EVENT_LABELS[type];
  const label = issueLabel ?? generalLabel;
  if (!label) throw new HttpError(400);

  if (issueLabel) {
    if (!isKey(event.issue_key)) throw new HttpError(400);
  } else if (
    event.issue_key !== undefined &&
    event.issue_key !== null &&
    event.issue_key !== "" &&
    !isKey(event.issue_key)
  ) {
    throw new HttpError(400);
  }

  const issueKey = typeof event.issue_key === "string" && event.issue_key ? event.issue_key : "";
  const title = event.title === undefined || event.title === null ? "" : required(event.title, 160);
  const status = event.status === undefined || event.status === null ? "" : required(event.status, 60);
  const details = event.details === undefined || event.details === null ? "" : multilineField(event.details, 1200);
  const issueUrl = safeIssueUrl(event.issue_url, trackerBaseUrl);

  return [label, issueKey, title, status && `Статус: ${status}`, details, issueUrl && `Открыть: ${issueUrl}`]
    .filter(Boolean)
    .join("\n");
}

async function telegram(request: Request, env: Env): Promise<Response> {
  if (!(await equalSecret(request.headers.get("X-Telegram-Bot-Api-Secret-Token") ?? "", env.TELEGRAM_WEBHOOK_SECRET))) {
    throw new HttpError(401);
  }
  const update = objectFrom(await bytes(request, 64 * 1024));
  const id = update.update_id;
  if (!Number.isSafeInteger(id) || typeof id !== "number" || id < 0) throw new HttpError(400);

  const msg = record(update.message);
  const chat = record(msg?.chat);
  const from = record(msg?.from);
  if (
    !chat ||
    !from ||
    chat.type !== "private" ||
    from.is_bot === true ||
    !positiveId(chat.id) ||
    !positiveId(from.id) ||
    chat.id !== from.id ||
    typeof msg?.text !== "string" ||
    !msg.text.startsWith("/")
  ) {
    return reply(200, { ok: true });
  }

  const chatId = chat.id;
  const parts = msg.text.trim().split(/\s+/);
  const command = parts[0].split("@")[0].toLowerCase();
  const arg = parts[1] ?? "";

  await once(env, `tg:${id}`, async () => {
    let result: string;
    let action: string | null = null;
    let extra: Dict = {};

    if (command === "/start" && arg) {
      if (LINK_CODE_RE.test(arg) && parts.length === 2) {
        action = "link";
        extra = {
          code: arg,
          telegram_username: optionalProfileField(from.username, 255),
          first_name: optionalProfileField(from.first_name, 255),
          last_name: optionalProfileField(from.last_name, 255),
          language_code: optionalProfileField(from.language_code, 16),
        };
      }
      result = "Некорректная ссылка. Получите новый код в Gizmo.";
    } else if (command === "/tasks") {
      action = "list_issues";
      result = "";
    } else if (command === "/issue") {
      const issueKey = arg.toUpperCase();
      if (parts.length === 2 && isKey(issueKey)) {
        action = "get_issue";
        extra = { issue_key: issueKey };
      }
      result = "Использование: /issue WEB-123";
    } else if (command === "/status") {
      action = "status";
      result = "";
    } else if (command === "/pause") {
      action = "pause";
      result = "";
    } else if (command === "/resume") {
      action = "resume";
      result = "";
    } else if (command === "/unlink") {
      action = "unlink";
      result = "";
    } else {
      result = HELP;
    }

    if (action) {
      const data = await trackerAction(env, id, {
        telegram_user_id: chatId,
        chat_id: chatId,
        update_id: id,
        action,
        ...extra,
      });
      result = formatAction(action, data);
    }
    return sendMessage(env, chatId, result);
  });

  // При окончательной ошибке доставки ответа повтор входящего update уже не поможет.
  return reply(200, { ok: true });
}

async function tracker(request: Request, env: Env): Promise<Response> {
  const raw = await bytes(request, 16 * 1024);
  await verifyTracker(request, raw, env);
  const event = objectFrom(raw);
  const id = event.delivery_id;
  const type = event.type;
  if (
    typeof id !== "string" ||
    !UUID_V4_RE.test(id) ||
    typeof type !== "string" ||
    (!Object.hasOwn(ISSUE_REQUIRED_EVENT_LABELS, type) && !Object.hasOwn(GENERAL_EVENT_LABELS, type)) ||
    !positiveId(event.chat_id)
  ) {
    throw new HttpError(400);
  }
  const chatId = event.chat_id;
  const text = formatTrackerEvent(event, env.TRACKER_BASE_URL);
  const state = await once(env, `evt:${id}`, () => sendMessage(env, chatId, text));
  return state === "sent" ? reply(200, { status: "sent" }) : reply(422, { status: "dead" });
}

async function fetchBotAndWebhookInfo(env: Env): Promise<{ bot: Dict; webhook: Dict }> {
  const [meResp, whResp] = await Promise.all([callTelegramApi(env, "getMe"), callTelegramApi(env, "getWebhookInfo")]);
  const me = record(meResp.result) ?? {};
  const wh = record(whResp.result) ?? {};
  return {
    bot: {
      id: typeof me.id === "number" ? me.id : null,
      username: typeof me.username === "string" ? me.username : "",
      first_name: typeof me.first_name === "string" ? me.first_name : "",
      can_join_groups: Boolean(me.can_join_groups),
    },
    webhook: {
      url: typeof wh.url === "string" ? wh.url : "",
      pending_update_count: typeof wh.pending_update_count === "number" ? wh.pending_update_count : 0,
      last_error_message: typeof wh.last_error_message === "string" ? wh.last_error_message : "",
    },
  };
}

async function trackerVerify(request: Request, env: Env): Promise<Response> {
  const raw = await bytes(request, 16 * 1024);
  await verifyTracker(request, raw, env);
  if (raw.byteLength > 0) {
    objectFrom(raw);
  }
  const info = await fetchBotAndWebhookInfo(env);
  return reply(200, { ok: true, ...info });
}

const BOT_COMMANDS = [
  { command: "start", description: "Привязать аккаунт Gizmo" },
  { command: "tasks", description: "Мои назначенные задачи" },
  { command: "issue", description: "Карточка задачи (например /issue WEB-123)" },
  { command: "status", description: "Статус привязки и уведомлений" },
  { command: "pause", description: "Приостановить уведомления" },
  { command: "resume", description: "Возобновить уведомления" },
  { command: "unlink", description: "Отключить Telegram" },
  { command: "help", description: "Справка по командам" },
];

async function trackerRegisterWebhook(request: Request, env: Env): Promise<Response> {
  const raw = await bytes(request, 16 * 1024);
  await verifyTracker(request, raw, env);
  if (raw.byteLength > 0) {
    objectFrom(raw);
  }
  if (!env.TELEGRAM_WEBHOOK_SECRET) throw new HttpError(503);
  const webhookUrl = new URL("/webhooks/telegram", request.url).toString();
  await callTelegramApi(env, "setWebhook", {
    url: webhookUrl,
    secret_token: env.TELEGRAM_WEBHOOK_SECRET,
    allowed_updates: ["message"],
    max_connections: 10,
    drop_pending_updates: false,
  });
  await callTelegramApi(env, "setMyCommands", { commands: BOT_COMMANDS });
  const info = await fetchBotAndWebhookInfo(env);
  return reply(200, { ok: true, ...info });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const path = new URL(request.url).pathname;
    if (path === "/health") {
      return request.method === "GET" ? reply(200, { ok: true }) : reply(405, { error: "method" });
    }
    if (
      path !== "/webhooks/telegram" &&
      path !== "/webhooks/tracker" &&
      path !== "/webhooks/tracker/verify" &&
      path !== "/webhooks/tracker/register-webhook"
    ) {
      return reply(404, { error: "not_found" });
    }
    if (request.method !== "POST") return reply(405, { error: "method" });
    if (request.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase() !== "application/json") {
      return reply(415, { error: "content_type" });
    }
    try {
      if (path === "/webhooks/telegram") return await telegram(request, env);
      if (path === "/webhooks/tracker") return await tracker(request, env);
      if (path === "/webhooks/tracker/verify") return await trackerVerify(request, env);
      return await trackerRegisterWebhook(request, env);
    } catch (err) {
      // Не логируем Error.message, URL upstream, body, токены и link-коды.
      const status = err instanceof HttpError ? err.status : 503;
      if (status >= 500) console.warn("worker_failure", path, status);
      return reply(
        status,
        { error: status >= 500 ? "temporary_failure" : "request_failed" },
        err instanceof HttpError ? err.retryAfter : undefined
      );
    }
  },

  async scheduled(_controller: ScheduledController, env: Env): Promise<void> {
    // Ограниченная очистка; если backlog > 10k/день, увеличить число безопасных батчей.
    await env.DB.prepare(
      `DELETE FROM receipts WHERE id IN (
      SELECT id FROM receipts WHERE updated_at<? ORDER BY updated_at LIMIT 10000
    )`
    )
      .bind(Date.now() - 14 * DAY_MS)
      .run();
  },
} satisfies ExportedHandler<Env>;
