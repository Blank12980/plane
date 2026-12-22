/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { AlertTriangle, ChevronLeft, ChevronRight, Eye, RefreshCw, Trash2, X } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type { TTelegramDeliveryLogDetail, TTelegramDeliveryLogStatus, TTelegramDeliveryMode } from "@plane/types";
import { AlertModalCore, Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const notificationsService = new NotificationsService();
const PAGE_SIZE = 50;

const STATUS_META: Record<TTelegramDeliveryLogStatus, { label: string; className: string }> = {
  sent: { label: "Отправлено", className: "bg-success-subtle text-success-primary" },
  failed: { label: "Ошибка", className: "bg-danger-subtle text-danger-primary" },
  retry: { label: "Повтор", className: "bg-warning-subtle text-warning-primary" },
  dead: { label: "Dead", className: "bg-danger-subtle text-danger-primary" },
  auth_error: { label: "Auth error", className: "bg-danger-subtle text-danger-primary" },
};

const MODE_LABELS: Record<string, string> = {
  webhook: "Webhook",
  polling: "Long polling",
  cloudflare_worker: "Cloudflare Worker",
};

const extractError = (err: unknown, fallback: string): string => {
  if (err && typeof err === "object" && "error" in err) {
    const msg = (err as Record<string, unknown>).error;
    if (typeof msg === "string" && msg.trim()) return msg;
  }
  return fallback;
};

export function TelegramLogsTab() {
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<TTelegramDeliveryLogStatus | "">("");
  const [modeFilter, setModeFilter] = useState<TTelegramDeliveryMode | "">("");
  const [days, setDays] = useState(30);
  const [offset, setOffset] = useState(0);

  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<TTelegramDeliveryLogDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const [isToggling, setIsToggling] = useState(false);
  const [isClearModalOpen, setIsClearModalOpen] = useState(false);
  const [isClearing, setIsClearing] = useState(false);

  const { data, error, isLoading, isValidating, mutate } = useSWR(
    ["TELEGRAM_DELIVERY_LOGS", search.trim(), statusFilter, modeFilter, days, offset],
    () =>
      notificationsService.adminTelegramLogs({
        q: search.trim() || undefined,
        status: statusFilter || undefined,
        delivery_mode: modeFilter || undefined,
        days,
        limit: PAGE_SIZE,
        offset,
      }),
    { refreshInterval: 20_000 }
  );

  const verboseEnabled = data?.verbose_logging_enabled ?? false;

  const toggleVerboseLogging = async (enabled: boolean) => {
    setIsToggling(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings({
        verbose_logging_enabled: enabled,
      });
      await globalMutate("TELEGRAM_ADMIN_OVERVIEW", updated, false);
      await mutate();
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: enabled ? "Подробное логирование включено" : "Подробное логирование выключено",
        message: enabled
          ? "Все исходящие сообщения Telegram-бота будут записываться с содержимым и статусами."
          : "Новые исходящие сообщения больше не записываются в подробный журнал.",
      });
    } catch (err) {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Не удалось обновить настройку",
        message: extractError(err, "Попробуйте ещё раз."),
      });
    } finally {
      setIsToggling(false);
    }
  };

  const openLogDetail = async (id: string) => {
    setSelectedLogId(id);
    setLoadingDetail(true);
    try {
      const detail = await notificationsService.adminTelegramLogDetail(id);
      setSelectedDetail(detail);
    } catch {
      setSelectedDetail(null);
    } finally {
      setLoadingDetail(false);
    }
  };

  const clearLogs = async () => {
    setIsClearing(true);
    try {
      const res = await notificationsService.adminClearTelegramLogs();
      setIsClearModalOpen(false);
      setSelectedLogId(null);
      setSelectedDetail(null);
      setOffset(0);
      await mutate();
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Журнал очищен",
        message: `Удалено записей: ${res.deleted}.`,
      });
    } catch (err) {
      setToast({
        type: TOAST_TYPE.ERROR,
        title: "Ошибка очистки",
        message: extractError(err, "Не удалось очистить журнал Telegram."),
      });
    } finally {
      setIsClearing(false);
    }
  };

  const totalFiltered = data?.total ?? 0;
  const counts = data?.counts ?? { total: 0, sent: 0, failed: 0, retry: 0, dead: 0, auth_error: 0 };

  return (
    <div className="space-y-4">
      <AlertModalCore
        isOpen={isClearModalOpen}
        handleClose={() => setIsClearModalOpen(false)}
        handleSubmit={() => void clearLogs()}
        isSubmitting={isClearing}
        title="Очистить подробные логи Telegram?"
        content="Все сохранённые записи журнала отправки сообщений Telegram-бота будут безвозвратно удалены из базы данных."
        primaryButtonText={{ loading: "Удаление...", default: "Очистить логи" }}
        secondaryButtonText="Отмена"
        variant="danger"
      />

      {/* Toggle banner */}
      <div className="space-y-3 rounded-md border border-subtle bg-layer-1 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-14 font-medium text-primary">
              Подробное логирование Telegram-бота
              <span
                className={cn(
                  "rounded-full px-2 py-0.5 text-11",
                  verboseEnabled ? "bg-success-subtle text-success-primary" : "bg-layer-2 text-tertiary"
                )}
              >
                {verboseEnabled ? "Включено" : "Выключено"}
              </span>
            </div>
            <p className="text-12 text-secondary">
              Когда включено, записываются все исходящие сообщения бота во всех режимах (Webhook, Long polling,
              Cloudflare Worker) с отправителем, получателем, текстом, payload и всеми статусами доставки. Токены бота и
              секреты автоматически редактируются.
            </p>
          </div>
          <ToggleSwitch
            value={verboseEnabled}
            onChange={(next) => void toggleVerboseLogging(next)}
            disabled={isToggling || isLoading}
            size="sm"
          />
        </div>
        {verboseEnabled && (
          <div
            role="status"
            className="flex items-start gap-2 rounded-md border border-warning-strong/40 bg-warning-subtle p-2.5 text-12 text-primary"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 flex-shrink-0 text-warning-primary" />
            <span>
              Внимание: журнал сохраняет полный текст уведомлений, ответов бота и комментариев пользователей. Отключайте
              и очищайте логи после завершения диагностики.
            </span>
          </div>
        )}
      </div>

      {/* Stats + actions */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid flex-1 gap-3 sm:grid-cols-3 lg:grid-cols-6">
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Всего</div>
            <div className="mt-1 text-16 font-semibold text-primary">{counts.total}</div>
          </div>
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Отправлено</div>
            <div className="mt-1 text-16 font-semibold text-success-primary">{counts.sent}</div>
          </div>
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Ошибки</div>
            <div className="mt-1 text-16 font-semibold text-danger-primary">{counts.failed}</div>
          </div>
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Повтор</div>
            <div className="mt-1 text-16 font-semibold text-warning-primary">{counts.retry}</div>
          </div>
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Dead</div>
            <div className="mt-1 text-16 font-semibold text-danger-primary">{counts.dead}</div>
          </div>
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Auth error</div>
            <div className="mt-1 text-16 font-semibold text-danger-primary">{counts.auth_error}</div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" onClick={() => void mutate()} loading={isValidating}>
            <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
            Обновить
          </Button>
          <Button
            variant="error-outline"
            size="sm"
            onClick={() => setIsClearModalOpen(true)}
            disabled={counts.total === 0 && totalFiltered === 0}
          >
            <Trash2 className="mr-1.5 h-3.5 w-3.5" />
            Очистить логи
          </Button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-md border border-subtle bg-layer-1 p-3 text-13">
        <input
          type="text"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setOffset(0);
          }}
          placeholder="Поиск по тексту, получателю, email, @username, chat_id или ошибке..."
          className="min-w-[220px] flex-1 rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        />
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as TTelegramDeliveryLogStatus | "");
            setOffset(0);
          }}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все статусы</option>
          <option value="sent">Отправлено</option>
          <option value="failed">Ошибка</option>
          <option value="retry">Повтор</option>
          <option value="dead">Dead</option>
          <option value="auth_error">Auth error</option>
        </select>
        <select
          value={modeFilter}
          onChange={(e) => {
            setModeFilter(e.target.value as TTelegramDeliveryMode | "");
            setOffset(0);
          }}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все режимы</option>
          <option value="webhook">Webhook</option>
          <option value="polling">Long polling</option>
          <option value="cloudflare_worker">Cloudflare Worker</option>
        </select>
        <select
          value={days}
          onChange={(e) => {
            setDays(Number(e.target.value));
            setOffset(0);
          }}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value={1}>За 24 часа</option>
          <option value={7}>За 7 дней</option>
          <option value={30}>За 30 дней</option>
          <option value={90}>За 90 дней</option>
        </select>
      </div>

      {/* Inspector */}
      {selectedLogId && (
        <section className="space-y-4 rounded-md border border-accent-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between border-b border-subtle pb-2">
            <div className="text-14 font-semibold text-primary">Инспектор сообщения Telegram</div>
            <button
              type="button"
              onClick={() => {
                setSelectedLogId(null);
                setSelectedDetail(null);
              }}
              className="rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          {loadingDetail ? (
            <Loader className="space-y-2">
              <Loader.Item height="40px" />
              <Loader.Item height="140px" />
            </Loader>
          ) : selectedDetail ? (
            <div className="space-y-4 text-13">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={cn(
                    "rounded-full px-2.5 py-0.5 text-11 font-medium",
                    STATUS_META[selectedDetail.status]?.className || "bg-layer-2 text-secondary"
                  )}
                >
                  {STATUS_META[selectedDetail.status]?.label || selectedDetail.status}
                </span>
                <span className="rounded bg-layer-2 px-2 py-0.5 text-11 text-secondary">
                  {MODE_LABELS[selectedDetail.delivery_mode] || selectedDetail.delivery_mode || "—"}
                </span>
                {selectedDetail.event_type && (
                  <span className="font-mono rounded bg-layer-2 px-2 py-0.5 text-11 text-secondary">
                    {selectedDetail.event_type}
                  </span>
                )}
                <span className="text-12 text-tertiary">
                  {selectedDetail.created_at ? new Date(selectedDetail.created_at).toLocaleString("ru-RU") : "—"}
                </span>
                {selectedDetail.duration_ms !== null && (
                  <span className="font-mono text-12 text-tertiary">{selectedDetail.duration_ms} мс</span>
                )}
              </div>

              <div className="grid gap-2 rounded-md border border-subtle bg-layer-1 p-3 text-12 sm:grid-cols-2">
                <div>
                  <span className="text-tertiary">Отправитель (бот): </span>
                  <span className="font-mono text-primary">
                    {selectedDetail.bot_username ? `@${selectedDetail.bot_username}` : "—"}
                  </span>
                </div>
                <div>
                  <span className="text-tertiary">Chat ID: </span>
                  <span className="font-mono text-primary">{selectedDetail.chat_id}</span>
                </div>
                <div>
                  <span className="text-tertiary">Получатель: </span>
                  <span className="text-primary">
                    {selectedDetail.recipient_display || "—"}
                    {selectedDetail.recipient_email ? ` (${selectedDetail.recipient_email})` : ""}
                  </span>
                </div>
                <div>
                  <span className="text-tertiary">Telegram username: </span>
                  <span className="font-mono text-primary">
                    {selectedDetail.recipient_username ? `@${selectedDetail.recipient_username}` : "—"}
                  </span>
                </div>
                <div>
                  <span className="text-tertiary">HTTP / Error code: </span>
                  <span className="font-mono text-primary">
                    {selectedDetail.http_status ?? "—"} / {selectedDetail.error_code ?? "—"}
                  </span>
                </div>
                <div>
                  <span className="text-tertiary">Message ID / Proxy: </span>
                  <span className="font-mono text-primary">
                    {selectedDetail.telegram_message_id ?? "—"} / {selectedDetail.proxy_used ? "да" : "нет"}
                  </span>
                </div>
                {selectedDetail.parse_mode && (
                  <div>
                    <span className="text-tertiary">Parse mode: </span>
                    <span className="font-mono text-primary">{selectedDetail.parse_mode}</span>
                  </div>
                )}
                {selectedDetail.delivery_id && (
                  <div className="sm:col-span-2">
                    <span className="text-tertiary">Delivery ID: </span>
                    <span className="font-mono break-all text-primary">{selectedDetail.delivery_id}</span>
                  </div>
                )}
              </div>

              {selectedDetail.error_message && (
                <div className="rounded-md border border-danger-strong/40 bg-danger-subtle p-3 text-12 text-danger-primary">
                  <div className="font-medium">Ошибка доставки</div>
                  <pre className="font-mono mt-1 text-12 break-words whitespace-pre-wrap">
                    {selectedDetail.error_message}
                  </pre>
                </div>
              )}

              <div className="space-y-1.5">
                <div className="text-12 font-medium text-secondary">Текст сообщения</div>
                <pre className="font-mono max-h-96 overflow-auto rounded-md border border-subtle bg-layer-1 p-3 text-12 break-words whitespace-pre-wrap text-primary">
                  {selectedDetail.message_text || "(текст пуст)"}
                </pre>
              </div>

              <div className="space-y-1.5">
                <div className="text-12 font-medium text-secondary">Payload</div>
                <pre className="font-mono max-h-72 overflow-auto rounded-md border border-subtle bg-layer-1 p-3 text-12 break-words whitespace-pre-wrap text-secondary">
                  {JSON.stringify(selectedDetail.payload ?? {}, null, 2)}
                </pre>
              </div>
            </div>
          ) : (
            <p className="text-13 text-danger-primary">Не удалось загрузить детали сообщения.</p>
          )}
        </section>
      )}

      {/* Table */}
      {isLoading ? (
        <Loader className="space-y-3">
          <Loader.Item height="48px" />
          <Loader.Item height="48px" />
        </Loader>
      ) : error ? (
        <p className="text-13 text-danger-primary">Не удалось загрузить подробные логи Telegram.</p>
      ) : data && data.results.length > 0 ? (
        <>
          <div className="overflow-x-auto rounded-md border border-subtle">
            <table className="w-full text-13">
              <thead className="bg-layer-1 text-tertiary">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Время / Режим</th>
                  <th className="px-3 py-2 text-left font-medium">Отправитель</th>
                  <th className="px-3 py-2 text-left font-medium">Получатель</th>
                  <th className="px-3 py-2 text-left font-medium">Событие и текст</th>
                  <th className="px-3 py-2 text-left font-medium">HTTP / Задержка</th>
                  <th className="px-3 py-2 text-left font-medium">Статус</th>
                  <th className="px-3 py-2 text-right font-medium">Детали</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle">
                {data.results.map((row) => {
                  const meta = STATUS_META[row.status];
                  const recipientPrimary =
                    row.recipient_email ||
                    (row.recipient_username ? `@${row.recipient_username}` : "") ||
                    row.recipient_display ||
                    `chat ${row.chat_id}`;
                  return (
                    <tr
                      key={row.id}
                      className={cn(
                        "cursor-pointer text-primary hover:bg-layer-1-hover",
                        selectedLogId === row.id && "bg-accent-subtle/20"
                      )}
                      onClick={() => void openLogDetail(row.id)}
                    >
                      <td className="px-3 py-2 text-12 whitespace-nowrap text-secondary">
                        <div>{row.created_at ? new Date(row.created_at).toLocaleString("ru-RU") : "—"}</div>
                        <div className="text-11 text-tertiary">
                          {MODE_LABELS[row.delivery_mode] || row.delivery_mode || "—"}
                        </div>
                      </td>
                      <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-secondary">
                        {row.bot_username ? `@${row.bot_username}` : "—"}
                      </td>
                      <td className="max-w-[220px] px-3 py-2 text-12">
                        <div className="truncate text-primary" title={recipientPrimary}>
                          {recipientPrimary}
                        </div>
                        <div className="font-mono text-11 text-tertiary">
                          {row.recipient_username ? `@${row.recipient_username} · ` : ""}
                          {row.chat_id}
                        </div>
                      </td>
                      <td className="max-w-[320px] px-3 py-2">
                        <div className="font-mono truncate text-11 text-tertiary">{row.event_type || "message"}</div>
                        <div className="truncate text-12 text-primary">
                          {row.error_message || row.message_preview || "—"}
                        </div>
                      </td>
                      <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-secondary">
                        {row.http_status ?? "—"} / {row.duration_ms !== null ? `${row.duration_ms} мс` : "—"}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        <span
                          className={cn(
                            "rounded-full px-2 py-0.5 text-11",
                            meta?.className || "bg-layer-2 text-secondary"
                          )}
                        >
                          {meta?.label || row.status}
                        </span>
                      </td>
                      <td className="px-3 py-2 text-right">
                        <button
                          type="button"
                          className="rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                          title="Открыть сообщение"
                          onClick={(e) => {
                            e.stopPropagation();
                            void openLogDetail(row.id);
                          }}
                        >
                          <Eye className="h-4 w-4" />
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {totalFiltered > PAGE_SIZE && (
            <div className="flex items-center justify-between text-12 text-secondary">
              <span>
                Показано {offset + 1}–{Math.min(offset + PAGE_SIZE, totalFiltered)} из {totalFiltered}
              </span>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  <ChevronLeft className="mr-1 h-3.5 w-3.5" />
                  Назад
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={offset + PAGE_SIZE >= totalFiltered}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                >
                  Вперёд
                  <ChevronRight className="ml-1 h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
          )}
        </>
      ) : (
        <div className="rounded-md border border-subtle px-4 py-10 text-center text-13 text-tertiary">
          {verboseEnabled
            ? "За выбранный период записей отправки Telegram не найдено."
            : "Подробное логирование Telegram выключено. Включите переключатель выше, чтобы начать записывать все исходящие сообщения бота."}
        </div>
      )}
    </div>
  );
}
