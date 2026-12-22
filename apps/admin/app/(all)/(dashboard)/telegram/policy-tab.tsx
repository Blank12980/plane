/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import useSWR from "swr";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type { TTelegramAdminSettings } from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";

const notificationsService = new NotificationsService();

type TPolicyDraft = Pick<
  TTelegramAdminSettings,
  | "default_user_enabled"
  | "allow_user_linking"
  | "allow_immediate_delivery"
  | "include_comment_body_allowed"
  | "rate_limit_per_user_per_minute"
  | "verbose_logging_enabled"
>;

const pickDraft = (s: TTelegramAdminSettings): TPolicyDraft => ({
  default_user_enabled: s.default_user_enabled,
  allow_user_linking: s.allow_user_linking,
  allow_immediate_delivery: s.allow_immediate_delivery,
  include_comment_body_allowed: s.include_comment_body_allowed,
  rate_limit_per_user_per_minute: s.rate_limit_per_user_per_minute,
  verbose_logging_enabled: s.verbose_logging_enabled,
});

export function TelegramPolicyTab() {
  const { data, error, isLoading, mutate } = useSWR("TELEGRAM_ADMIN_OVERVIEW", () =>
    notificationsService.adminTelegramOverview()
  );
  const [draft, setDraft] = useState<TPolicyDraft | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (data && draft === null) setDraft(pickDraft(data.settings));
  }, [data, draft]);

  if (isLoading || !data || !draft) {
    return error ? (
      <p role="alert" className="text-13 text-danger-primary">
        Не удалось загрузить политику Telegram.
      </p>
    ) : (
      <Loader className="space-y-3">
        <Loader.Item height="160px" />
      </Loader>
    );
  }

  const isDirty = JSON.stringify(draft) !== JSON.stringify(pickDraft(data.settings));

  const save = async () => {
    setIsSaving(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings(draft);
      await mutate(updated, false);
      setDraft(pickDraft(updated.settings));
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Сохранено", message: "Политика Telegram обновлена." });
    } catch (err) {
      const msg =
        err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string"
          ? String((err as Record<string, unknown>).error)
          : "Не удалось сохранить политику.";
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: msg });
    } finally {
      setIsSaving(false);
    }
  };

  return (
    <div className="max-w-4xl space-y-4 rounded-md border border-subtle p-4">
      <div className="flex items-center justify-between gap-4">
        <div>
          <div className="text-13 font-medium text-primary">Разрешить пользователям привязку Telegram</div>
          <div className="text-12 text-tertiary">
            Если выключено, пользователи не смогут генерировать ссылки привязки в профиле и через MCP.
          </div>
        </div>
        <ToggleSwitch
          value={draft.allow_user_linking}
          onChange={(value) => setDraft({ ...draft, allow_user_linking: value })}
          size="sm"
        />
      </div>

      <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
        <div>
          <div className="text-13 font-medium text-primary">Включать Telegram по умолчанию новым пользователям</div>
          <div className="text-12 text-tertiary">
            Рекомендуется оставлять выключенным: пользователь сам включает рассылку после привязки бота.
          </div>
        </div>
        <ToggleSwitch
          value={draft.default_user_enabled}
          onChange={(value) => setDraft({ ...draft, default_user_enabled: value })}
          size="sm"
        />
      </div>

      <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
        <div>
          <div className="text-13 font-medium text-primary">Разрешить мгновенную доставку</div>
          <div className="text-12 text-tertiary">
            Если выключено, все Telegram-уведомления группируются в сводку раз в 5 минут.
          </div>
        </div>
        <ToggleSwitch
          value={draft.allow_immediate_delivery}
          onChange={(value) => setDraft({ ...draft, allow_immediate_delivery: value })}
          size="sm"
        />
      </div>

      <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
        <div>
          <div className="text-13 font-medium text-primary">Разрешить передачу текста комментариев</div>
          <div className="text-12 text-tertiary">
            При отключении в Telegram приходят только заголовок задачи, автор и ссылка — без текста комментария.
          </div>
        </div>
        <ToggleSwitch
          value={draft.include_comment_body_allowed}
          onChange={(value) => setDraft({ ...draft, include_comment_body_allowed: value })}
          size="sm"
        />
      </div>

      <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
        <div>
          <div className="text-13 font-medium text-primary">Подробное логирование Telegram-бота</div>
          <div className="text-12 text-tertiary">
            Сохраняет все исходящие сообщения бота (режим доставки, получатель, текст, payload и статус). Включайте
            только на время отладки и очищайте журнал после диагностики.
          </div>
        </div>
        <ToggleSwitch
          value={draft.verbose_logging_enabled}
          onChange={(value) => setDraft({ ...draft, verbose_logging_enabled: value })}
          size="sm"
        />
      </div>

      <label className="block max-w-xs space-y-1 border-t border-subtle pt-4 text-13">
        <span className="block font-medium text-primary">Лимит сообщений на пользователя в минуту</span>
        <input
          type="number"
          min={1}
          max={60}
          value={draft.rate_limit_per_user_per_minute}
          onChange={(e) => setDraft({ ...draft, rate_limit_per_user_per_minute: Number(e.target.value) || 20 })}
          className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
        />
      </label>

      <div className="pt-2">
        <Button
          variant="primary"
          size="base"
          disabled={!isDirty || isSaving}
          loading={isSaving}
          onClick={() => void save()}
        >
          Сохранить политику
        </Button>
      </div>
    </div>
  );
}
