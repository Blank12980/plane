/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR from "swr";
import { RefreshCw } from "lucide-react";
// gizmo imports
import { Button } from "@plane/propel/button";
import { McpService } from "@plane/services";
import { Loader } from "@plane/ui";
import { cn } from "@plane/utils";

const mcpService = new McpService();

export function McpActivityTab() {
  const [toolFilter, setToolFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | "ok" | "error">("");
  const [days, setDays] = useState<number>(7);

  const { data, error, isLoading, isValidating, mutate } = useSWR(
    ["MCP_ACTIVITY", toolFilter.trim(), statusFilter, days],
    () =>
      mcpService.adminActivity({
        limit: 150,
        days,
        tool: toolFilter.trim() || undefined,
        status: statusFilter || undefined,
      }),
    {
      refreshInterval: 15_000,
    }
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-13 text-secondary">
          Последние вызовы MCP-инструментов и ресурсов. В журнале фиксируются инструмент, пользователь, маршрут,
          задержка и HTTP-статус — токены и секреты никогда не сохраняются и не отображаются.
        </p>
        <Button variant="secondary" size="sm" onClick={() => void mutate()} loading={isValidating}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          Обновить
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-3 rounded-md border border-subtle bg-layer-1 p-3 text-13">
        <input
          type="text"
          value={toolFilter}
          onChange={(e) => setToolFilter(e.target.value)}
          placeholder="Фильтр по инструменту (например list_projects)..."
          className="min-w-[220px] flex-1 rounded border border-subtle bg-surface-1 px-2.5 py-1.5 text-primary"
        />
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value as "" | "ok" | "error")}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5 text-primary"
        >
          <option value="">Все статусы</option>
          <option value="ok">Успешные (2xx/3xx)</option>
          <option value="error">Ошибки (4xx/5xx)</option>
        </select>
        <select
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
          className="rounded border border-subtle bg-surface-1 px-2.5 py-1.5 text-primary"
        >
          <option value={1}>За 24 часа</option>
          <option value={7}>За 7 дней</option>
          <option value={30}>За 30 дней</option>
        </select>
      </div>

      {isLoading ? (
        <Loader className="space-y-3">
          <Loader.Item height="40px" />
          <Loader.Item height="40px" />
        </Loader>
      ) : error ? (
        <p role="alert" className="text-13 text-danger-primary">
          Не удалось загрузить журнал вызовов MCP.
        </p>
      ) : data && data.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-subtle">
          <table className="w-full text-13">
            <thead className="bg-layer-1 text-tertiary">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Время</th>
                <th className="px-4 py-2 text-left font-medium">Инструмент</th>
                <th className="px-4 py-2 text-left font-medium">Пользователь</th>
                <th className="px-4 py-2 text-left font-medium">Запрос</th>
                <th className="px-4 py-2 text-left font-medium">Задержка</th>
                <th className="px-4 py-2 text-left font-medium">Статус</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle">
              {data.map((call) => (
                <tr key={call.id} className="text-primary">
                  <td className="px-4 py-2 whitespace-nowrap text-secondary">
                    {new Date(call.created_at).toLocaleString("ru-RU")}
                  </td>
                  <td className="px-4 py-2 font-medium">
                    {call.tool ?? <span className="text-tertiary">прямой MCP-токен</span>}
                  </td>
                  <td className="px-4 py-2 text-secondary">
                    {call.user ? (
                      <span title={call.user.email}>{call.user.display_name || call.user.email}</span>
                    ) : (
                      <span className="text-tertiary">—</span>
                    )}
                  </td>
                  <td
                    className="font-mono max-w-80 truncate px-4 py-2 text-12 text-secondary"
                    title={`${call.method} ${call.path}`}
                  >
                    {call.method} {call.path}
                  </td>
                  <td className="px-4 py-2 whitespace-nowrap text-secondary">
                    {typeof call.duration_ms === "number" ? `${call.duration_ms} мс` : "—"}
                  </td>
                  <td
                    className={cn(
                      "px-4 py-2 font-medium whitespace-nowrap",
                      call.status >= 400 ? "text-danger-primary" : "text-success-primary"
                    )}
                  >
                    {call.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-md border border-subtle px-4 py-10 text-center text-13 text-tertiary">
          За выбранный период вызовов MCP не найдено.
        </div>
      )}
    </div>
  );
}
