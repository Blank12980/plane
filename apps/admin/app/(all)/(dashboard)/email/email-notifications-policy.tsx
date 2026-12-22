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
import type { TEmailNotificationAdminSettings } from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const notificationsService = new NotificationsService();

const errorMessage = (error: unknown): string => {
  if (error && typeof error === "object") {
    const record = error as Record<string, unknown>;
    if (typeof record.error === "string") return record.error;
    const first = Object.values(record).flat()[0];
    if (typeof first === "string") return first;
  }
  return "Попробуйте ещё раз.";
};

export function EmailNotificationPolicySection() {
  const { data, error, isLoading, mutate } = useSWR(
    "EMAIL_NOTIFICATIONS_ADMIN_OVERVIEW",
    () => notificationsService.adminEmailNotificationOverview(),
    { refreshInterval: 30_000 }
  );

  const [draft, setDraft] = useState<TEmailNotificationAdminSettings | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (data && draft === null) {
      setDraft({ ...data.settings });
    }
  }, [data, draft]);

  const save = async (patch: Partial<TEmailNotificationAdminSettings>, successMsg: string) => {
    setIsSaving(true);
    try {
      const updated = await notificationsService.adminUpdateEmailNotificationSettings(patch);
      await mutate(updated, false);
      setDraft({ ...updated.settings });
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Готово", message: successMsg });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось сохранить", message: errorMessage(err) });
    } finally {
      setIsSaving(false);
    }
  };

  if (isLoading || !data || !draft) {
    return error ? (
      <p role="alert" className="text-13 text-danger-primary">
        Не удалось загрузить политику почтовых уведомлений.
      </p>
    ) : (
      <Loader className="space-y-3">
        <Loader.Item height="80px" />
        <Loader.Item height="120px" />
      </Loader>
    );
  }

  const { settings, stats, active, smtp } = data;
  const isDirty = JSON.stringify(draft) !== JSON.stringify(settings);

  return (
    <div className="mt-10 space-y-6 border-t border-subtle pt-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="text-15 flex items-center gap-2 font-medium text-primary">
            Политика почтовых уведомлений пользователей
            <span
              className={cn("rounded-full px-2 py-0.5 text-11", {
                "bg-success-subtle text-success-primary": active,
                "bg-warning-subtle text-warning-primary": settings.enabled && !smtp.smtp_configured,
                "bg-layer-2 text-tertiary": !settings.enabled,
              })}
            >
              {active ? "Активно" : !settings.enabled ? "Выключено" : "Требуется SMTP"}
            </span>
          </div>
          <p className="mt-1 text-13 text-secondary">
            Управление рассылкой пользовательских уведомлений по задачам, комментариям и бюджетам времени через SMTP.
          </p>
        </div>
        <ToggleSwitch
          value={settings.enabled}
          disabled={isSaving}
          size="sm"
          onChange={(enabled) =>
            void save(
              { enabled },
              enabled ? "Почтовые уведомления пользователей включены." : "Почтовые уведомления пользователей отключены."
            )
          }
        />
      </div>

      {!smtp.smtp_configured && (
        <div role="status" className="rounded-md border border-warning-strong/40 bg-warning-subtle p-3 text-13">
          SMTP-сервер сейчас не активен или не настроен. Настройте параметры выше, чтобы уведомления доставлялись на
          почту.
        </div>
      )}

      {/* 24h stats */}
      <div className="grid max-w-4xl gap-3 sm:grid-cols-4">
        <div className="rounded-md border border-subtle p-3">
          <div className="text-11 text-tertiary">Пользователи с Email</div>
          <div className="mt-1 text-16 font-semibold text-primary">
            {stats.users_enabled} / {stats.users_total}
          </div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-11 text-tertiary">В очереди (24ч)</div>
          <div className="mt-1 text-16 font-semibold text-primary">{stats.queued_24h}</div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-11 text-tertiary">Отправлено (24ч)</div>
          <div className="mt-1 text-16 font-semibold text-primary">{stats.sent_24h}</div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-11 text-tertiary">Ошибки (24ч)</div>
          <div className="mt-1 text-16 font-semibold text-primary">{stats.errors_24h}</div>
        </div>
      </div>

      {/* policy form */}
      <div className="max-w-4xl space-y-4 rounded-md border border-subtle p-4">
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="text-13 font-medium text-primary">Включать по умолчанию для новых пользователей</div>
            <div className="text-12 text-tertiary">
              Новые пользователи будут автоматически получать уведомления на почту до изменения настроек в профиле.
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
            <div className="text-13 font-medium text-primary">Разрешить мгновенную отправку писем</div>
            <div className="text-12 text-tertiary">
              Если выключено, все уведомления группируются в сводку (дайджест) вне зависимости от выбора пользователя.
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
            <div className="text-13 font-medium text-primary">Включать текст комментариев в письма</div>
            <div className="text-12 text-tertiary">
              Отключите, если политика безопасности запрещает передавать содержимое комментариев по электронной почте.
            </div>
          </div>
          <ToggleSwitch
            value={draft.include_comment_body}
            onChange={(value) => setDraft({ ...draft, include_comment_body: value })}
            size="sm"
          />
        </div>

        <div className="flex items-center justify-between gap-4 border-t border-subtle pt-4">
          <div>
            <div className="text-13 font-medium text-primary">Подробное логирование отправки SMTP</div>
            <div className="text-12 text-tertiary">
              Сохраняет все исходящие письма (отправитель, получатели, тема, текст, HTML, вложения и статус) для
              отладки. Включайте только на время диагностики — в журнале могут оказаться ссылки входа и коды
              подтверждения.
            </div>
          </div>
          <ToggleSwitch
            value={draft.verbose_logging_enabled}
            onChange={(value) => setDraft({ ...draft, verbose_logging_enabled: value })}
            size="sm"
          />
        </div>

        <div className="grid gap-4 border-t border-subtle pt-4 sm:grid-cols-2">
          <label className="space-y-1 text-13">
            <span className="block font-medium text-primary">Интервал сводки (минут)</span>
            <input
              type="number"
              min={1}
              max={60}
              value={draft.batch_interval_minutes}
              onChange={(e) => setDraft({ ...draft, batch_interval_minutes: Number(e.target.value) || 5 })}
              className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
            />
          </label>
          <label className="space-y-1 text-13">
            <span className="block font-medium text-primary">Лимит писем на пользователя в час</span>
            <input
              type="number"
              min={1}
              max={1000}
              value={draft.rate_limit_per_user_per_hour}
              onChange={(e) => setDraft({ ...draft, rate_limit_per_user_per_hour: Number(e.target.value) || 60 })}
              className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
            />
          </label>
        </div>

        <div className="pt-2">
          <Button
            variant="primary"
            size="base"
            disabled={!isDirty || isSaving}
            loading={isSaving}
            onClick={() => void save(draft, "Политика почтовых уведомлений обновлена.")}
          >
            Сохранить политику
          </Button>
        </div>
      </div>
    </div>
  );
}
