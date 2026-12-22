/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { API_BASE_URL } from "@plane/constants";
import type {
  TEmailNotificationAdminOverview,
  TEmailNotificationAdminUpdate,
  TSmtpDeliveryLogDetail,
  TSmtpDeliveryLogListResponse,
  TSmtpDeliveryLogQuery,
  TTelegramAdminLink,
  TTelegramAdminOverview,
  TTelegramAdminUpdate,
  TTelegramDeliveryLogDetail,
  TTelegramDeliveryLogListResponse,
  TTelegramDeliveryLogQuery,
  TTelegramVerifyResult,
  TTelegramWorkerSecretsResult,
  TUserNotificationPreferences,
  TUserNotificationPreferencesUpdate,
  TUserNotificationScopes,
  TUserTelegramLinkToken,
  TUserTelegramStatus,
} from "@plane/types";
import { APIService } from "../api.service";

/**
 * Email notifications policy & Telegram bot integration service.
 * - `admin*` methods are used in God Mode (`apps/admin`).
 * - `user*` methods are used in user profile settings (`apps/web`).
 */
export class NotificationsService extends APIService {
  constructor() {
    super(API_BASE_URL);
  }

  // ---- God Mode: Email notifications policy ----
  async adminEmailNotificationOverview(): Promise<TEmailNotificationAdminOverview> {
    return this.get("/api/instances/email-notifications/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminUpdateEmailNotificationSettings(
    data: TEmailNotificationAdminUpdate
  ): Promise<TEmailNotificationAdminOverview> {
    return this.patch("/api/instances/email-notifications/", data)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminSmtpLogs(params?: TSmtpDeliveryLogQuery): Promise<TSmtpDeliveryLogListResponse> {
    return this.get("/api/instances/email-notifications/logs/", { params })
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminSmtpLogDetail(logId: string): Promise<TSmtpDeliveryLogDetail> {
    return this.get(`/api/instances/email-notifications/logs/${logId}/`)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminClearSmtpLogs(olderThanDays?: number): Promise<{ deleted: number }> {
    return this.delete("/api/instances/email-notifications/logs/", {
      params: olderThanDays ? { older_than_days: olderThanDays } : undefined,
    })
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- God Mode: Telegram bot & policy ----
  async adminTelegramOverview(): Promise<TTelegramAdminOverview> {
    return this.get("/api/instances/telegram/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminUpdateTelegramSettings(data: TTelegramAdminUpdate): Promise<TTelegramAdminOverview> {
    return this.patch("/api/instances/telegram/", data)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminVerifyTelegram(
    params?:
      | string
      | {
          bot_token?: string;
          proxy_url?: string;
          clear_proxy_url?: boolean;
          worker_url?: string;
          worker_hmac_secret?: string;
        }
  ): Promise<TTelegramVerifyResult> {
    const body: Record<string, unknown> = {};
    if (typeof params === "string") {
      if (params) body.bot_token = params;
    } else if (params) {
      if (params.bot_token) body.bot_token = params.bot_token;
      if (params.proxy_url) body.proxy_url = params.proxy_url;
      if (params.clear_proxy_url) body.clear_proxy_url = true;
      if (params.worker_url) body.worker_url = params.worker_url;
      if (params.worker_hmac_secret) body.worker_hmac_secret = params.worker_hmac_secret;
    }
    return this.post("/api/instances/telegram/verify/", body)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminGenerateTelegramWorkerSecrets(): Promise<TTelegramWorkerSecretsResult> {
    return this.post("/api/instances/telegram/worker-secrets/", {})
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminSetTelegramWebhook(webhookUrl?: string): Promise<TTelegramAdminOverview> {
    return this.post("/api/instances/telegram/webhook/", webhookUrl ? { webhook_url: webhookUrl } : {})
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminDeleteTelegramWebhook(): Promise<TTelegramAdminOverview> {
    return this.delete("/api/instances/telegram/webhook/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminTelegramLinks(): Promise<TTelegramAdminLink[]> {
    return this.get("/api/instances/telegram/links/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminDeleteTelegramLink(linkId: string): Promise<void> {
    return this.delete(`/api/instances/telegram/links/${linkId}/`)
      .then(() => undefined)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminTelegramLogs(params?: TTelegramDeliveryLogQuery): Promise<TTelegramDeliveryLogListResponse> {
    return this.get("/api/instances/telegram/logs/", { params })
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminTelegramLogDetail(logId: string): Promise<TTelegramDeliveryLogDetail> {
    return this.get(`/api/instances/telegram/logs/${logId}/`)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async adminClearTelegramLogs(olderThanDays?: number): Promise<{ deleted: number }> {
    return this.delete("/api/instances/telegram/logs/", {
      params: olderThanDays ? { older_than_days: olderThanDays } : undefined,
    })
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  // ---- User Profile: Notification preferences & Telegram linking ----
  async userNotificationPreferences(): Promise<TUserNotificationPreferences> {
    return this.get("/api/users/me/notification-preferences/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userUpdateNotificationPreferences(
    data: TUserNotificationPreferencesUpdate
  ): Promise<TUserNotificationPreferences> {
    return this.patch("/api/users/me/notification-preferences/", data)
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userNotificationScopes(): Promise<TUserNotificationScopes> {
    return this.get("/api/users/me/notification-scopes/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userTelegramStatus(): Promise<TUserTelegramStatus> {
    return this.get("/api/users/me/telegram/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userStartTelegramLink(): Promise<TUserTelegramLinkToken> {
    return this.post("/api/users/me/telegram/link/", {})
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userTestTelegram(): Promise<{ message: string }> {
    return this.post("/api/users/me/telegram/test/", {})
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }

  async userUnlinkTelegram(): Promise<{ unlinked: boolean }> {
    return this.delete("/api/users/me/telegram/")
      .then((response) => response.data)
      .catch((error) => {
        throw error?.response?.data;
      });
  }
}
