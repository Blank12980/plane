/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { TAIRequestLogDetail } from "./ai-management";

export type TDiagnosticCheckStatus = "ok" | "warn" | "error" | "skipped";

export type TDiagnosticCheck = {
  id: string;
  name: string;
  status: TDiagnosticCheckStatus;
  latency_ms: number;
  summary: string;
  details: Record<string, unknown>;
};

export type TPlaygroundDiagnosticsResponse = {
  checked_at: string;
  total_ms: number;
  summary: {
    ok: number;
    warn: number;
    error: number;
    skipped: number;
  };
  checks: TDiagnosticCheck[];
};

export type TPlaygroundTargets = {
  telegram_links: Array<{
    id: string;
    user_id: string;
    user_email: string;
    user_display_name: string;
    telegram_username: string;
    telegram_first_name: string;
  }>;
  users: Array<{
    id: string;
    email: string;
    display_name: string;
    user_timezone: string;
  }>;
  workspaces: Array<{
    id: string;
    slug: string;
    name: string;
  }>;
  ai_models: Array<{
    id: string;
    name: string;
    model_id: string;
    provider_name: string;
    provider_type: string;
    input_modalities: string[];
    output_modalities: string[];
    is_default: boolean;
  }>;
  notification_events: string[];
  notification_relations: string[];
};

export type TPlaygroundSmtpRequest = {
  action: "check_connection" | "send_test";
  receiver_email?: string;
  subject?: string;
  body_text?: string;
  body_html?: string;
};

export type TPlaygroundSmtpResponse = {
  ok: boolean;
  action?: string;
  latency_ms?: number;
  smtp_enabled?: boolean;
  host?: string;
  port?: number;
  tls?: boolean;
  ssl?: boolean;
  receiver_email?: string;
  subject?: string;
  message?: string;
  error?: string;
};

export type TPlaygroundTelegramRequest =
  | { action: "verify_bot" }
  | { action: "poll_once" }
  | { action: "send_message"; link_id: string; message: string }
  | {
      action: "simulate_notification";
      user_id?: string;
      channel: "email" | "telegram";
      event_type: string;
      relation: string;
      workspace_id?: string;
      project_id?: string;
      is_completed_state?: boolean;
    };

export type TPlaygroundTelegramResponse = {
  ok: boolean;
  action: string;
  latency_ms?: number;
  error?: string;
  bot?: { id: number; username: string; first_name: string };
  webhook?: { url: string; pending_update_count: number; last_error_message: string };
  message_id?: number | null;
  recipient?: { user_email: string; telegram_username: string };
  updates_processed?: number;
  next_offset?: number;
  user?: { id: string; email: string; display_name: string };
  channel?: string;
  event_type?: string;
  relation?: string;
  will_deliver?: boolean;
  delivery_mode?: string;
  deliver_after?: string | null;
  reasons?: string[];
  effective_channel_preferences?: Record<string, unknown>;
};

export type TPlaygroundAiRequest = {
  model_id: string;
  prompt?: string;
  system_prompt?: string;
  input_images?: Array<{ data_url: string; label?: string }>;
  tools?: unknown[];
  simulate_tool_execution?: boolean;
  params?: Record<string, unknown>;
  operation_override?: string;
};

export type TPlaygroundAiResponse = {
  log: TAIRequestLogDetail;
};
