/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR from "swr";
import { CheckCircle2, AlertTriangle, XCircle, MinusCircle, Play, RefreshCw } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { PlaygroundService } from "@plane/services";
import type { TDiagnosticCheckStatus } from "@plane/types";
import { Loader } from "@plane/ui";
import { cn } from "@plane/utils";

const playgroundService = new PlaygroundService();

const STATUS_META: Record<TDiagnosticCheckStatus, { label: string; badgeClass: string; Icon: typeof CheckCircle2 }> = {
  ok: { label: "OK", badgeClass: "bg-success-subtle text-success-primary", Icon: CheckCircle2 },
  warn: { label: "Внимание", badgeClass: "bg-warning-subtle text-warning-primary", Icon: AlertTriangle },
  error: { label: "Ошибка", badgeClass: "bg-danger-subtle text-danger-primary", Icon: XCircle },
  skipped: { label: "Отключено", badgeClass: "bg-layer-2 text-tertiary", Icon: MinusCircle },
};

export function DiagnosticsTab() {
  const { data, error, isLoading, mutate } = useSWR("PLAYGROUND_DIAGNOSTICS", () => playgroundService.getDiagnostics());
  const [runningId, setRunningId] = useState<string | null>(null);
  const [isRunningAll, setIsRunningAll] = useState(false);

  const runAll = async () => {
    setIsRunningAll(true);
    try {
      const updated = await playgroundService.runDiagnostics();
      await mutate(updated, false);
      setToast({
        type: updated.summary.error > 0 ? TOAST_TYPE.ERROR : TOAST_TYPE.SUCCESS,
        title: "Диагностика завершена",
        message: `OK: ${updated.summary.ok}, Внимание: ${updated.summary.warn}, Ошибки: ${updated.summary.error} (${updated.total_ms} мс)`,
      });
    } catch {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось выполнить диагностику" });
    } finally {
      setIsRunningAll(false);
    }
  };

  const runSingle = async (checkId: string) => {
    setRunningId(checkId);
    try {
      const single = await playgroundService.runDiagnostics([checkId]);
      const freshCheck = single.checks[0];
      if (freshCheck && data) {
        const nextChecks = data.checks.map((c) => (c.id === checkId ? freshCheck : c));
        const summary = { ok: 0, warn: 0, error: 0, skipped: 0 };
        for (const item of nextChecks) summary[item.status] += 1;
        await mutate({ ...data, checked_at: single.checked_at, checks: nextChecks, summary }, false);
      }
    } catch {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка проверки подсистемы" });
    } finally {
      setRunningId(null);
    }
  };

  if (isLoading) {
    return (
      <Loader className="space-y-3">
        <Loader.Item height="70px" />
        <Loader.Item height="70px" />
        <Loader.Item height="70px" />
      </Loader>
    );
  }
  if (error || !data) {
    return <p className="text-13 text-danger-primary">Не удалось загрузить диагностику экземпляра.</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-13 text-secondary">
          Безопасная неразрушающая проверка ключевых подсистем экземпляра Gizmo (PostgreSQL, Redis, Celery, S3/MinIO,
          SMTP, Telegram, MCP и журнал вызовов, Уведомления, Аутентификация, ИИ, Почтовый стек).
          <div className="text-11 text-tertiary">
            Последняя проверка: {new Date(data.checked_at).toLocaleString("ru-RU")} · Общее время: {data.total_ms} мс
          </div>
        </div>
        <Button variant="primary" size="sm" loading={isRunningAll} onClick={() => void runAll()}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" />
          Проверить все службы
        </Button>
      </div>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="rounded-md border border-subtle p-3">
          <div className="text-20 font-semibold text-success-primary">{data.summary.ok}</div>
          <div className="text-12 text-tertiary">Работают штатно</div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-20 font-semibold text-warning-primary">{data.summary.warn}</div>
          <div className="text-12 text-tertiary">Требуют внимания</div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-20 font-semibold text-danger-primary">{data.summary.error}</div>
          <div className="text-12 text-tertiary">С ошибками</div>
        </div>
        <div className="rounded-md border border-subtle p-3">
          <div className="text-20 font-semibold text-tertiary">{data.summary.skipped}</div>
          <div className="text-12 text-tertiary">Отключены / пропущены</div>
        </div>
      </section>

      <div className="space-y-3">
        {data.checks.map((check) => {
          const meta = STATUS_META[check.status] ?? STATUS_META.skipped;
          const Icon = meta.Icon;
          return (
            <div key={check.id} className="rounded-md border border-subtle p-4 text-13">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <Icon className="h-4 w-4 text-secondary" />
                    <span className="font-medium text-primary">{check.name}</span>
                    <span className={cn("rounded-full px-2 py-0.5 text-11 font-medium", meta.badgeClass)}>
                      {meta.label}
                    </span>
                    <span className="font-mono text-11 text-tertiary">{check.latency_ms} мс</span>
                  </div>
                  <p className="text-13 text-secondary">{check.summary}</p>
                </div>
                <Button
                  variant="secondary"
                  size="sm"
                  loading={runningId === check.id}
                  onClick={() => void runSingle(check.id)}
                >
                  <Play className="mr-1 h-3 w-3" />
                  Повторить
                </Button>
              </div>
              {Object.keys(check.details || {}).length > 0 && (
                <details className="mt-2">
                  <summary className="cursor-pointer text-12 text-tertiary hover:text-primary">Подробности</summary>
                  <pre className="font-mono mt-1 max-h-48 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
                    {JSON.stringify(check.details, null, 2)}
                  </pre>
                </details>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
