/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import useSWR from "swr";
// gizmo imports
import { useTranslation } from "@plane/i18n";
import { NotificationsService } from "@plane/services";
import type { TUserNotificationPreferences } from "@plane/types";
import { cn } from "@plane/utils";
// components
import { ProfileSettingsHeading } from "@/components/settings/profile/heading";
import { EmailSettingsLoader } from "@/components/ui/loader/settings/email";
// local imports
import { NotificationsProfileSettingsForm } from "./email-notification-form";
import { NotificationSoundSettings } from "./sound-settings";
import { TelegramNotificationSettings } from "./telegram-settings";

const notificationsService = new NotificationsService();

type TChannelTab = "email" | "telegram";

export const NotificationsProfileSettings = observer(function NotificationsProfileSettings() {
  const { t } = useTranslation();
  const [activeTab, setActiveTab] = useState<TChannelTab>("email");

  const { data, isLoading, mutate } = useSWR("CURRENT_USER_NOTIFICATION_PREFERENCES", () =>
    notificationsService.userNotificationPreferences()
  );

  const { data: scopes } = useSWR("CURRENT_USER_NOTIFICATION_SCOPES", () =>
    notificationsService.userNotificationScopes()
  );

  if (!data || isLoading) {
    return <EmailSettingsLoader />;
  }

  const handleUpdated = async (next: TUserNotificationPreferences) => {
    await mutate(next, false);
  };

  const handleRefresh = async () => {
    await mutate();
  };

  return (
    <div className="size-full space-y-6">
      <ProfileSettingsHeading
        title={t("account_settings.notifications.heading")}
        description={t("account_settings.notifications.description")}
      />

      <NotificationSoundSettings />

      {/* Channel selector tabs */}
      <div className="flex items-center gap-1 border-b border-subtle">
        <button
          type="button"
          onClick={() => setActiveTab("email")}
          className={cn("-mb-px flex items-center gap-2 border-b-2 px-4 py-2 text-13 transition-colors", {
            "border-primary text-primary": activeTab === "email",
            "border-transparent text-tertiary hover:text-secondary": activeTab !== "email",
          })}
        >
          Email (SMTP)
          <span
            className={cn("rounded-full px-1.5 py-0.5 text-10", {
              "bg-success-subtle text-success-primary": data.email_enabled,
              "bg-layer-2 text-tertiary": !data.email_enabled,
            })}
          >
            {data.email_enabled ? "Вкл" : "Выкл"}
          </span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab("telegram")}
          className={cn("-mb-px flex items-center gap-2 border-b-2 px-4 py-2 text-13 transition-colors", {
            "border-primary text-primary": activeTab === "telegram",
            "border-transparent text-tertiary hover:text-secondary": activeTab !== "telegram",
          })}
        >
          Telegram
          <span
            className={cn("rounded-full px-1.5 py-0.5 text-10", {
              "bg-success-subtle text-success-primary": data.telegram_enabled,
              "bg-layer-2 text-tertiary": !data.telegram_enabled,
            })}
          >
            {data.telegram_enabled ? "Вкл" : "Выкл"}
          </span>
        </button>
      </div>

      {activeTab === "email" ? (
        <NotificationsProfileSettingsForm data={data} scopes={scopes} onUpdated={handleUpdated} />
      ) : (
        <TelegramNotificationSettings data={data} scopes={scopes} onUpdated={handleUpdated} onRefresh={handleRefresh} />
      )}
    </div>
  );
});
