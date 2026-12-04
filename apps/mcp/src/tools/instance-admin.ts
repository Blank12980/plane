import { z } from "zod";

import { ToolInputError } from "../context";
import { DESTRUCTIVE, IDEMPOTENT_WRITE, READ_ONLY, WRITE, defineTool } from "./define";

const superAdminNote =
  "Requires Instance Super Administrator (role 20) with an unbound API token carrying the explicit 'instance:admin' scope.";

export const instanceAdminTools = [
  defineTool({
    name: "get_instance_settings",
    title: "Get instance settings",
    description: `Returns core instance metadata and safe authentication/signup flags. ${superAdminNote}`,
    scope: "instance:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/instance/"),
  }),
  defineTool({
    name: "update_instance_settings",
    title: "Update instance settings",
    description: `Updates instance metadata (instance_name, is_telemetry_enabled, whitelist_emails) and safe boolean flags (ENABLE_SIGNUP, DISABLE_WORKSPACE_CREATION, ENABLE_EMAIL_PASSWORD, ENABLE_MAGIC_LINK_LOGIN, IS_INTERCOM_ENABLED). ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      instance_name: z.string().min(1).max(255).optional(),
      is_telemetry_enabled: z.boolean().optional(),
      whitelist_emails: z.string().max(5000).nullable().optional(),
      flags: z
        .object({
          ENABLE_SIGNUP: z.boolean().optional(),
          DISABLE_WORKSPACE_CREATION: z.boolean().optional(),
          ENABLE_EMAIL_PASSWORD: z.boolean().optional(),
          ENABLE_MAGIC_LINK_LOGIN: z.boolean().optional(),
          IS_INTERCOM_ENABLED: z.boolean().optional(),
        })
        .strict()
        .optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const body: Record<string, unknown> = {};
      if (args.instance_name !== undefined) body.instance_name = args.instance_name;
      if (args.is_telemetry_enabled !== undefined) body.is_telemetry_enabled = args.is_telemetry_enabled;
      if (args.whitelist_emails !== undefined) body.whitelist_emails = args.whitelist_emails;
      if (args.flags !== undefined) body.flags = args.flags;
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one instance setting to update.");
      }
      return ctx.api.patch("/instance/", body);
    },
  }),
  defineTool({
    name: "get_smtp_settings",
    title: "Get SMTP & email notification settings",
    description: `Returns SMTP configuration (password always masked as has_password), user email notification policy, and 24h stats. ${superAdminNote}`,
    scope: "instance:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/instance/smtp/"),
  }),
  defineTool({
    name: "update_smtp_settings",
    title: "Update SMTP & email notification settings",
    description: `Updates SMTP server parameters (password is write-only and encrypted) and/or instance-wide email notification policy. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      enable_smtp: z.boolean().optional(),
      email_host: z.string().max(255).optional(),
      email_port: z.number().int().min(1).max(65535).optional(),
      email_host_user: z.string().max(255).optional(),
      email_host_password: z.string().max(512).optional().describe("Write-only SMTP password; encrypted at rest"),
      clear_email_password: z.boolean().optional().describe("Set true to clear the stored SMTP password"),
      email_from: z.string().max(255).optional(),
      email_use_tls: z.boolean().optional(),
      email_use_ssl: z.boolean().optional(),
      enabled: z.boolean().optional().describe("Master switch for user email notifications"),
      default_user_enabled: z.boolean().optional().describe("Default email notification setting for new users"),
      allow_immediate_delivery: z.boolean().optional(),
      batch_interval_minutes: z.number().int().min(1).max(60).optional(),
      include_comment_body: z.boolean().optional(),
      rate_limit_per_user_per_hour: z.number().int().min(1).max(1000).optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const body: Record<string, unknown> = {};
      for (const key of [
        "enable_smtp",
        "email_host",
        "email_port",
        "email_host_user",
        "email_host_password",
        "clear_email_password",
        "email_from",
        "email_use_tls",
        "email_use_ssl",
        "enabled",
        "default_user_enabled",
        "allow_immediate_delivery",
        "batch_interval_minutes",
        "include_comment_body",
        "rate_limit_per_user_per_hour",
      ] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one SMTP or email notification field to update.");
      }
      return ctx.api.patch("/instance/smtp/", body);
    },
  }),
  defineTool({
    name: "send_test_smtp_email",
    title: "Send test SMTP email",
    description: `Sends a test email using the configured SMTP server to verify connectivity. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      receiver_email: z.string().email().max(255),
    },
    annotations: { ...WRITE, openWorldHint: true },
    run: async (args, ctx) => ctx.api.post("/instance/smtp/test/", { receiver_email: args.receiver_email }),
  }),
  defineTool({
    name: "get_telegram_settings",
    title: "Get Telegram bot & notification settings",
    description: `Returns Telegram bot settings (token and proxy URL always masked), delivery mode, webhook status, notification policy, and 24h stats. ${superAdminNote}`,
    scope: "instance:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/instance/telegram/"),
  }),
  defineTool({
    name: "update_telegram_settings",
    title: "Update Telegram bot & notification settings",
    description: `Configures the Telegram bot (token is verified via getMe and encrypted at rest) and instance-wide Telegram notification policy. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      enabled: z.boolean().optional(),
      bot_token: z.string().max(256).optional().describe("Write-only @BotFather token; verified and encrypted"),
      clear_bot_token: z.boolean().optional(),
      proxy_url: z
        .string()
        .max(512)
        .optional()
        .describe(
          "Write-only HTTPS/HTTP/SOCKS5 proxy URL used exclusively for Telegram Bot API (https://, http://, socks5://, socks5h://); encrypted at rest"
        ),
      clear_proxy_url: z.boolean().optional(),
      delivery_mode: z.enum(["webhook", "polling", "cloudflare_worker"]).optional(),
      worker_url: z.string().max(500).optional().describe("Cloudflare Worker HTTPS origin URL"),
      worker_api_key: z.string().max(256).optional().describe("Write-only Bearer key for Worker -> Gizmo"),
      clear_worker_api_key: z.boolean().optional(),
      worker_hmac_secret: z.string().max(256).optional().describe("Write-only HMAC-SHA256 secret for Gizmo -> Worker"),
      clear_worker_hmac_secret: z.boolean().optional(),
      bot_username: z.string().max(128).optional(),
      bot_display_name: z.string().max(255).optional(),
      default_user_enabled: z
        .boolean()
        .optional()
        .describe("Default Telegram opt-in for new users (recommended: false)"),
      allow_user_linking: z.boolean().optional(),
      allow_immediate_delivery: z.boolean().optional(),
      include_comment_body_allowed: z.boolean().optional(),
      rate_limit_per_user_per_minute: z.number().int().min(1).max(60).optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const body: Record<string, unknown> = {};
      for (const key of [
        "enabled",
        "bot_token",
        "clear_bot_token",
        "proxy_url",
        "clear_proxy_url",
        "delivery_mode",
        "worker_url",
        "worker_api_key",
        "clear_worker_api_key",
        "worker_hmac_secret",
        "clear_worker_hmac_secret",
        "bot_username",
        "bot_display_name",
        "default_user_enabled",
        "allow_user_linking",
        "allow_immediate_delivery",
        "include_comment_body_allowed",
        "rate_limit_per_user_per_minute",
      ] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one Telegram setting field to update.");
      }
      return ctx.api.patch("/instance/telegram/", body);
    },
  }),
  defineTool({
    name: "verify_telegram_bot",
    title: "Verify Telegram bot connectivity",
    description: `Checks the saved (or provided) Telegram bot token and optional proxy against Telegram's getMe and getWebhookInfo APIs (updates cached bot username/name when verifying the saved token). ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      bot_token: z.string().max(256).optional(),
      proxy_url: z
        .string()
        .max(512)
        .optional()
        .describe("Optional candidate HTTPS/HTTP/SOCKS5 proxy URL to test before saving"),
      clear_proxy_url: z.boolean().optional().describe("If true, test direct connection without saved proxy"),
    },
    annotations: { ...IDEMPOTENT_WRITE, openWorldHint: true },
    run: async (args, ctx) => {
      const body: Record<string, unknown> = {};
      if (args.bot_token) body.bot_token = args.bot_token;
      if (args.proxy_url) body.proxy_url = args.proxy_url;
      if (args.clear_proxy_url) body.clear_proxy_url = true;
      return ctx.api.post("/instance/telegram/verify/", body);
    },
  }),
  defineTool({
    name: "manage_telegram_webhook",
    title: "Register or delete Telegram webhook",
    description: `Registers (HTTPS + SSRF-checked with auto-generated secret header) or deletes the Telegram bot webhook. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      action: z.enum(["register", "delete"]),
      webhook_url: z
        .string()
        .url()
        .max(500)
        .optional()
        .describe("Optional override HTTPS URL ending in /api/integrations/telegram/webhook/"),
    },
    annotations: { ...WRITE, openWorldHint: true },
    run: async (args, ctx) => {
      if (args.action === "delete") {
        return ctx.api.delete("/instance/telegram/webhook/");
      }
      return ctx.api.post("/instance/telegram/webhook/", args.webhook_url ? { webhook_url: args.webhook_url } : {});
    },
  }),
  defineTool({
    name: "list_telegram_links",
    title: "List Telegram-linked users",
    description: `Lists all users on the instance who have linked a Telegram account. ${superAdminNote}`,
    scope: "instance:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/instance/telegram/links/"),
  }),
  defineTool({
    name: "unlink_user_telegram",
    title: "Unlink a user's Telegram account",
    description: `Removes a user's Telegram link and disables their Telegram notifications. Requires confirm: true. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      link_id: z.string().uuid().describe("UserTelegramLink UUID from list_telegram_links"),
      confirm: z.literal(true),
    },
    annotations: DESTRUCTIVE,
    run: async (args, ctx) => {
      await ctx.api.delete(`/instance/telegram/links/${args.link_id}/`);
      return { unlinked: true, link_id: args.link_id };
    },
  }),
  defineTool({
    name: "get_mcp_settings",
    title: "Get MCP policy settings",
    description: `Returns the instance-wide MCP policy (enabled, allowed_scopes, OAuth, token TTL, rate limit). ${superAdminNote}`,
    scope: "instance:admin",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/instance/mcp/"),
  }),
  defineTool({
    name: "update_mcp_settings",
    title: "Update MCP policy settings",
    description: `Updates the instance-wide MCP policy. Disabling MCP (enabled: false) requires confirm_disable_mcp: true to prevent accidental self-lockout. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      enabled: z.boolean().optional(),
      confirm_disable_mcp: z.boolean().optional().describe("Must be true when setting enabled: false"),
      allow_user_tokens: z.boolean().optional(),
      allow_all_workspaces: z.boolean().optional(),
      allow_oauth: z.boolean().optional(),
      allowed_scopes: z.array(z.string()).optional(),
      max_token_days: z.number().int().min(0).max(3650).optional(),
      default_rate_limit: z.string().max(32).optional().describe("e.g. 120/min"),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      if (args.enabled === false && args.confirm_disable_mcp !== true) {
        throw new ToolInputError("Disabling MCP requires confirm_disable_mcp: true.");
      }
      const body: Record<string, unknown> = {};
      for (const key of [
        "enabled",
        "allow_user_tokens",
        "allow_all_workspaces",
        "allow_oauth",
        "allowed_scopes",
        "max_token_days",
        "default_rate_limit",
      ] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one MCP policy field to update.");
      }
      return ctx.api.patch("/instance/mcp/", body);
    },
  }),
  defineTool({
    name: "admin_list_workspaces",
    title: "List all instance workspaces",
    description: `Lists all workspaces across the entire instance (optionally filtered by search). ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      search: z.string().max(100).optional(),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => ctx.api.get("/instance/workspaces/", { search: args.search }),
  }),
  defineTool({
    name: "admin_manage_workspace",
    title: "Create, update, or delete an instance workspace",
    description: `Creates, updates, or deletes any workspace on the instance. Deleting requires confirm: true. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      action: z.enum(["create", "update", "delete"]),
      workspace_id: z.string().uuid().optional().describe("Required for update and delete"),
      name: z.string().min(1).max(80).optional(),
      slug: z.string().min(2).max(48).optional().describe("Required for create"),
      organization_size: z.string().max(20).nullable().optional(),
      timezone: z.string().max(100).optional(),
      owner_id: z.string().uuid().optional().describe("Optional owner UUID on create (defaults to caller)"),
      confirm: z.boolean().optional().describe("Must be true when action is 'delete'"),
    },
    annotations: WRITE,
    run: async (args, ctx) => {
      if (args.action === "create") {
        if (!args.name || !args.slug) {
          throw new ToolInputError("Both name and slug are required to create a workspace.");
        }
        return ctx.api.post("/instance/workspaces/", {
          name: args.name,
          slug: args.slug,
          organization_size: args.organization_size,
          timezone: args.timezone,
          owner_id: args.owner_id,
        });
      }
      if (!args.workspace_id) {
        throw new ToolInputError("workspace_id is required for update or delete.");
      }
      if (args.action === "delete") {
        if (args.confirm !== true) {
          throw new ToolInputError("Deleting a workspace requires confirm: true.");
        }
        await ctx.api.delete(`/instance/workspaces/${args.workspace_id}/`);
        return { deleted: true, workspace_id: args.workspace_id };
      }
      const body: Record<string, unknown> = {};
      if (args.name !== undefined) body.name = args.name;
      if (args.organization_size !== undefined) body.organization_size = args.organization_size;
      if (args.timezone !== undefined) body.timezone = args.timezone;
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one field to update: name, organization_size, or timezone.");
      }
      return ctx.api.patch(`/instance/workspaces/${args.workspace_id}/`, body);
    },
  }),
  defineTool({
    name: "admin_manage_workspace_members",
    title: "Manage members of any instance workspace",
    description: `Lists, adds, updates roles (5=Guest, 15=Member, 20=Admin), or removes members of any workspace on the instance. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      action: z.enum(["list", "add", "update_role", "remove"]),
      workspace_id: z.string().uuid(),
      user_id: z.string().uuid().optional().describe("Required for action='add'"),
      membership_id: z.string().uuid().optional().describe("Required for action='update_role' and 'remove'"),
      role: z.union([z.literal(5), z.literal(15), z.literal(20)]).optional(),
      confirm: z.boolean().optional().describe("Must be true when action is 'remove'"),
    },
    annotations: WRITE,
    run: async (args, ctx) => {
      const base = `/instance/workspaces/${args.workspace_id}/members/`;
      if (args.action === "list") return ctx.api.get(base);
      if (args.action === "add") {
        if (!args.user_id) throw new ToolInputError("user_id is required to add a member.");
        return ctx.api.post(base, { user_id: args.user_id, role: args.role ?? 15 });
      }
      if (!args.membership_id) throw new ToolInputError("membership_id is required for update_role or remove.");
      if (args.action === "update_role") {
        if (args.role === undefined) throw new ToolInputError("role (5, 15, or 20) is required.");
        return ctx.api.patch(`${base}${args.membership_id}/`, { role: args.role });
      }
      if (args.confirm !== true) {
        throw new ToolInputError("Removing a workspace member requires confirm: true.");
      }
      await ctx.api.delete(`${base}${args.membership_id}/`);
      return { removed: true, membership_id: args.membership_id };
    },
  }),
  defineTool({
    name: "admin_list_users",
    title: "List instance users",
    description: `Lists non-bot users on the instance (optionally filtered by email or name). Never exposes passwords or tokens. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      search: z.string().max(100).optional(),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => ctx.api.get("/instance/users/", { search: args.search }),
  }),
  defineTool({
    name: "admin_update_user",
    title: "Update an instance user",
    description: `Updates a user's display/first/last name or active status. Deactivating a user requires confirm_deactivate: true and cannot deactivate yourself or the last super admin. ${superAdminNote}`,
    scope: "instance:admin",
    input: {
      user_id: z.string().uuid(),
      display_name: z.string().max(255).optional(),
      first_name: z.string().max(255).optional(),
      last_name: z.string().max(255).optional(),
      is_active: z.boolean().optional(),
      confirm_deactivate: z.boolean().optional().describe("Must be true when setting is_active: false"),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      if (args.is_active === false && args.confirm_deactivate !== true) {
        throw new ToolInputError("Deactivating a user requires confirm_deactivate: true.");
      }
      const body: Record<string, unknown> = {};
      if (args.display_name !== undefined) body.display_name = args.display_name;
      if (args.first_name !== undefined) body.first_name = args.first_name;
      if (args.last_name !== undefined) body.last_name = args.last_name;
      if (args.is_active !== undefined) body.is_active = args.is_active;
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one user field to update.");
      }
      return ctx.api.patch(`/instance/users/${args.user_id}/`, body);
    },
  }),
];
