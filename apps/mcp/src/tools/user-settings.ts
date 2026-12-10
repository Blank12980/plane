import { z } from "zod";

import { ToolInputError } from "../context";
import { isUuid } from "../helpers";
import { DESTRUCTIVE, IDEMPOTENT_WRITE, READ_ONLY, WRITE, defineTool } from "./define";

const eventBooleansSchema = z
  .object({
    property_change: z.boolean().optional(),
    state_change: z.boolean().optional(),
    issue_completed: z.boolean().optional(),
    comment: z.boolean().optional(),
    mention: z.boolean().optional(),
    assigned: z.boolean().optional(),
    time_budget: z.boolean().optional(),
  })
  .strict();

const relationBooleansSchema = z
  .object({
    created: z.boolean().optional(),
    assigned: z.boolean().optional(),
    subscribed: z.boolean().optional(),
    mentioned: z.boolean().optional(),
  })
  .strict();

const hhmmSchema = z.string().regex(/^([01]\d|2[0-3]):([0-5]\d)$/, "Use 24-hour HH:MM format");

const quietHoursSchema = z
  .object({
    enabled: z.boolean().optional(),
    start: hhmmSchema.optional(),
    end: hhmmSchema.optional(),
    mute: z.boolean().optional().describe("true = suppress during quiet hours; false = defer until quiet hours end"),
  })
  .strict();

const scopeOverrideSchema = z
  .object({
    enabled: z.boolean(),
    events: eventBooleansSchema.optional(),
  })
  .strict();

const baseChannelPatchSchema = {
  events: eventBooleansSchema.optional(),
  relations: relationBooleansSchema.optional(),
  delivery_mode: z.enum(["immediate", "batched"]).optional(),
  quiet_hours: quietHoursSchema.optional(),
  muted_workspace_ids: z.array(z.string().uuid()).max(200).optional(),
  muted_project_ids: z.array(z.string().uuid()).max(200).optional(),
  // Avoid z.string().uuid() keys here so JSON Schema does not emit `propertyNames` (rejected by strict clients).
  workspace_overrides: z
    .record(z.string(), scopeOverrideSchema)
    .optional()
    .describe("Map of workspace UUID to { enabled, events? }"),
  project_overrides: z
    .record(z.string(), scopeOverrideSchema)
    .optional()
    .describe("Map of project UUID to { enabled, events? }"),
};

function assertUuidOverrideKeys(channel: Record<string, unknown> | undefined, channelName: string) {
  if (!channel) return;
  for (const field of ["workspace_overrides", "project_overrides"] as const) {
    const map = channel[field];
    if (map && typeof map === "object") {
      for (const key of Object.keys(map)) {
        if (!isUuid(key)) {
          throw new ToolInputError(`Invalid UUID key "${key}" in ${channelName}.${field}.`);
        }
      }
    }
  }
}

const emailChannelPatchSchema = z.object(baseChannelPatchSchema).strict();

const telegramChannelPatchSchema = z
  .object({
    ...baseChannelPatchSchema,
    include_comment_body: z.boolean().optional(),
    include_link: z.boolean().optional(),
  })
  .strict();

export const userSettingsTools = [
  defineTool({
    name: "get_my_settings",
    title: "Get my profile & settings",
    description:
      "Returns the authenticated user's own profile and account settings (first_name, last_name, display_name, username, avatar_url, user_timezone, language, theme, start_of_the_week, role, use_case, notification_view_mode, is_app_rail_docked). Updating them requires update_my_settings with scope user:settings.",
    scope: "read",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/users/me/settings/"),
  }),
  defineTool({
    name: "update_my_settings",
    title: "Update my profile & settings",
    description:
      "Updates the authenticated user's own profile and account settings (first_name, last_name, display_name, user_timezone, language, theme, start_of_the_week, role, use_case, notification_view_mode, is_app_rail_docked).",
    scope: "user:settings",
    input: {
      first_name: z.string().max(255).optional(),
      last_name: z.string().max(255).optional(),
      display_name: z.string().min(1).max(255).optional(),
      user_timezone: z.string().max(100).optional().describe("IANA timezone, e.g. Europe/Moscow or UTC"),
      language: z.string().min(2).max(16).optional().describe("Locale code, e.g. ru or en"),
      theme: z
        .object({
          theme: z.enum(["light", "dark", "system", "custom", "light-contrast", "dark-contrast"]).optional(),
          primary: z.string().nullable().optional(),
          background: z.string().nullable().optional(),
          text: z.string().nullable().optional(),
          sidebarBackground: z.string().nullable().optional(),
          sidebarText: z.string().nullable().optional(),
          palette: z.string().max(64).nullable().optional(),
          darkPalette: z.boolean().optional(),
        })
        .strict()
        .optional(),
      start_of_the_week: z.number().int().min(0).max(6).optional().describe("0=Sunday .. 6=Saturday"),
      role: z.string().max(300).nullable().optional(),
      use_case: z.string().max(300).nullable().optional(),
      notification_view_mode: z.enum(["full", "compact"]).optional(),
      is_app_rail_docked: z.boolean().optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      const body: Record<string, unknown> = {};
      for (const key of [
        "first_name",
        "last_name",
        "display_name",
        "user_timezone",
        "language",
        "theme",
        "start_of_the_week",
        "role",
        "use_case",
        "notification_view_mode",
        "is_app_rail_docked",
      ] as const) {
        if (args[key] !== undefined) body[key] = args[key];
      }
      if (Object.keys(body).length === 0) {
        throw new ToolInputError("Provide at least one setting field to update.");
      }
      return ctx.api.patch("/users/me/settings/", body);
    },
  }),
  defineTool({
    name: "get_my_notifications",
    title: "Get my notification preferences",
    description:
      "Returns the authenticated user's Email (SMTP) and Telegram notification preferences, channel availability, and optionally accessible workspace/project IDs for scoped overrides. Changing preferences uses update_my_notifications (requires user:settings).",
    scope: "read",
    input: {
      include_scopes: z
        .boolean()
        .optional()
        .describe("When true, also returns accessible workspace and project UUIDs for mutes/overrides."),
    },
    annotations: READ_ONLY,
    run: async (args, ctx) => {
      const prefs = (await ctx.api.get<Record<string, unknown>>("/users/me/notification-preferences/")) ?? {};
      if (args.include_scopes) {
        const scopes = await ctx.api.get("/users/me/notification-scopes/");
        return { ...prefs, available_scopes: scopes };
      }
      return prefs;
    },
  }),
  defineTool({
    name: "update_my_notifications",
    title: "Update my notification preferences",
    description:
      "Flexibly configures the authenticated user's Email (SMTP) and Telegram notification rules: master switches, per-event toggles, relation filters, delivery mode (immediate/batched), quiet hours, and per-workspace/per-project mutes or overrides.",
    scope: "user:settings",
    input: {
      email_enabled: z.boolean().optional().describe("Master switch for Email (SMTP) notifications"),
      telegram_enabled: z.boolean().optional().describe("Master switch for Telegram notifications (OFF by default)"),
      email_preferences: emailChannelPatchSchema.optional(),
      telegram_preferences: telegramChannelPatchSchema.optional(),
    },
    annotations: IDEMPOTENT_WRITE,
    run: async (args, ctx) => {
      assertUuidOverrideKeys(args.email_preferences as Record<string, unknown> | undefined, "email_preferences");
      assertUuidOverrideKeys(args.telegram_preferences as Record<string, unknown> | undefined, "telegram_preferences");
      const body: Record<string, unknown> = {};
      if (args.email_enabled !== undefined) body.email_enabled = args.email_enabled;
      if (args.telegram_enabled !== undefined) body.telegram_enabled = args.telegram_enabled;
      if (args.email_preferences !== undefined) body.email_preferences = args.email_preferences;
      if (args.telegram_preferences !== undefined) body.telegram_preferences = args.telegram_preferences;
      if (Object.keys(body).length === 0) {
        throw new ToolInputError(
          "Provide at least one field: email_enabled, telegram_enabled, email_preferences, or telegram_preferences."
        );
      }
      return ctx.api.patch("/users/me/notification-preferences/", body);
    },
  }),
  defineTool({
    name: "get_my_telegram",
    title: "Get my Telegram link status",
    description:
      "Returns whether Telegram integration is enabled on the instance and whether the current user has linked a Telegram account. Linking/testing/unlinking requires user:settings.",
    scope: "read",
    input: {},
    annotations: READ_ONLY,
    run: async (_args, ctx) => ctx.api.get("/users/me/telegram/"),
  }),
  defineTool({
    name: "start_telegram_link",
    title: "Start Telegram account linking",
    description:
      "Generates a single-use 10-minute deep link and /start command for the current user to bind their personal Telegram chat to Gizmo.",
    scope: "user:settings",
    input: {},
    annotations: WRITE,
    run: async (_args, ctx) => ctx.api.post("/users/me/telegram/link/", {}),
  }),
  defineTool({
    name: "test_my_telegram",
    title: "Send test Telegram notification",
    description: "Sends a test message to the authenticated user's linked Telegram chat.",
    scope: "user:settings",
    input: {},
    annotations: WRITE,
    run: async (_args, ctx) => ctx.api.post("/users/me/telegram/test/", {}),
  }),
  defineTool({
    name: "unlink_my_telegram",
    title: "Unlink my Telegram account",
    description:
      "Unlinks the authenticated user's Telegram account and disables Telegram notifications. Requires confirm: true.",
    scope: "user:settings",
    input: {
      confirm: z.literal(true).describe("Must be true to confirm unlinking Telegram"),
    },
    annotations: DESTRUCTIVE,
    run: async (_args, ctx) => ctx.api.delete("/users/me/telegram/"),
  }),
];
