/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import { Link } from "react-router";
import useSWR from "swr";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { PlaygroundService } from "@plane/services";
import type { TPlaygroundTelegramResponse } from "@plane/types";
import { cn } from "@plane/utils";

const playgroundService = new PlaygroundService();

const errorMessage = (err: unknown): string => {
  if (err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string") {
    return String((err as Record<string, unknown>).error);
  }
  return "Не удалось выполнить действие в Telegram Playground.";
};

export function TelegramPlaygroundTab() {
  const { data: targets } = useSWR("PLAYGROUND_TARGETS", () => playgroundService.getTargets());

  const [linkId, setLinkId] = useState("");
  const [message, setMessage] = useState("Тестовое сообщение из Gizmo God Mode Playground.");

  // Routing simulator
  const [simUserId, setSimUserId] = useState("");
  const [simChannel, setSimChannel] = useState<"telegram" | "email">("telegram");
  const [simEvent, setSimEvent] = useState("comment");
  const [simRelation, setSimRelation] = useState("assigned");
  const [simWorkspaceId, setSimWorkspaceId] = useState("");
  const [simCompleted, setSimCompleted] = useState(false);

  const [result, setResult] = useState<TPlaygroundTelegramResponse | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  const runAction = async (payload: Parameters<PlaygroundService["testTelegram"]>[0]) => {
    setIsBusy(true);
    setResult(null);
    try {
      const res = await playgroundService.testTelegram(payload);
      setResult(res);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Выполнено" });
    } catch (err) {
      const msg = errorMessage(err);
      setResult({ ok: false, action: payload.action, error: msg });
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: msg });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="space-y-6 text-13">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-secondary">
          Тестирование Telegram-бота (getMe/Webhook, отправка тестового сообщения, разовый polling) и симулятор правил
          маршрутизации уведомлений для любого пользователя.
        </p>
        <Link to="/telegram/" className="font-medium text-accent-primary hover:underline">
          Настроить токен бота и политику Telegram →
        </Link>
      </div>

      {/* Bot diagnostics */}
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-subtle p-4">
        <div>
          <div className="text-14 font-medium text-primary">1. Проверка бота и разовый опрос (polling)</div>
          <div className="text-12 text-tertiary">
            Проверяет getMe + getWebhookInfo или запускает однократный getUpdates в режиме Long Polling.
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={isBusy}
            onClick={() => void runAction({ action: "verify_bot" })}
          >
            Проверить бота (getMe)
          </Button>
          <Button
            variant="secondary"
            size="sm"
            loading={isBusy}
            onClick={() => void runAction({ action: "poll_once" })}
          >
            Выполнить poll_once
          </Button>
        </div>
      </section>

      {/* Send custom message */}
      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div className="text-14 font-medium text-primary">
          2. Отправка тестового сообщения привязанному пользователю
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <label className="space-y-1">
            <span className="block font-medium text-primary">Получатель (привязанный Telegram) *</span>
            <select
              value={linkId}
              onChange={(e) => setLinkId(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              <option value="">Выберите привязанный аккаунт...</option>
              {(targets?.telegram_links || []).map((link) => (
                <option key={link.id} value={link.id}>
                  {link.user_display_name || link.user_email} (
                  {link.telegram_username ? `@${link.telegram_username}` : link.telegram_first_name})
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 md:col-span-2">
            <span className="block font-medium text-primary">Текст сообщения</span>
            <textarea
              rows={2}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            />
          </label>
        </div>
        <Button
          variant="primary"
          size="sm"
          loading={isBusy}
          disabled={!linkId || !message.trim()}
          onClick={() => void runAction({ action: "send_message", link_id: linkId, message: message.trim() })}
        >
          Отправить сообщение в Telegram
        </Button>
      </section>

      {/* Routing Simulator */}
      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div>
          <div className="text-14 font-medium text-primary">3. Симулятор маршрутизации уведомлений (Dry-Run)</div>
          <div className="text-12 text-tertiary">
            Проверяет без реальной отправки, дойдёт ли уведомление пользователю с учётом глобальных политик, тихих
            часов, ролей и фильтров событий.
          </div>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
          <label className="space-y-1">
            <span className="block font-medium text-primary">Пользователь</span>
            <select
              value={simUserId}
              onChange={(e) => setSimUserId(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              <option value="">Текущий администратор</option>
              {(targets?.users || []).map((u) => (
                <option key={u.id} value={u.id}>
                  {u.display_name || u.email} ({u.email})
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="block font-medium text-primary">Канал</span>
            <select
              value={simChannel}
              onChange={(e) => setSimChannel(e.target.value as "telegram" | "email")}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              <option value="telegram">Telegram</option>
              <option value="email">Email (SMTP)</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="block font-medium text-primary">Событие</span>
            <select
              value={simEvent}
              onChange={(e) => setSimEvent(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              {(
                targets?.notification_events || [
                  "comment",
                  "mention",
                  "assigned",
                  "state_change",
                  "issue_completed",
                  "property_change",
                  "time_budget",
                ]
              ).map((ev) => (
                <option key={ev} value={ev}>
                  {ev}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="block font-medium text-primary">Роль получателя</span>
            <select
              value={simRelation}
              onChange={(e) => setSimRelation(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              {(targets?.notification_relations || ["assigned", "created", "subscribed", "mentioned"]).map((rel) => (
                <option key={rel} value={rel}>
                  {rel}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1">
            <span className="block font-medium text-primary">Пространство (опционально)</span>
            <select
              value={simWorkspaceId}
              onChange={(e) => setSimWorkspaceId(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              <option value="">Любое</option>
              {(targets?.workspaces || []).map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.slug})
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 pt-6">
            <input type="checkbox" checked={simCompleted} onChange={(e) => setSimCompleted(e.target.checked)} />
            <span>Задача переведена в завершённый статус</span>
          </label>
        </div>
        <Button
          variant="primary"
          size="sm"
          loading={isBusy}
          onClick={() =>
            void runAction({
              action: "simulate_notification",
              user_id: simUserId || undefined,
              channel: simChannel,
              event_type: simEvent,
              relation: simRelation,
              workspace_id: simWorkspaceId || undefined,
              is_completed_state: simCompleted,
            })
          }
        >
          Проверить маршрутизацию
        </Button>
      </section>

      {result && (
        <section
          className={cn(
            "space-y-2 rounded-md border p-4",
            result.ok ? "border-success-subtle bg-success-subtle/20" : "border-danger-subtle bg-danger-subtle/20"
          )}
        >
          <div className="font-medium text-primary">
            Результат ({result.action}){typeof result.latency_ms === "number" ? ` · ${result.latency_ms} мс` : ""}
            {typeof result.will_deliver === "boolean" && (
              <span
                className={cn(
                  "ml-2 rounded-full px-2 py-0.5 text-11",
                  result.will_deliver
                    ? "bg-success-subtle text-success-primary"
                    : "bg-warning-subtle text-warning-primary"
                )}
              >
                {result.will_deliver ? "Будет доставлено" : "Не будет доставлено"}
              </span>
            )}
          </div>
          {result.reasons && result.reasons.length > 0 && (
            <ul className="list-disc pl-5 text-secondary">
              {result.reasons.map((r) => (
                <li key={r}>{r}</li>
              ))}
            </ul>
          )}
          <pre className="font-mono max-h-64 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
            {JSON.stringify(result, null, 2)}
          </pre>
        </section>
      )}
    </div>
  );
}
