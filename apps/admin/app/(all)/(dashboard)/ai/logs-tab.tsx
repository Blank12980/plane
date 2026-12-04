/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR from "swr";
import { Eye, Image as ImageIcon, RefreshCw, Wrench, X } from "lucide-react";
import { Button } from "@plane/propel/button";
import { AiManagementService } from "@plane/services";
import type { TAIRequestLogDetail } from "@plane/types";
import { Loader } from "@plane/ui";
import { cn } from "@plane/utils";
import { AIRequestLogInspector } from "./log-inspector";

const aiService = new AiManagementService();

export function AILogsTab() {
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [callerFilter, setCallerFilter] = useState("");
  const [days, setDays] = useState(30);
  const [selectedLogId, setSelectedLogId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<TAIRequestLogDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);

  const { data, error, isLoading, isValidating, mutate } = useSWR(
    ["AI_LOGS", search.trim(), statusFilter, callerFilter, days],
    () =>
      aiService.listLogs({
        limit: 100,
        days,
        q: search.trim() || undefined,
        status: statusFilter || undefined,
        caller: callerFilter || undefined,
      }),
    { refreshInterval: 20_000 }
  );

  const openLogDetail = async (id: string) => {
    setSelectedLogId(id);
    setLoadingDetail(true);
    try {
      const detail = await aiService.getLogDetail(id);
      setSelectedDetail(detail);
    } catch {
      setSelectedDetail(null);
    } finally {
      setLoadingDetail(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-13 text-secondary">
          Полный журнал всех вызовов ИИ: промпты и входные изображения, переданные и вызванные инструменты, провайдер,
          токены (входные/кэшированные/выходные), стоимость, задержки на всех уровнях и сгенерированные изображения.
        </p>
        <Button variant="secondary" size="sm" onClick={() => void mutate()} loading={isValidating}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          Обновить
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-md border border-subtle bg-layer-1 p-3 text-13">
        <input
          type="text"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Поиск по ID модели..."
          className="min-w-[200px] flex-1 rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        />
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все статусы</option>
          <option value="success">Успешно</option>
          <option value="error">Ошибка</option>
          <option value="timeout">Таймаут</option>
          <option value="rate_limited">Лимит RPM/токенов</option>
          <option value="budget_exceeded">Лимит бюджета</option>
          <option value="key_expired">Ключ истёк</option>
        </select>
        <select
          value={callerFilter}
          onChange={(e) => setCallerFilter(e.target.value)}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value="">Все источники</option>
          <option value="playground">Playground</option>
          <option value="benchmark">Бенчмарк</option>
          <option value="gpt_endpoint">Задачи (GPT)</option>
          <option value="workspace_gpt">Пространство (GPT)</option>
          <option value="api">API</option>
        </select>
        <select
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
        >
          <option value={1}>За 24 часа</option>
          <option value={7}>За 7 дней</option>
          <option value={30}>За 30 дней</option>
          <option value={90}>За 90 дней</option>
        </select>
      </div>

      {selectedLogId && (
        <section className="space-y-3 rounded-md border border-accent-subtle bg-surface-1 p-4">
          <div className="flex items-center justify-between border-b border-subtle pb-2">
            <div className="text-14 font-semibold text-primary">Инспектор AI-запроса</div>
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
              <Loader.Item height="120px" />
            </Loader>
          ) : selectedDetail ? (
            <AIRequestLogInspector log={selectedDetail} />
          ) : (
            <p className="text-13 text-danger-primary">Не удалось загрузить детали записи журнала.</p>
          )}
        </section>
      )}

      {isLoading ? (
        <Loader className="space-y-3">
          <Loader.Item height="48px" />
          <Loader.Item height="48px" />
        </Loader>
      ) : error ? (
        <p className="text-13 text-danger-primary">Не удалось загрузить журнал запросов ИИ.</p>
      ) : data && data.results.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-subtle">
          <table className="w-full text-13">
            <thead className="bg-layer-1 text-tertiary">
              <tr>
                <th className="px-3 py-2 text-left font-medium">Время</th>
                <th className="px-3 py-2 text-left font-medium">Модель / Провайдер</th>
                <th className="px-3 py-2 text-left font-medium">Токены (вх/кэш/вых)</th>
                <th className="px-3 py-2 text-left font-medium">Цена</th>
                <th className="px-3 py-2 text-left font-medium">Задержка (TTFB / всего)</th>
                <th className="px-3 py-2 text-left font-medium">Артефакты</th>
                <th className="px-3 py-2 text-left font-medium">Статус</th>
                <th className="px-3 py-2 text-right font-medium">Детали</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle">
              {data.results.map((row) => (
                <tr
                  key={row.id}
                  className={cn(
                    "cursor-pointer text-primary hover:bg-layer-1-hover",
                    selectedLogId === row.id && "bg-accent-subtle/20"
                  )}
                  onClick={() => void openLogDetail(row.id)}
                >
                  <td className="px-3 py-2 text-12 whitespace-nowrap text-secondary">
                    <div>{new Date(row.created_at).toLocaleString("ru-RU")}</div>
                    <div className="text-11 text-tertiary">{row.caller}</div>
                  </td>
                  <td className="px-3 py-2">
                    <div className="font-medium">{row.model_info.name || row.model_info.model_id}</div>
                    <div className="text-11 text-tertiary">
                      {row.provider_info.name} · <code>{row.model_info.model_id}</code>
                    </div>
                  </td>
                  <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-secondary">
                    {row.tokens.input} / <span className="text-accent-primary">{row.tokens.cached}</span> /{" "}
                    {row.tokens.output}
                  </td>
                  <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-primary">
                    ${Number(row.cost.total_usd || 0).toFixed(5)}
                  </td>
                  <td className="font-mono px-3 py-2 text-12 whitespace-nowrap text-secondary">
                    {row.latencies.ttfb_ms ?? "—"} / {row.latencies.total_ms ?? "—"} мс
                  </td>
                  <td className="px-3 py-2 text-12 whitespace-nowrap text-secondary">
                    <div className="flex items-center gap-2">
                      {(row.input_images_count > 0 || row.output_images_count > 0) && (
                        <span
                          className="inline-flex items-center gap-0.5 rounded bg-layer-2 px-1.5 py-0.5 text-11"
                          title={`Входных изображений: ${row.input_images_count}, выходных: ${row.output_images_count}`}
                        >
                          <ImageIcon className="h-3 w-3" />
                          {row.input_images_count}/{row.output_images_count}
                        </span>
                      )}
                      {(row.tools_provided_count > 0 || row.tool_calls_count > 0) && (
                        <span
                          className="inline-flex items-center gap-0.5 rounded bg-layer-2 px-1.5 py-0.5 text-11"
                          title={`Передано инструментов: ${row.tools_provided_count}, вызвано: ${row.tool_calls_count}`}
                        >
                          <Wrench className="h-3 w-3" />
                          {row.tool_calls_count}/{row.tools_provided_count}
                        </span>
                      )}
                      {row.input_images_count === 0 &&
                        row.output_images_count === 0 &&
                        row.tools_provided_count === 0 &&
                        row.tool_calls_count === 0 && <span className="text-tertiary">—</span>}
                    </div>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 text-11",
                        row.status === "success"
                          ? "bg-success-subtle text-success-primary"
                          : "bg-danger-subtle text-danger-primary"
                      )}
                    >
                      {row.status}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-right">
                    <button
                      type="button"
                      className="rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                      title="Открыть инспектор"
                      onClick={(e) => {
                        e.stopPropagation();
                        void openLogDetail(row.id);
                      }}
                    >
                      <Eye className="h-4 w-4" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-md border border-subtle px-4 py-10 text-center text-13 text-tertiary">
          Записей в журнале AI-запросов пока нет. Протестируйте модель в Playground или запустите бенчмарк.
        </div>
      )}
    </div>
  );
}
