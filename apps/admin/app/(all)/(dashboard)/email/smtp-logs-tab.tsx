/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { AlertTriangle, ChevronLeft, ChevronRight, Eye, Paperclip, RefreshCw, Trash2, X } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type { TSmtpDeliveryLogDetail, TSmtpDeliveryLogStatus } from "@plane/types";
import { AlertModalCore, Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const notificationsService = new NotificationsService();
const PAGE_SIZE = 50;

const STATUS_META: Record<TSmtpDeliveryLogStatus, { label: string; className: string }> = {
  sent: { label: "Отправлено", className: "bg-success-subtle text-success-primary" },
  failed: { label: "Ошибка", className: "bg-danger-subtle text-danger-primary" },
};

const SOURCE_LABELS: Record<string, string> = {
  notification: "Уведомление",
  auth: "Авторизация",
  invite: "Приглашение",
  mail: "Почта Gizmo",
  playground: "Playground",
  test: "Тест SMTP",
  export: "Экспорт",
  smtp: "SMTP",
};

const formatBytes = (bytes: number): string => {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 Б";
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
};

const extractError = (err: unknown, fallback: string): string => {
  if (err && typeof err === "object" && "error" in err) {
    const msg = (err as Record<string, unknown>).error;
    if (typeof msg === "string" && msg.trim()) return msg;
  }
  return fallback;
};

export function SmtpLogsTab() {
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<TSmtpDeliveryLogStatus | "">("");
  const [sourceFilter, setSourceFilter] = useState("");
  const [days, setDays] = useState(30);
  const [offset, setOffset] = useState(0);

  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<TSmtpDeliveryLogDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [contentView, setContentView] = useState<"text" | "html">("text");

  const [isToggling, setIsToggling] = useState(false);
  const [isClearModalOpen, setIsClearModalOpen] = useState(false);
  const [isClearing, setIsClearing] = useState(false);

  const { data, error, isLoading, isValidating, mutate } = useSWR(
    ["SMTP_DELIVERY_LOGS", search.trim(), statusFilter, sourceFilter, days, offset],
    () =>
      notificationsService.adminSmtpLogs({
        q: search.trim() || undefined,
        status: statusFilter || undefined,
        source: sourceFilter || undefined,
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
      const updated = await notificationsService.adminUpdateEmailNotificationSettings({
        verbose_logging_enabled: enabled,
      });
      await globalMutate("EMAIL_NOTIFICATIONS_ADMIN_OVERVIEW", updated, false);
      await mutate();
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: enabled ? "Подробное логирование включено" : "Подробное логирование выключено",
        message: enabled
          ? "Все исходящие SMTP-письма будут записываться вместе с содержимым и статусами."
          : "Новые исходящие письма больше не записываются в подробный журнал.",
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
    setContentView("text");
    try {
      const detail = await notificationsService.adminSmtpLogDetail(id);
      setSelectedDetail(detail);
      if (!detail.body_text && detail.body_html) {
        setContentView("html");
      }
    } catch {
      setSelectedDetail(null);
    } finally {
      setLoadingDetail(false);
    }
  };

  const clearLogs = async () => {
    setIsClearing(true);
    try {
      const res = await notificationsService.adminClearSmtpLogs();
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
        message: extractError(err, "Не удалось очистить журнал SMTP."),
      });
    } finally {
      setIsClearing(false);
    }
  };

  const totalFiltered = data?.total ?? 0;
  const counts = data?.counts ?? { total: 0, sent: 0, failed: 0 };

  return (
    <div className="space-y-4">
      <AlertModalCore
        isOpen={isClearModalOpen}
        handleClose={() => setIsClearModalOpen(false)}
        handleSubmit={() => void clearLogs()}
        isSubmitting={isClearing}
        title="Очистить подробные логи SMTP?"
        content="Все сохранённые записи журнала отправки писем будут безвозвратно удалены из базы данных."
        primaryButtonText={{ loading: "Удаление...", default: "Очистить логи" }}
        secondaryButtonText="Отмена"
        variant="danger"
      />

      {/* Toggle banner */}
      <div className="space-y-3 rounded-md border border-subtle bg-layer-1 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-14 font-medium text-primary">
              Подробное логирование отправки SMTP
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
              Когда включено, логируются абсолютно все исходящие письма через SMTP (уведомления, авторизация,
              приглашения, тесты, Playground, исходящая почта Gizmo) с отправителем, получателями, содержимым и статусом
              доставки.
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
              Внимание: журнал сохраняет полное содержимое писем, включая возможные ссылки для входа, сброса пароля и
              конфиденциальные комментарии. Отключайте и очищайте логи после завершения диагностики.
            </span>
          </div>
        )}
      </div>

      {/* Stats + actions */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid flex-1 gap-3 sm:grid-cols-3">
          <div className="rounded-md border border-subtle p-3">
            <div className="text-11 text-tertiary">Всего за период</div>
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
          placeholder="Поиск по теме, отправителю, получателю, тексту или ошибке..."
          className="min-w-[220px] flex-1 rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        />
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value as TSmtpDeliveryLogStatus | "");
            setOffset(0);
          }}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все статусы</option>
          <option value="sent">Отправлено</option>
          <option value="failed">Ошибка</option>
        </select>
        <select
          value={sourceFilter}
          onChange={(e) => {
            setSourceFilter(e.target.value);
            setOffset(0);
          }}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все источники</option>
          <option value="notification">Уведомления</option>
          <option value="auth">Авторизация</option>
          <option value="invite">Приглашения</option>
          <option value="mail">Почта Gizmo</option>
          <option value="playground">Playground</option>
          <option value="test">Тест SMTP</option>
          <option value="export">Экспорт</option>
          <option value="smtp">SMTP</option>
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
            <div className="text-14 font-semibold text-primary">Инспектор SMTP-письма</div>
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
                  {SOURCE_LABELS[selectedDetail.source] || selectedDetail.source}
                </span>
                <span className="text-12 text-tertiary">
                  {selectedDetail.created_at ? new Date(selectedDetail.created_at).toLocaleString("ru-RU") : "—"}
                </span>
                {selectedDetail.duration_ms !== null && (
                  <span className="font-mono text-12 text-tertiary">{selectedDetail.duration_ms} мс</span>
                )}
              </div>

              <div className="grid gap-2 rounded-md border border-subtle bg-layer-1 p-3 text-12 sm:grid-cols-2">
                <div>
                  <span className="text-tertiary">Отправитель (From): </span>
                  <span className="break-all text-primary">{selectedDetail.from_email || "—"}</span>
                </div>
                <div>
                  <span className="text-tertiary">Сервер: </span>
                  <span className="font-mono text-primary">
                    {selectedDetail.smtp_host || "—"}:{selectedDetail.smtp_port ?? "—"}{" "}
                    {selectedDetail.use_ssl ? "(SSL)" : selectedDetail.use_tls ? "(TLS)" : "(plain)"}
                  </span>
                </div>
                <div className="sm:col-span-2">
                  <span className="text-tertiary">Получатели (To): </span>
                  <span className="break-all text-primary">
                    {selectedDetail.to_emails.length > 0 ? selectedDetail.to_emails.join(", ") : "—"}
                  </span>
                </div>
                {selectedDetail.cc_emails.length > 0 && (
                  <div className="sm:col-span-2">
                    <span className="text-tertiary">Копия (Cc): </span>
                    <span className="break-all text-primary">{selectedDetail.cc_emails.join(", ")}</span>
                  </div>
                )}
                {selectedDetail.bcc_emails.length > 0 && (
                  <div className="sm:col-span-2">
                    <span className="text-tertiary">Скрытая копия (Bcc): </span>
                    <span className="break-all text-primary">{selectedDetail.bcc_emails.join(", ")}</span>
                  </div>
                )}
                {selectedDetail.reply_to.length > 0 && (
                  <div className="sm:col-span-2">
                    <span className="text-tertiary">Reply-To: </span>
                    <span className="break-all text-primary">{selectedDetail.reply_to.join(", ")}</span>
                  </div>
                )}
                <div className="sm:col-span-2">
                  <span className="text-tertiary">Тема: </span>
                  <span className="font-medium text-primary">{selectedDetail.subject || "(без темы)"}</span>
                </div>
              </div>

              {selectedDetail.error_message && (
                <div className="rounded-md border border-danger-strong/40 bg-danger-subtle p-3 text-12 text-danger-primary">
                  <div className="font-medium">Ошибка отправки</div>
                  <pre className="font-mono mt-1 text-12 break-words whitespace-pre-wrap">
                    {selectedDetail.error_message}
                  </pre>
                </div>
              )}

              {selectedDetail.attachments.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-12 font-medium text-secondary">
                    <Paperclip className="h-3.5 w-3.5" />
                    Вложения ({selectedDetail.attachments.length})
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {selectedDetail.attachments.map((att) => (
                      <div
                        key={`${att.filename}:${att.content_type}:${att.size_bytes}`}
                        className="rounded border border-subtle bg-layer-1 px-2.5 py-1 text-12 text-primary"
                      >
                        {att.filename || "без имени"}{" "}
                        <span className="text-11 text-tertiary">
                          ({att.content_type}, {formatBytes(att.size_bytes)})
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="space-y-2">
                <div className="flex items-center gap-2 border-b border-subtle">
                  <button
                    type="button"
                    onClick={() => setContentView("text")}
                    className={cn("-mb-px border-b-2 px-3 py-1.5 text-12 transition-colors", {
                      "border-primary font-medium text-primary": contentView === "text",
                      "border-transparent text-tertiary hover:text-secondary": contentView !== "text",
                    })}
                  >
                    Текстовая версия
                  </button>
                  <button
                    type="button"
                    onClick={() => setContentView("html")}
                    className={cn("-mb-px border-b-2 px-3 py-1.5 text-12 transition-colors", {
                      "border-primary font-medium text-primary": contentView === "html",
                      "border-transparent text-tertiary hover:text-secondary": contentView !== "html",
                    })}
                  >
                    HTML-исходник
                  </button>
                </div>
                {selectedDetail.body_truncated && (
                  <div className="text-11 text-warning-primary">
                    Содержимое письма было обрезано по лимиту размера хранения.
                  </div>
                )}
                {contentView === "text" ? (
                  <pre className="font-mono max-h-96 overflow-auto rounded-md border border-subtle bg-layer-1 p-3 text-12 break-words whitespace-pre-wrap text-primary">
                    {selectedDetail.body_text || "(текстовая часть пуста)"}
                  </pre>
                ) : (
                  <pre className="font-mono max-h-96 overflow-auto rounded-md border border-subtle bg-layer-1 p-3 text-12 break-words whitespace-pre-wrap text-primary">
                    {selectedDetail.body_html || "(HTML-версия отсутствует)"}
                  </pre>
                )}
              </div>
            </div>
          ) : (
            <p className="text-13 text-danger-primary">Не удалось загрузить детали письма.</p>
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
        <p className="text-13 text-danger-primary">Не удалось загрузить подробные логи SMTP.</p>
      ) : data && data.results.length > 0 ? (
        <>
          <div className="overflow-x-auto rounded-md border border-subtle">
            <table className="w-full text-13">
              <thead className="bg-layer-1 text-tertiary">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Время / Источник</th>
                  <th className="px-3 py-2 text-left font-medium">Отправитель</th>
                  <th className="px-3 py-2 text-left font-medium">Получатели</th>
                  <th className="px-3 py-2 text-left font-medium">Тема и фрагмент</th>
                  <th className="px-3 py-2 text-left font-medium">Задержка</th>
                  <th className="px-3 py-2 text-left font-medium">Статус</th>
                  <th className="px-3 py-2 text-right font-medium">Детали</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle">
                {data.results.map((row) => {
                  const meta = STATUS_META[row.status];
                  const recipientsSummary = [...row.to_emails, ...row.cc_emails, ...row.bcc_emails].join(", ");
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
                        <div className="text-11 text-tertiary">{SOURCE_LABELS[row.source] || row.source}</div>
                      </td>
                      <td className="max-w-[200px] truncate px-3 py-2 text-12 text-secondary" title={row.from_email}>
                        {row.from_email || "—"}
                      </td>
                      <td className="max-w-[220px] truncate px-3 py-2 text-12 text-primary" title={recipientsSummary}>
                        {recipientsSummary || "—"}
                      </td>
                      <td className="max-w-[320px] px-3 py-2">
                        <div className="truncate font-medium text-primary" title={row.subject}>
                          {row.subject || "(без темы)"}
                          {row.attachments_count > 0 && (
                            <span className="font-normal ml-1.5 inline-flex items-center gap-0.5 text-11 text-tertiary">
                              <Paperclip className="h-3 w-3" />
                              {row.attachments_count}
                            </span>
                          )}
                        </div>
                        <div className="truncate text-11 text-tertiary">
                          {row.error_message || row.body_preview || "—"}
                        </div>
                      </td>
                      <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-secondary">
                        {row.duration_ms !== null ? `${row.duration_ms} мс` : "—"}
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
                          title="Открыть письмо"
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
            ? "За выбранный период записей отправки SMTP не найдено."
            : "Подробное логирование SMTP выключено. Включите переключатель выше, чтобы начать записывать все исходящие письма."}
        </div>
      )}
    </div>
  );
}
