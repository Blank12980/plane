/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { AiManagementService } from "@plane/services";
import type { TAIRequestLogDetail } from "@plane/types";
import { cn } from "@plane/utils";

const aiService = new AiManagementService();

const STATUS_STYLE: Record<string, string> = {
  success: "bg-success-subtle text-success-primary",
  error: "bg-danger-subtle text-danger-primary",
  timeout: "bg-warning-subtle text-warning-primary",
  rate_limited: "bg-warning-subtle text-warning-primary",
  budget_exceeded: "bg-danger-subtle text-danger-primary",
  key_expired: "bg-danger-subtle text-danger-primary",
};

const formatUsd = (raw: string | undefined): string => {
  if (!raw) return "$0.000000";
  const num = Number(raw);
  if (!Number.isFinite(num)) return `$${raw}`;
  return `$${num.toFixed(6)}`;
};

const isSafeMediaPath = (url: string | undefined): boolean =>
  typeof url === "string" && url.startsWith("/api/instances/ai/logs/");

const formatBytes = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

type Props = {
  log: TAIRequestLogDetail;
};

export function AIRequestLogInspector({ log }: Props) {
  const latencyStages = [
    { label: "Подготовка (prepare)", value: log.latencies.prepare_ms },
    { label: "TTFB (первый байт)", value: log.latencies.ttfb_ms },
    { label: "Провайдер (upstream HTTP)", value: log.latencies.provider_ms },
    { label: "Инструменты (tool_execution)", value: log.latencies.tool_execution_ms },
    { label: "Постобработка (postprocess)", value: log.latencies.postprocess_ms },
    { label: "Итого (total)", value: log.latencies.total_ms },
  ];

  const totalMs = Math.max(log.latencies.total_ms ?? 1, 1);

  return (
    <div className="space-y-5 text-13">
      {/* Header summary */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-subtle bg-layer-1 p-3">
        <div className="space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold text-primary">
              {log.model_info.name || log.model_info.model_id || "Неизвестная модель"}
            </span>
            <code className="rounded bg-surface-1 px-1.5 py-0.5 text-11 text-secondary">{log.model_info.model_id}</code>
            <span
              className={cn(
                "rounded-full px-2 py-0.5 text-11 font-medium",
                STATUS_STYLE[log.status] ?? "bg-layer-2 text-secondary"
              )}
            >
              {log.status}
              {log.http_status ? ` · HTTP ${log.http_status}` : ""}
            </span>
            <span className="rounded bg-surface-1 px-1.5 py-0.5 text-11 text-tertiary">
              {log.operation} · {log.caller}
            </span>
          </div>
          <div className="text-12 text-tertiary">
            ID: <code>{log.id}</code> · {new Date(log.created_at).toLocaleString("ru-RU")}
            {log.user ? ` · ${log.user.display_name || log.user.email}` : ""}
          </div>
        </div>
      </div>

      {log.error_message && (
        <div className="rounded-md border border-danger-subtle bg-danger-subtle/30 p-3 text-danger-primary">
          <div className="font-medium">Ошибка выполнения</div>
          <pre className="font-mono mt-1 text-12 break-words whitespace-pre-wrap">{log.error_message}</pre>
        </div>
      )}

      {/* Tokens & Cost */}
      <div className="grid gap-3 md:grid-cols-2">
        <section className="rounded-md border border-subtle p-3">
          <div className="mb-2 font-medium text-primary">Токены</div>
          <div className="grid grid-cols-2 gap-2 text-12">
            <div className="rounded bg-layer-1 p-2">
              <div className="text-tertiary">Входные</div>
              <div className="text-14 font-semibold text-primary">{log.tokens.input.toLocaleString("ru-RU")}</div>
            </div>
            <div className="rounded bg-layer-1 p-2">
              <div className="text-tertiary">Кэшированные</div>
              <div className="text-14 font-semibold text-accent-primary">
                {log.tokens.cached.toLocaleString("ru-RU")}
              </div>
            </div>
            <div className="rounded bg-layer-1 p-2">
              <div className="text-tertiary">Выходные</div>
              <div className="text-14 font-semibold text-primary">{log.tokens.output.toLocaleString("ru-RU")}</div>
            </div>
            <div className="rounded bg-layer-1 p-2">
              <div className="text-tertiary">Всего</div>
              <div className="text-14 font-semibold text-primary">{log.tokens.total.toLocaleString("ru-RU")}</div>
            </div>
          </div>
        </section>

        <section className="rounded-md border border-subtle p-3">
          <div className="mb-2 font-medium text-primary">Стоимость (USD)</div>
          <div className="space-y-1 text-12">
            <div className="flex justify-between">
              <span className="text-tertiary">Входные токены</span>
              <span className="font-mono text-primary">{formatUsd(log.cost.input_usd)}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-tertiary">Кэшированные токены</span>
              <span className="font-mono text-primary">{formatUsd(log.cost.cached_usd)}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-tertiary">Выходные токены</span>
              <span className="font-mono text-primary">{formatUsd(log.cost.output_usd)}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-tertiary">Генерация изображений</span>
              <span className="font-mono text-primary">{formatUsd(log.cost.image_usd)}</span>
            </div>
            <div className="mt-1 flex justify-between border-t border-subtle pt-1 font-semibold">
              <span className="text-primary">Итого</span>
              <span className="font-mono text-primary">{formatUsd(log.cost.total_usd)}</span>
            </div>
          </div>
        </section>
      </div>

      {/* Multi-level latencies */}
      <section className="rounded-md border border-subtle p-3">
        <div className="mb-2 font-medium text-primary">Задержки по уровням (мс)</div>
        <div className="space-y-2">
          {latencyStages.map((stage) => {
            const val = stage.value ?? 0;
            const pct = Math.min(100, Math.round((val / totalMs) * 100));
            return (
              <div key={stage.label} className="grid grid-cols-12 items-center gap-2 text-12">
                <span className="col-span-4 text-secondary">{stage.label}</span>
                <div className="col-span-6 h-2 overflow-hidden rounded bg-layer-2">
                  <div className="h-full bg-accent-primary" style={{ width: `${stage.value === null ? 0 : pct}%` }} />
                </div>
                <span className="font-mono col-span-2 text-right text-primary">
                  {stage.value !== null && stage.value !== undefined ? `${stage.value} мс` : "—"}
                </span>
              </div>
            );
          })}
        </div>
        {Object.keys(log.latencies.breakdown || {}).length > 0 && (
          <details className="mt-3">
            <summary className="cursor-pointer text-12 text-tertiary hover:text-primary">
              Детализация таймингов (JSON)
            </summary>
            <pre className="font-mono mt-1 max-h-48 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
              {JSON.stringify(log.latencies.breakdown, null, 2)}
            </pre>
          </details>
        )}
      </section>

      {/* Provider & Request Info */}
      <div className="grid gap-3 md:grid-cols-2">
        <section className="space-y-1 rounded-md border border-subtle p-3 text-12">
          <div className="mb-1 text-13 font-medium text-primary">Информация о провайдере</div>
          <div>
            <span className="text-tertiary">Провайдер:</span> {log.provider_info.name} (
            {log.provider_info.provider_type})
          </div>
          <div className="break-all">
            <span className="text-tertiary">Base URL:</span> <code>{log.provider_info.base_url}</code>
          </div>
          <div>
            <span className="text-tertiary">Прокси:</span>{" "}
            {log.provider_info.proxy_url_masked ? (
              <>
                <code>{log.provider_info.proxy_url_masked}</code>{" "}
                <span className="text-tertiary">
                  ({log.provider_info.proxy_source === "model" ? "модель" : "провайдер"})
                </span>
              </>
            ) : (
              <span>Напрямую (без прокси)</span>
            )}
          </div>
          <div>
            <span className="text-tertiary">API-ключ:</span> {log.provider_info.api_key_name}{" "}
            {log.provider_info.api_key_hint && (
              <code className="text-tertiary">({log.provider_info.api_key_hint})</code>
            )}
          </div>
          <div>
            <span className="text-tertiary">Входные модали:</span> {log.model_info.input_modalities.join(", ") || "—"}
          </div>
          <div>
            <span className="text-tertiary">Выходные модали:</span> {log.model_info.output_modalities.join(", ") || "—"}
          </div>
        </section>

        <section className="space-y-1 rounded-md border border-subtle p-3 text-12">
          <div className="mb-1 text-13 font-medium text-primary">Информация о запросе</div>
          <div className="break-all">
            <span className="text-tertiary">Endpoint:</span>{" "}
            <code>
              {log.request_info.method} {log.request_info.endpoint}
            </code>
          </div>
          <details className="mt-1">
            <summary className="cursor-pointer text-tertiary hover:text-primary">
              Параметры и заголовки (без секретов)
            </summary>
            <pre className="font-mono mt-1 max-h-44 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
              {JSON.stringify({ params: log.request_info.params, headers: log.request_info.headers }, null, 2)}
            </pre>
          </details>
        </section>
      </div>

      {/* Prompt & Input images */}
      <section className="space-y-3 rounded-md border border-subtle p-3">
        <div className="font-medium text-primary">Промпт и входные изображения</div>
        {log.prompt_messages.length > 0 ? (
          <div className="space-y-2">
            {log.prompt_messages.map((msg) => {
              const serializedContent =
                typeof msg.content === "string" ? msg.content : JSON.stringify(msg.content, null, 2);
              return (
                <div
                  key={`${msg.role}-${serializedContent.slice(0, 64)}-${serializedContent.length}`}
                  className="rounded bg-layer-1 p-2.5"
                >
                  <div className="mb-1 text-11 font-semibold text-tertiary uppercase">{msg.role}</div>
                  <pre className="font-sans text-13 break-words whitespace-pre-wrap text-primary">
                    {serializedContent}
                  </pre>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="text-12 text-tertiary">Сообщения промпта отсутствуют.</div>
        )}

        {log.input_images.length > 0 && (
          <div className="space-y-2">
            <div className="text-12 font-medium text-secondary">Входные изображения ({log.input_images.length})</div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {log.input_images
                .filter((img) => isSafeMediaPath(img.url))
                .map((img) => {
                  const src = aiService.mediaUrl(img.url);
                  return (
                    <div key={img.media_id} className="overflow-hidden rounded border border-subtle bg-layer-1">
                      <a href={src} target="_blank" rel="noreferrer">
                        <img
                          src={src}
                          alt={String(img.metadata?.label || "Входное изображение")}
                          className="max-h-64 w-full bg-surface-1 object-contain"
                        />
                      </a>
                      <div className="flex items-center justify-between px-2.5 py-1.5 text-11 text-tertiary">
                        <span>{img.mime_type}</span>
                        <span>{formatBytes(img.size_bytes)}</span>
                      </div>
                    </div>
                  );
                })}
            </div>
          </div>
        )}
      </section>

      {/* Output & Output images */}
      <section className="space-y-3 rounded-md border border-subtle p-3">
        <div className="font-medium text-primary">Ответ модели и выходные изображения</div>
        {log.output_text ? (
          <pre className="font-sans max-h-96 overflow-auto rounded bg-layer-1 p-3 text-13 break-words whitespace-pre-wrap text-primary">
            {log.output_text}
          </pre>
        ) : (
          <div className="text-12 text-tertiary">Текстовый ответ отсутствует.</div>
        )}

        {log.output_images.length > 0 && (
          <div className="space-y-2">
            <div className="text-12 font-medium text-secondary">
              Сгенерированные изображения ({log.output_images.length})
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {log.output_images
                .filter((img) => isSafeMediaPath(img.url))
                .map((img) => {
                  const src = aiService.mediaUrl(img.url);
                  const revised = img.metadata?.revised_prompt ? String(img.metadata.revised_prompt) : "";
                  return (
                    <div key={img.media_id} className="overflow-hidden rounded border border-subtle bg-layer-1">
                      <a href={src} target="_blank" rel="noreferrer">
                        <img
                          src={src}
                          alt={revised || "Выходное изображение"}
                          className="max-h-80 w-full bg-surface-1 object-contain"
                        />
                      </a>
                      <div className="space-y-1 px-2.5 py-2 text-11 text-tertiary">
                        <div className="flex items-center justify-between">
                          <span>{img.mime_type}</span>
                          <span>{formatBytes(img.size_bytes)}</span>
                        </div>
                        {revised && <div className="text-secondary">Revised prompt: {revised}</div>}
                      </div>
                    </div>
                  );
                })}
            </div>
          </div>
        )}

        {Object.keys(log.output_payload || {}).length > 0 && (
          <details>
            <summary className="cursor-pointer text-12 text-tertiary hover:text-primary">
              Сырой структурированный ответ (JSON)
            </summary>
            <pre className="font-mono mt-1 max-h-64 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
              {JSON.stringify(log.output_payload, null, 2)}
            </pre>
          </details>
        )}
      </section>

      {/* Tools provided & called */}
      <div className="grid gap-3 md:grid-cols-2">
        <section className="rounded-md border border-subtle p-3">
          <div className="mb-2 font-medium text-primary">Переданные инструменты ({log.tools_provided.length})</div>
          {log.tools_provided.length > 0 ? (
            <pre className="font-mono max-h-64 overflow-auto rounded bg-layer-1 p-2 text-11 text-secondary">
              {JSON.stringify(log.tools_provided, null, 2)}
            </pre>
          ) : (
            <div className="text-12 text-tertiary">Инструменты в запрос не передавались.</div>
          )}
        </section>

        <section className="rounded-md border border-subtle p-3">
          <div className="mb-2 font-medium text-primary">Вызванные инструменты ({log.tool_calls.length})</div>
          {log.tool_calls.length > 0 ? (
            <div className="space-y-2">
              {log.tool_calls.map((tc) => (
                <div
                  key={tc.id || `${tc.name}-${JSON.stringify(tc.arguments).slice(0, 64)}`}
                  className="rounded border border-subtle bg-layer-1 p-2 text-12"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-primary">{tc.name}</span>
                    <span className="text-11 text-tertiary">
                      {tc.status || "requested"}
                      {typeof tc.duration_ms === "number" ? ` · ${tc.duration_ms} мс` : ""}
                    </span>
                  </div>
                  <pre className="font-mono mt-1 max-h-36 overflow-auto rounded bg-surface-1 p-1.5 text-11 text-secondary">
                    {JSON.stringify(
                      { arguments: tc.arguments, ...(tc.result !== undefined ? { result: tc.result } : {}) },
                      null,
                      2
                    )}
                  </pre>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-12 text-tertiary">Модель не вызывала инструменты.</div>
          )}
        </section>
      </div>
    </div>
  );
}
