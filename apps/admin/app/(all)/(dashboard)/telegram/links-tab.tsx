/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import useSWR from "swr";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type { TTelegramAdminLink } from "@plane/types";
import { Loader } from "@plane/ui";

const notificationsService = new NotificationsService();

export function TelegramLinksTab() {
  const { data, error, isLoading, mutate } = useSWR("TELEGRAM_ADMIN_LINKS", () =>
    notificationsService.adminTelegramLinks()
  );

  const unlink = async (link: TTelegramAdminLink) => {
    if (!window.confirm(`Отвязать Telegram у пользователя ${link.user.display_name || link.user.email}?`)) return;
    try {
      await notificationsService.adminDeleteTelegramLink(link.id);
      await mutate();
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Привязка удалена" });
    } catch {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось отвязать пользователя" });
    }
  };

  if (isLoading) {
    return (
      <Loader className="space-y-2">
        <Loader.Item height="48px" />
        <Loader.Item height="48px" />
      </Loader>
    );
  }

  if (error || !data) {
    return (
      <p role="alert" className="text-13 text-danger-primary">
        Не удалось загрузить список привязанных пользователей.
      </p>
    );
  }

  if (data.length === 0) {
    return <p className="text-13 text-tertiary">Пока ни один пользователь не привязал Telegram-аккаунт.</p>;
  }

  return (
    <div className="max-w-4xl divide-y divide-subtle rounded-md border border-subtle">
      {data.map((link) => (
        <div key={link.id} className="flex flex-wrap items-center justify-between gap-3 p-3 text-13">
          <div className="space-y-0.5">
            <div className="font-medium text-primary">
              {link.user.display_name || link.user.email}{" "}
              <span className="font-normal text-12 text-tertiary">({link.user.email})</span>
            </div>
            <div className="text-12 text-secondary">
              Telegram: {link.telegram_username ? `@${link.telegram_username}` : `ID ${link.telegram_user_id}`} ·{" "}
              {link.is_active ? "Активен" : "Неактивен"} · Привязан:{" "}
              {link.linked_at ? new Date(link.linked_at).toLocaleString("ru-RU") : "—"}
              {link.last_notified_at
                ? ` · Последнее уведомление: ${new Date(link.last_notified_at).toLocaleString("ru-RU")}`
                : ""}
            </div>
            {link.last_error && <div className="text-12 text-danger-primary">Последняя ошибка: {link.last_error}</div>}
          </div>
          <Button variant="ghost" size="sm" onClick={() => void unlink(link)}>
            Отвязать
          </Button>
        </div>
      ))}
    </div>
  );
}
