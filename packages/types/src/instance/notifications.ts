/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TNotificationEventKey =
  | "property_change"
  | "state_change"
  | "issue_completed"
  | "comment"
  | "mention"
  | "assigned"
  | "time_budget";

export type TNotificationRelationKey = "created" | "assigned" | "subscribed" | "mentioned";

export type TNotificationDeliveryMode = "immediate" | "batched";

export type TNotificationQuietHours = {
  enabled: boolean;
  start: string; // HH:MM
  end: string; // HH:MM
  mute: boolean; // true = suppress during quiet hours, false = defer until end
};

export type TNotificationScopeOverride = {
  enabled: boolean;
  events?: Partial<Record<TNotificationEventKey, boolean>>;
};

export type TChannelNotificationPreferences = {
  events: Record<TNotificationEventKey, boolean>;
  relations: Record<TNotificationRelationKey, boolean>;
  delivery_mode: TNotificationDeliveryMode;
  quiet_hours: TNotificationQuietHours;
  muted_workspace_ids: string[];
  muted_project_ids: string[];
  workspace_overrides: Record<string, TNotificationScopeOverride>;
  project_overrides: Record<string, TNotificationScopeOverride>;
};

export type TTelegramChannelPreferences = TChannelNotificationPreferences & {
  include_comment_body: boolean;
  include_link: boolean;
};

export type TUserTelegramLink = {
  id: string;
  telegram_user_id: number;
  telegram_username: string;
  first_name: string;
  last_name: string;
  is_active: boolean;
  linked_at: string | null;
  last_notified_at: string | null;
  last_error: string;
};

export type TUserTelegramStatus = {
  instance_enabled: boolean;
  allow_user_linking: boolean;
  bot_username: string;
  bot_display_name: string;
  linked: boolean;
  link: TUserTelegramLink | null;
};

export type TUserTelegramLinkToken = {
  token: string;
  command: string;
  deep_link: string;
  bot_username: string;
  expires_at: string;
};

export type TUserNotificationScopes = {
  workspaces: { id: string; slug: string; name: string }[];
  projects: { id: string; name: string; identifier: string; workspace_id: string }[];
};

export type TUserNotificationPreferences = {
  id: string;
  property_change: boolean;
  state_change: boolean;
  comment: boolean;
  mention: boolean;
  issue_completed: boolean;
  email_enabled: boolean;
  telegram_enabled: boolean;
  email_preferences: TChannelNotificationPreferences;
  telegram_preferences: TTelegramChannelPreferences;
  channels?: {
    email: {
      smtp_configured: boolean;
      instance_enabled: boolean;
      allow_immediate_delivery: boolean;
      batch_interval_minutes: number;
      include_comment_body: boolean;
    };
    telegram: {
      instance_enabled: boolean;
      bot_username: string;
      allow_user_linking: boolean;
      allow_immediate_delivery: boolean;
      include_comment_body_allowed: boolean;
      linked: boolean;
      link: TUserTelegramLink | null;
    };
  };
};

export type TChannelNotificationPreferencesPatch = Partial<{
  events: Partial<Record<TNotificationEventKey, boolean>>;
  relations: Partial<Record<TNotificationRelationKey, boolean>>;
  delivery_mode: TNotificationDeliveryMode;
  quiet_hours: Partial<TNotificationQuietHours>;
  muted_workspace_ids: string[];
  muted_project_ids: string[];
  workspace_overrides: Record<string, TNotificationScopeOverride>;
  project_overrides: Record<string, TNotificationScopeOverride>;
}>;

export type TTelegramChannelPreferencesPatch = TChannelNotificationPreferencesPatch &
  Partial<{
    include_comment_body: boolean;
    include_link: boolean;
  }>;

export type TUserNotificationPreferencesUpdate = Partial<{
  property_change: boolean;
  state_change: boolean;
  comment: boolean;
  mention: boolean;
  issue_completed: boolean;
  email_enabled: boolean;
  telegram_enabled: boolean;
  email_preferences: TChannelNotificationPreferencesPatch;
  telegram_preferences: TTelegramChannelPreferencesPatch;
}>;

// ---- God Mode Admin types ----

export type TEmailNotificationAdminSettings = {
  enabled: boolean;
  default_user_enabled: boolean;
  allow_immediate_delivery: boolean;
  batch_interval_minutes: number;
  include_comment_body: boolean;
  rate_limit_per_user_per_hour: number;
  verbose_logging_enabled: boolean;
};

export type TEmailNotificationAdminOverview = {
  settings: TEmailNotificationAdminSettings;
  smtp: {
    enable_smtp: boolean;
    smtp_configured: boolean;
    email_host: string;
    email_port: number;
    email_host_user: string;
    has_password: boolean;
    email_use_tls: boolean;
    email_use_ssl: boolean;
    email_from: string;
  };
  active: boolean;
  stats: {
    users_total: number;
    users_enabled: number;
    queued_24h: number;
    sent_24h: number;
    errors_24h: number;
  };
};

export type TEmailNotificationAdminUpdate = Partial<TEmailNotificationAdminSettings>;

export type TTelegramDeliveryMode = "webhook" | "polling" | "cloudflare_worker";

export type TTelegramAdminSettings = {
  enabled: boolean;
  has_bot_token: boolean;
  bot_token_masked: string;
  has_proxy: boolean;
  proxy_url_masked: string;
  bot_username: string;
  bot_display_name: string;
  delivery_mode: TTelegramDeliveryMode;
  worker_url: string;
  has_worker_api_key: boolean;
  worker_api_key_masked: string;
  has_worker_hmac_secret: boolean;
  worker_hmac_secret_masked: string;
  worker_action_url: string;
  webhook_url: string;
  webhook_registered_at: string | null;
  has_webhook_secret: boolean;
  default_user_enabled: boolean;
  allow_user_linking: boolean;
  allow_immediate_delivery: boolean;
  include_comment_body_allowed: boolean;
  rate_limit_per_user_per_minute: number;
  verbose_logging_enabled: boolean;
};

export type TTelegramAdminOverview = {
  settings: TTelegramAdminSettings;
  active: boolean;
  default_webhook_url: string;
  stats: {
    linked_users: number;
    active_links: number;
    users_enabled: number;
    sent_24h: number;
    errors_24h: number;
    pending_outbox?: number;
    dead_outbox?: number;
  };
};

export type TTelegramAdminUpdate = Partial<{
  enabled: boolean;
  bot_token: string;
  clear_bot_token: boolean;
  proxy_url: string;
  clear_proxy_url: boolean;
  delivery_mode: TTelegramDeliveryMode;
  worker_url: string;
  worker_api_key: string;
  clear_worker_api_key: boolean;
  worker_hmac_secret: string;
  clear_worker_hmac_secret: boolean;
  bot_username: string;
  bot_display_name: string;
  default_user_enabled: boolean;
  allow_user_linking: boolean;
  allow_immediate_delivery: boolean;
  include_comment_body_allowed: boolean;
  rate_limit_per_user_per_minute: number;
  verbose_logging_enabled: boolean;
}>;

export type TTelegramWorkerSecretsResult = {
  tracker_api_key: string;
  tracker_hmac_secret: string;
  overview: TTelegramAdminOverview;
};

export type TTelegramVerifyResult = {
  ok: boolean;
  via_worker?: boolean;
  worker_health?: boolean;
  proxy_used?: boolean;
  bot: {
    id: number;
    username: string;
    first_name: string;
    can_join_groups: boolean;
  };
  webhook: {
    url: string;
    pending_update_count: number;
    last_error_message: string;
  };
};

export type TTelegramAdminLink = {
  id: string;
  user: {
    id: string;
    display_name: string;
    email: string;
  };
  telegram_user_id: number;
  telegram_username: string;
  first_name: string;
  last_name: string;
  is_active: boolean;
  linked_at: string | null;
  last_notified_at: string | null;
  last_error: string;
};

// ---- God Mode: Verbose SMTP & Telegram delivery logs ----

export type TSmtpDeliveryLogStatus = "sent" | "failed";

export type TSmtpDeliveryLogAttachment = {
  filename: string;
  content_type: string;
  size_bytes: number;
};

export type TSmtpDeliveryLogItem = {
  id: string;
  status: TSmtpDeliveryLogStatus;
  from_email: string;
  to_emails: string[];
  cc_emails: string[];
  bcc_emails: string[];
  subject: string;
  body_preview: string;
  has_html: boolean;
  attachments_count: number;
  smtp_host: string;
  smtp_port: number | null;
  source: string;
  error_message: string;
  duration_ms: number | null;
  created_at: string | null;
};

export type TSmtpDeliveryLogDetail = TSmtpDeliveryLogItem & {
  reply_to: string[];
  body_text: string;
  body_html: string;
  body_truncated: boolean;
  attachments: TSmtpDeliveryLogAttachment[];
  use_tls: boolean;
  use_ssl: boolean;
};

export type TSmtpDeliveryLogListResponse = {
  verbose_logging_enabled: boolean;
  total: number;
  counts: {
    total: number;
    sent: number;
    failed: number;
  };
  results: TSmtpDeliveryLogItem[];
};

export type TSmtpDeliveryLogQuery = {
  q?: string;
  status?: TSmtpDeliveryLogStatus | "";
  source?: string;
  days?: number;
  limit?: number;
  offset?: number;
};

export type TTelegramDeliveryLogStatus = "sent" | "failed" | "retry" | "dead" | "auth_error";

export type TTelegramDeliveryLogItem = {
  id: string;
  status: TTelegramDeliveryLogStatus;
  delivery_mode: string;
  bot_username: string;
  chat_id: number;
  recipient_user_id: string | null;
  recipient_email: string;
  recipient_username: string;
  recipient_display: string;
  event_type: string;
  message_preview: string;
  http_status: number | null;
  error_code: number | null;
  error_message: string;
  proxy_used: boolean;
  duration_ms: number | null;
  created_at: string | null;
};

export type TTelegramDeliveryLogDetail = TTelegramDeliveryLogItem & {
  delivery_id: string;
  parse_mode: string;
  message_text: string;
  payload: Record<string, unknown>;
  telegram_message_id: number | null;
};

export type TTelegramDeliveryLogListResponse = {
  verbose_logging_enabled: boolean;
  total: number;
  counts: {
    total: number;
    sent: number;
    failed: number;
    retry: number;
    dead: number;
    auth_error: number;
  };
  results: TTelegramDeliveryLogItem[];
};

export type TTelegramDeliveryLogQuery = {
  q?: string;
  status?: TTelegramDeliveryLogStatus | "";
  delivery_mode?: TTelegramDeliveryMode | "";
  event_type?: string;
  days?: number;
  limit?: number;
  offset?: number;
};
