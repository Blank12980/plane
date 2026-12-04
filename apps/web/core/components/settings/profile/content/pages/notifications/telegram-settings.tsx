/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type {
  TTelegramChannelPreferencesPatch,
  TUserNotificationPreferences,
  TUserNotificationScopes,
  TUserTelegramLinkToken,
} from "@plane/types";
import { ToggleSwitch } from "@plane/ui";
import { ChannelPreferencesEditor } from "./channel-preferences-editor";

const notificationsService = new NotificationsService();

const errorMessage = (error: unknown): string => {
  if (error && typeof error === "object") {
    const record = error as Record<string, unknown>;
    if (typeof record.error === "string") return record.error;
  }
  return "Попробуйте ещё раз.";
};

type Props = {
  data: TUserNotificationPreferences;
  scopes?: TUserNotificationScopes;
  onUpdated: (next: TUserNotificationPreferences) => Promise<void>;
  onRefresh: () => Promise<void>;
};

export function TelegramNotificationSettings({ data, scopes, onUpdated, onRefresh }: Props) {
  const [linkToken, setLinkToken] = useState<TUserTelegramLinkToken | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  const tgChannel = data.channels?.telegram;
  const instanceEnabled = Boolean(tgChannel?.instance_enabled);
  const allowUserLinking = tgChannel?.allow_user_linking ?? true;
  const linked = Boolean(tgChannel?.linked);
  const link = tgChannel?.link;

  const startLinking = async () => {
    setIsBusy(true);
    try {
      const created = await notificationsService.userStartTelegramLink();
      setLinkToken(created);
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось создать ссылку", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const sendTest = async () => {
    setIsBusy(true);
    try {
      const res = await notificationsService.userTestTelegram();
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Отправлено", message: res.message });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка отправки", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const unlink = async () => {
    if (!window.confirm("Отвязать Telegram-аккаунт? Доставка уведомлений в Telegram будет выключена.")) return;
    setIsBusy(true);
    try {
      await notificationsService.userUnlinkTelegram();
      setLinkToken(null);
      await onRefresh();
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Telegram отвязан" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось отвязать", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const toggleTelegramEnabled = async (enabled: boolean) => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.userUpdateNotificationPreferences({ telegram_enabled: enabled });
      await onUpdated(updated);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: enabled ? "Уведомления в Telegram включены" : "Уведомления в Telegram выключены",
      });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка сохранения", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const patchTelegramPrefs = async (patch: TTelegramChannelPreferencesPatch) => {
    try {
      const updated = await notificationsService.userUpdateNotificationPreferences({
        telegram_preferences: patch,
      });
      await onUpdated(updated);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Настройки Telegram обновлены" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка сохранения", message: errorMessage(err) });
    }
  };

  return (
    <div className="space-y-6">
      {!instanceEnabled && (
        <div role="status" className="rounded-md border border-warning-strong/40 bg-warning-subtle p-3 text-13">
          Интеграция Telegram сейчас отключена администратором экземпляра. Настройки сохранятся и начнут действовать
          после включения бота.
        </div>
      )}

      {/* Account linking card */}
      <section className="space-y-4 rounded-lg border border-subtle p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h3 className="text-14 font-medium text-primary">Привязка Telegram-аккаунта</h3>
            <p className="text-12 text-secondary">
              {linked && link
                ? `Привязан аккаунт ${link.telegram_username ? `@${link.telegram_username}` : `ID ${link.telegram_user_id}`}${
                    link.first_name ? ` (${link.first_name})` : ""
                  }`
                : "Подключите личный чат с Telegram-ботом Gizmo, чтобы получать выбранные уведомления."}
            </p>
          </div>

          {linked ? (
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={isBusy || !instanceEnabled}
                onClick={() => void sendTest()}
              >
                Отправить тест
              </Button>
              <Button variant="ghost" size="sm" disabled={isBusy} onClick={() => void unlink()}>
                Отвязать
              </Button>
            </div>
          ) : (
            <Button
              variant="primary"
              size="sm"
              loading={isBusy}
              disabled={isBusy || !instanceEnabled || !allowUserLinking}
              onClick={() => void startLinking()}
            >
              Привязать Telegram
            </Button>
          )}
        </div>

        {linked && link && !link.is_active && (
          <div
            role="alert"
            className="rounded border border-danger-strong/40 bg-danger-subtle p-3 text-12 text-danger-primary"
          >
            Доставка приостановлена (возможно, бот был заблокирован в Telegram). Разблокируйте бота и нажмите «Отправить
            тест» или отправьте <code>/resume</code>.{link.last_error ? ` Детали: ${link.last_error}` : ""}
          </div>
        )}

        {!linked && linkToken && (
          <div className="space-y-3 rounded-md border border-accent-strong/40 bg-accent-primary/5 p-3 text-13">
            <div className="font-medium text-primary">
              Шаг 1. Откройте бота <code>@{linkToken.bot_username}</code> и нажмите «Start»
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <a
                href={linkToken.deep_link}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center rounded-md bg-accent-primary px-3 py-1.5 text-13 font-medium text-on-color hover:opacity-90"
              >
                Открыть @{linkToken.bot_username} в Telegram
              </a>
              <Button
                variant="secondary"
                size="sm"
                onClick={async () => {
                  try {
                    if (navigator.clipboard?.writeText) {
                      await navigator.clipboard.writeText(linkToken.command);
                      setToast({ type: TOAST_TYPE.SUCCESS, title: "Команда скопирована" });
                      return;
                    }
                  } catch {
                    // Fallback below for non-HTTPS / LAN origins
                  }
                  setToast({
                    type: TOAST_TYPE.INFO,
                    title: "Скопируйте команду вручную",
                    message: linkToken.command,
                  });
                }}
              >
                Скопировать команду
              </Button>
              <Button variant="secondary" size="sm" onClick={() => void onRefresh()}>
                Я подключил(а) — проверить
              </Button>
            </div>
            <div className="text-12 text-secondary">
              Или отправьте боту вручную: <code className="rounded bg-layer-1 px-1.5 py-0.5">{linkToken.command}</code>
            </div>
            <div className="text-11 text-tertiary">
              Одноразовая ссылка действует до {new Date(linkToken.expires_at).toLocaleTimeString("ru-RU")}.
            </div>
          </div>
        )}

        {/* Master switch for Telegram delivery (OFF by default) */}
        <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
          <div>
            <div className="text-13 font-medium text-primary">Включить рассылку уведомлений в Telegram</div>
            <div className="text-12 text-tertiary">
              По умолчанию выключено. Включите после привязки аккаунта и настройки нужных событий ниже.
            </div>
          </div>
          <ToggleSwitch
            value={data.telegram_enabled}
            disabled={isBusy || (!data.telegram_enabled && !linked)}
            onChange={(val) => void toggleTelegramEnabled(val)}
            size="sm"
          />
        </div>
      </section>

      {/* Granular Telegram preferences */}
      <div className={!data.telegram_enabled ? "opacity-60" : ""}>
        <ChannelPreferencesEditor
          channel="telegram"
          preferences={data.telegram_preferences}
          scopes={scopes}
          allowImmediateDelivery={tgChannel?.allow_immediate_delivery ?? true}
          includeCommentBodyAllowed={tgChannel?.include_comment_body_allowed ?? true}
          disabled={isBusy}
          onPatch={patchTelegramPrefs}
        />
      </div>
    </div>
  );
}
