/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState, type ChangeEvent } from "react";
import { Link } from "react-router";
import useSWR from "swr";
import { ImagePlus, Play, Trash2 } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { PlaygroundService } from "@plane/services";
import type { TAIRequestLogDetail } from "@plane/types";
import { AIRequestLogInspector } from "../ai/log-inspector";

const playgroundService = new PlaygroundService();

const SAMPLE_TOOLS_JSON = JSON.stringify(
  [
    {
      type: "function",
      function: {
        name: "get_workspace_summary",
        description: "Возвращает краткую сводку по рабочему пространству Gizmo.",
        parameters: {
          type: "object",
          properties: {
            workspace_slug: { type: "string", description: "Slug пространства" },
          },
          required: ["workspace_slug"],
        },
      },
    },
  ],
  null,
  2
);

const errorMessage = (err: unknown): string => {
  if (err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string") {
    return String((err as Record<string, unknown>).error);
  }
  return "Не удалось выполнить AI-запрос.";
};

export function AiPlaygroundTab() {
  const { data: targets } = useSWR("PLAYGROUND_TARGETS", () => playgroundService.getTargets());

  const [modelId, setModelId] = useState("");
  const [systemPrompt, setSystemPrompt] = useState("");
  const [prompt, setPrompt] = useState(
    "Привет! Коротко расскажи, какие задачи ты можешь решать в системе управления проектами."
  );
  const [temperature, setTemperature] = useState("0.2");
  const [maxTokens, setMaxTokens] = useState("512");
  const [imageSize, setImageSize] = useState("1024x1024");
  const [toolsJson, setToolsJson] = useState("");
  const [simulateTools, setSimulateTools] = useState(true);
  const [inputImages, setInputImages] = useState<Array<{ id: string; data_url: string; label: string }>>([]);
  const [resultLog, setResultLog] = useState<TAIRequestLogDetail | null>(null);
  const [isBusy, setIsBusy] = useState(false);

  const selectedModel = (targets?.ai_models || []).find((m) => m.id === modelId);
  const isImageOutput =
    selectedModel &&
    selectedModel.output_modalities.includes("Image") &&
    !selectedModel.output_modalities.includes("Text");

  const handleImageUpload = (event: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.target.files || []).slice(0, 4 - inputImages.length);
    for (const file of files) {
      if (file.size > 10 * 1024 * 1024) {
        setToast({ type: TOAST_TYPE.ERROR, title: "Файл слишком большой", message: "Максимум 10 МБ на изображение." });
        continue;
      }
      const reader = new FileReader();
      reader.addEventListener("load", () => {
        if (typeof reader.result === "string") {
          const imgId = `${file.name}-${file.lastModified}-${Math.random().toString(36).slice(2, 8)}`;
          setInputImages((prev) => [
            ...prev.slice(0, 3),
            { id: imgId, data_url: reader.result as string, label: file.name },
          ]);
        }
      });
      reader.readAsDataURL(file);
    }
    event.target.value = "";
  };

  const handleRun = async () => {
    let parsedTools: unknown[] | undefined;
    if (toolsJson.trim()) {
      try {
        const parsed = JSON.parse(toolsJson);
        if (!Array.isArray(parsed)) throw new Error("array required");
        parsedTools = parsed;
      } catch {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Некорректный JSON инструментов",
          message: "Поле tools должно содержать JSON-массив определений инструментов.",
        });
        return;
      }
    }

    setIsBusy(true);
    setResultLog(null);
    try {
      const params: Record<string, unknown> = {};
      if (isImageOutput) {
        params.size = imageSize;
        params.n = 1;
      } else {
        if (temperature.trim()) params.temperature = Number(temperature);
        if (maxTokens.trim()) params.max_tokens = Number(maxTokens);
      }

      const res = await playgroundService.testAi({
        model_id: modelId,
        prompt: prompt.trim(),
        system_prompt: systemPrompt.trim() || undefined,
        input_images:
          inputImages.length > 0 ? inputImages.map(({ data_url, label }) => ({ data_url, label })) : undefined,
        tools: parsedTools,
        simulate_tool_execution: simulateTools,
        params,
      });
      setResultLog(res.log);
      setToast({
        type: res.log.status === "success" ? TOAST_TYPE.SUCCESS : TOAST_TYPE.ERROR,
        title: res.log.status === "success" ? "Запрос выполнен и записан в журнал" : `Статус: ${res.log.status}`,
      });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="space-y-6 text-13">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-secondary">
          Тестируйте любые настроенные AI-модели (текст, vision с входными изображениями, вызов инструментов, генерацию
          изображений, эмбеддинги). Каждый запуск полностью логируется в журнале ИИ.
        </p>
        <Link to="/ai/" className="font-medium text-accent-primary hover:underline">
          Управление провайдерами, ключами и моделями →
        </Link>
      </div>

      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div className="grid gap-4 md:grid-cols-2">
          <label className="space-y-1 md:col-span-2">
            <span className="block font-medium text-primary">AI-модель *</span>
            <select
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            >
              <option value="">Выберите активную модель...</option>
              {(targets?.ai_models || []).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.model_id}) — {m.provider_name} [{m.input_modalities.join(",")} →{" "}
                  {m.output_modalities.join(",")}]
                </option>
              ))}
            </select>
          </label>

          {!isImageOutput && (
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">System prompt (опционально)</span>
              <textarea
                rows={2}
                value={systemPrompt}
                onChange={(e) => setSystemPrompt(e.target.value)}
                placeholder="Системная инструкция..."
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
          )}

          <label className="space-y-1 md:col-span-2">
            <span className="block font-medium text-primary">Промпт *</span>
            <textarea
              rows={4}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Введите промпт..."
              className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
            />
          </label>

          {/* Input images upload */}
          <div className="space-y-2 md:col-span-2">
            <div className="flex items-center justify-between">
              <span className="font-medium text-primary">Входные изображения (до 4 шт., PNG/JPEG/WEBP/GIF)</span>
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-subtle bg-layer-1 px-2.5 py-1 text-12 text-primary hover:bg-layer-2">
                <ImagePlus className="h-3.5 w-3.5" />
                Прикрепить изображение
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  multiple
                  className="hidden"
                  onChange={handleImageUpload}
                />
              </label>
            </div>
            {inputImages.length > 0 && (
              <div className="flex flex-wrap gap-3">
                {inputImages.map((img) => (
                  <div key={img.id} className="relative rounded border border-subtle bg-layer-1 p-1.5">
                    <img src={img.data_url} alt={img.label} className="h-20 w-20 rounded object-cover" />
                    <button
                      type="button"
                      className="absolute -top-1.5 -right-1.5 rounded-full bg-danger-primary p-0.5 text-white"
                      onClick={() => setInputImages((prev) => prev.filter((item) => item.id !== img.id))}
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Tools JSON */}
          {!isImageOutput && (
            <div className="space-y-2 md:col-span-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium text-primary">Инструменты (tools JSON, опционально)</span>
                <button
                  type="button"
                  className="text-12 text-accent-primary hover:underline"
                  onClick={() => setToolsJson(SAMPLE_TOOLS_JSON)}
                >
                  Вставить пример инструмента
                </button>
              </div>
              <textarea
                rows={4}
                value={toolsJson}
                onChange={(e) => setToolsJson(e.target.value)}
                placeholder='[{"type": "function", "function": {"name": "...", "parameters": {...}}}]'
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
              <label className="flex items-center gap-2 text-12 text-secondary">
                <input type="checkbox" checked={simulateTools} onChange={(e) => setSimulateTools(e.target.checked)} />
                <span>Симулировать выполнение вызванных моделью инструментов и замерить tool_execution_ms</span>
              </label>
            </div>
          )}

          {isImageOutput ? (
            <label className="space-y-1">
              <span className="block font-medium text-primary">Размер изображения</span>
              <select
                value={imageSize}
                onChange={(e) => setImageSize(e.target.value)}
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              >
                <option value="1024x1024">1024x1024</option>
                <option value="1024x1792">1024x1792</option>
                <option value="1792x1024">1792x1024</option>
                <option value="512x512">512x512</option>
              </select>
            </label>
          ) : (
            <>
              <label className="space-y-1">
                <span className="block font-medium text-primary">Temperature</span>
                <input
                  type="number"
                  step="0.1"
                  min="0"
                  max="2"
                  value={temperature}
                  onChange={(e) => setTemperature(e.target.value)}
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="block font-medium text-primary">Max tokens</span>
                <input
                  type="number"
                  min="1"
                  max="32768"
                  value={maxTokens}
                  onChange={(e) => setMaxTokens(e.target.value)}
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
                />
              </label>
            </>
          )}
        </div>

        <Button
          variant="primary"
          size="sm"
          loading={isBusy}
          disabled={!modelId || !prompt.trim()}
          onClick={() => void handleRun()}
        >
          <Play className="mr-1.5 h-3.5 w-3.5" />
          Выполнить AI-запрос
        </Button>
      </section>

      {resultLog && (
        <section className="rounded-md border border-subtle p-4">
          <div className="mb-3 text-14 font-semibold text-primary">Полный лог выполнения запроса</div>
          <AIRequestLogInspector log={resultLog} />
        </section>
      )}
    </div>
  );
}
