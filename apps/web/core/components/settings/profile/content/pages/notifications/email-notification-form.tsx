/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { observer } from "mobx-react";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type {
  TChannelNotificationPreferencesPatch,
  TUserNotificationPreferences,
  TUserNotificationScopes,
} from "@plane/types";
import { ToggleSwitch } from "@plane/ui";
import { ChannelPreferencesEditor } from "./channel-preferences-editor";

type Props = {
  data: TUserNotificationPreferences;
  scopes?: TUserNotificationScopes;
  onUpdated: (next: TUserNotificationPreferences) => Promise<void>;
};

const notificationsService = new NotificationsService();

export const NotificationsProfileSettingsForm = observer(function NotificationsProfileSettingsForm(props: Props) {
  const { data, scopes, onUpdated } = props;
  const [isBusy, setIsBusy] = useState(false);

  const emailChannel = data.channels?.email;
  const smtpConfigured = emailChannel?.smtp_configured ?? true;
  const instanceEnabled = emailChannel?.instance_enabled ?? true;

  const toggleEmailEnabled = async (enabled: boolean) => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.userUpdateNotificationPreferences({ email_enabled: enabled });
      await onUpdated(updated);
      setToast({
        title: enabled ? "Уведомления на почту включены" : "Уведомления на почту выключены",
        type: TOAST_TYPE.SUCCESS,
      });
    } catch {
      setToast({
        title: "Ошибка",
        type: TOAST_TYPE.ERROR,
        message: "Не удалось обновить настройки почтовых уведомлений.",
      });
    } finally {
      setIsBusy(false);
    }
  };

  const patchEmailPrefs = async (patch: TChannelNotificationPreferencesPatch) => {
    try {
      const updated = await notificationsService.userUpdateNotificationPreferences({
        email_preferences: patch,
      });
      await onUpdated(updated);
      setToast({
        title: "Успешно",
        type: TOAST_TYPE.SUCCESS,
        message: "Настройки почтовых уведомлений обновлены.",
      });
    } catch {
      setToast({
        title: "Ошибка",
        type: TOAST_TYPE.ERROR,
        message: "Не удалось обновить настройки почтовых уведомлений.",
      });
    }
  };

  return (
    <div className="space-y-6">
      {!instanceEnabled && (
        <div role="status" className="rounded-md border border-warning-strong/40 bg-warning-subtle p-3 text-13">
          {!smtpConfigured
            ? "SMTP-сервер не настроен администратором экземпляра. Письма начнут приходить после настройки SMTP."
            : "Рассылка почтовых уведомлений временно отключена администратором экземпляра."}
        </div>
      )}

      <div className="flex items-center justify-between gap-4 rounded-lg border border-subtle p-4">
        <div>
          <div className="text-14 font-medium text-primary">Получать уведомления на электронную почту</div>
          <div className="text-12 text-secondary">
            По умолчанию включено. Вы можете гибко настроить события, режим доставки, тихие часы и исключения ниже.
          </div>
        </div>
        <ToggleSwitch
          value={data.email_enabled}
          disabled={isBusy}
          onChange={(val) => void toggleEmailEnabled(val)}
          size="sm"
        />
      </div>

      <div className={!data.email_enabled ? "opacity-60" : ""}>
        <ChannelPreferencesEditor
          channel="email"
          preferences={data.email_preferences}
          scopes={scopes}
          allowImmediateDelivery={emailChannel?.allow_immediate_delivery ?? true}
          disabled={isBusy}
          onPatch={patchEmailPrefs}
        />
      </div>
    </div>
  );
});
