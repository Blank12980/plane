/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { Gauge, Pencil, Plus, Star, Trash2 } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { AiManagementService } from "@plane/services";
import type {
  TAIBenchmarkMode,
  TAIEndpointMode,
  TAIInputModality,
  TAIModel,
  TAIOutputModality,
  TAIProxyMode,
} from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const aiService = new AiManagementService();

const INPUT_MODALITIES: TAIInputModality[] = ["Text", "Image", "Audio", "Video"];
const OUTPUT_MODALITIES: TAIOutputModality[] = [
  "Text",
  "Image",
  "Video",
  "Speech",
  "Decisions",
  "Embeddings",
  "Rerank",
  "Transcription",
  "Audio",
];

const parseTags = (raw: string): string[] =>
  raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

const errorMessage = (err: unknown): string => {
  if (err && typeof err === "object" && "error" in err && typeof (err as Record<string, unknown>).error === "string") {
    return String((err as Record<string, unknown>).error);
  }
  return "Не удалось выполнить операцию.";
};

export function AIModelsTab() {
  const { data: models, error, isLoading, mutate } = useSWR("AI_MODELS", () => aiService.listModels());
  const { data: keys } = useSWR("AI_KEYS", () => aiService.listKeys());

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [apiKeyId, setApiKeyId] = useState("");
  const [name, setName] = useState("");
  const [modelId, setModelId] = useState("");
  const [inputModalities, setInputModalities] = useState<TAIInputModality[]>(["Text"]);
  const [outputModalities, setOutputModalities] = useState<TAIOutputModality[]>(["Text"]);
  const [endpointMode, setEndpointMode] = useState<TAIEndpointMode>("auto");
  const [endpointPath, setEndpointPath] = useState("");
  const [proxyMode, setProxyMode] = useState<TAIProxyMode>("inherit");
  const [proxyUrlInput, setProxyUrlInput] = useState("");
  const [showProxyInput, setShowProxyInput] = useState(false);
  const [editingHasProxy, setEditingHasProxy] = useState(false);
  const [editingProxyMasked, setEditingProxyMasked] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [inputPrice, setInputPrice] = useState("");
  const [cachedInputPrice, setCachedInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [imagePrice, setImagePrice] = useState("");
  const [benchmarkMode, setBenchmarkMode] = useState<TAIBenchmarkMode>("manual");
  const [benchmarksJson, setBenchmarksJson] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [isDefault, setIsDefault] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [benchmarkingId, setBenchmarkingId] = useState<string | null>(null);

  const resetForm = () => {
    setEditingId(null);
    setShowForm(false);
    setApiKeyId(keys?.[0]?.id ?? "");
    setName("");
    setModelId("");
    setInputModalities(["Text"]);
    setOutputModalities(["Text"]);
    setEndpointMode("auto");
    setEndpointPath("");
    setProxyMode("inherit");
    setProxyUrlInput("");
    setShowProxyInput(false);
    setEditingHasProxy(false);
    setEditingProxyMasked("");
    setDescription("");
    setTagsInput("");
    setInputPrice("");
    setCachedInputPrice("");
    setOutputPrice("");
    setImagePrice("");
    setBenchmarkMode("manual");
    setBenchmarksJson("");
    setIsActive(true);
    setIsDefault(false);
  };

  const openEdit = (model: TAIModel) => {
    setEditingId(model.id);
    setApiKeyId(model.api_key_id);
    setName(model.name);
    setModelId(model.model_id);
    setInputModalities(model.input_modalities.length ? model.input_modalities : ["Text"]);
    setOutputModalities(model.output_modalities.length ? model.output_modalities : ["Text"]);
    setEndpointMode(model.endpoint_mode);
    setEndpointPath(model.endpoint_path);
    setProxyMode(model.proxy_mode || "inherit");
    setProxyUrlInput("");
    setShowProxyInput(false);
    setEditingHasProxy(model.has_proxy);
    setEditingProxyMasked(model.proxy_url_masked);
    setDescription(model.description);
    setTagsInput(model.tags.join(", "));
    setInputPrice(model.input_price_per_1m ?? "");
    setCachedInputPrice(model.cached_input_price_per_1m ?? "");
    setOutputPrice(model.output_price_per_1m ?? "");
    setImagePrice(model.image_price_usd ?? "");
    setBenchmarkMode(model.benchmark_mode);
    setBenchmarksJson(Object.keys(model.benchmarks || {}).length > 0 ? JSON.stringify(model.benchmarks, null, 2) : "");
    setIsActive(model.is_active);
    setIsDefault(model.is_default);
    setShowForm(true);
  };

  const toggleInputModality = (mod: TAIInputModality) => {
    setInputModalities((prev) =>
      prev.includes(mod) ? (prev.length > 1 ? prev.filter((x) => x !== mod) : prev) : [...prev, mod]
    );
  };

  const toggleOutputModality = (mod: TAIOutputModality) => {
    setOutputModalities((prev) =>
      prev.includes(mod) ? (prev.length > 1 ? prev.filter((x) => x !== mod) : prev) : [...prev, mod]
    );
  };

  const handleSave = async () => {
    let parsedBenchmarks: Record<string, unknown> = {};
    if (benchmarksJson.trim()) {
      try {
        const parsed = JSON.parse(benchmarksJson);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("invalid");
        }
        parsedBenchmarks = parsed as Record<string, unknown>;
      } catch {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Некорректный JSON бенчмарков",
          message: 'Укажите валидный JSON-объект (например {"mmlu": 88.5}) или оставьте поле пустым.',
        });
        return;
      }
    }

    setIsSaving(true);
    try {
      const payload = {
        api_key_id: apiKeyId,
        name: name.trim(),
        model_id: modelId.trim(),
        input_modalities: inputModalities,
        output_modalities: outputModalities,
        endpoint_mode: endpointMode,
        endpoint_path: endpointMode === "manual" ? endpointPath.trim() : "",
        proxy_mode: proxyMode,
        ...(proxyMode === "custom" && proxyUrlInput.trim() ? { proxy_url: proxyUrlInput.trim() } : {}),
        description: description.trim(),
        tags: parseTags(tagsInput),
        input_price_per_1m: inputPrice.trim() ? inputPrice.trim() : null,
        cached_input_price_per_1m: cachedInputPrice.trim() ? cachedInputPrice.trim() : null,
        output_price_per_1m: outputPrice.trim() ? outputPrice.trim() : null,
        image_price_usd: imagePrice.trim() ? imagePrice.trim() : null,
        benchmark_mode: benchmarkMode,
        benchmarks: parsedBenchmarks,
        is_active: isActive,
        is_default: isDefault,
      };
      if (editingId) {
        await aiService.updateModel(editingId, payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "Модель обновлена" });
      } else {
        await aiService.createModel(payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "Модель добавлена" });
      }
      await mutate();
      await globalMutate("AI_OVERVIEW");
      resetForm();
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsSaving(false);
    }
  };

  const handleRunBenchmark = async (model: TAIModel) => {
    setBenchmarkingId(model.id);
    try {
      const res = await aiService.runBenchmark(model.id);
      await mutate();
      await globalMutate("AI_OVERVIEW");
      setToast({
        type: res.benchmark.status === "success" ? TOAST_TYPE.SUCCESS : TOAST_TYPE.ERROR,
        title:
          res.benchmark.status === "success"
            ? `Бенчмарк завершён (${res.benchmark.total_ms ?? 0} мс)`
            : "Бенчмарк завершился ошибкой",
        message:
          res.benchmark.status === "success"
            ? `TTFB: ${res.benchmark.ttfb_ms ?? "—"} мс · Скорость: ${res.benchmark.tokens_per_second ?? "—"} ток/с`
            : res.benchmark.error || "Проверьте журнал AI-запросов.",
      });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка бенчмарка", message: errorMessage(err) });
    } finally {
      setBenchmarkingId(null);
    }
  };

  const handleDelete = async (model: TAIModel) => {
    if (!window.confirm(`Удалить модель «${model.name}» (${model.model_id})? История запросов сохранится.`)) return;
    try {
      await aiService.deleteModel(model.id);
      await mutate();
      await globalMutate("AI_OVERVIEW");
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Модель удалена" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка удаления", message: errorMessage(err) });
    }
  };

  if (isLoading) {
    return (
      <Loader className="space-y-3">
        <Loader.Item height="56px" />
        <Loader.Item height="56px" />
      </Loader>
    );
  }
  if (error) {
    return <p className="text-13 text-danger-primary">Не удалось загрузить модели ИИ.</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-13 text-secondary">
          Модель ссылается на API-ключ, задаёт входные/выходные модальности, эндпоинт (авто или вручную), тарифы и
          бенчмарки (вручную или авто-проба).
        </p>
        <Button
          variant="primary"
          size="sm"
          disabled={!keys || keys.length === 0}
          onClick={() => {
            resetForm();
            setShowForm(true);
          }}
        >
          <Plus className="mr-1.5 h-4 w-4" />
          Добавить модель
        </Button>
      </div>

      {(!keys || keys.length === 0) && (
        <div className="rounded-md border border-subtle bg-layer-1 p-4 text-13 text-secondary">
          Сначала добавьте хотя бы один API-ключ на вкладке «API-ключи».
        </div>
      )}

      {showForm && (
        <section className="space-y-4 rounded-md border border-subtle bg-layer-1 p-4 text-13">
          <div className="text-14 font-medium text-primary">
            {editingId ? "Редактировать модель" : "Новая AI-модель"}
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="space-y-1">
              <span className="block font-medium text-primary">API-ключ *</span>
              <select
                value={apiKeyId}
                onChange={(e) => setApiKeyId(e.target.value)}
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              >
                <option value="">Выберите API-ключ...</option>
                {(keys || []).map((k) => (
                  <option key={k.id} value={k.id}>
                    {k.name} — {k.provider.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Название модели *</span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Например: GPT-4o Vision"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">ID модели у провайдера *</span>
              <input
                type="text"
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
                placeholder="gpt-4o, dall-e-3, text-embedding-3-large..."
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
            </label>
            <div className="space-y-1">
              <span className="block font-medium text-primary">Эндпоинт</span>
              <div className="flex gap-2">
                <select
                  value={endpointMode}
                  onChange={(e) => setEndpointMode(e.target.value as TAIEndpointMode)}
                  className="rounded border border-subtle bg-surface-1 px-2.5 py-2"
                >
                  <option value="auto">Авто (по модальностям)</option>
                  <option value="manual">Вручную</option>
                </select>
                {endpointMode === "manual" && (
                  <input
                    type="text"
                    value={endpointPath}
                    onChange={(e) => setEndpointPath(e.target.value)}
                    placeholder="/chat/completions"
                    className="font-mono flex-1 rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
                  />
                )}
              </div>
            </div>

            <div className="space-y-2 md:col-span-2">
              <label className="block space-y-1">
                <span className="block font-medium text-primary">Проксирование запросов (HTTPS / SOCKS5)</span>
                <select
                  value={proxyMode}
                  onChange={(e) => setProxyMode(e.target.value as TAIProxyMode)}
                  className="w-full max-w-md rounded border border-subtle bg-surface-1 px-2.5 py-2"
                >
                  <option value="inherit">Как у провайдера (по умолчанию)</option>
                  <option value="direct">Напрямую (без прокси)</option>
                  <option value="custom">Свой прокси для этой модели</option>
                </select>
              </label>
              {proxyMode === "inherit" &&
                (() => {
                  const selectedKey = (keys || []).find((k) => k.id === apiKeyId);
                  return (
                    <p className="text-11 text-tertiary">
                      {selectedKey?.provider.has_proxy ? (
                        <>
                          Будет использоваться прокси провайдера: <code>{selectedKey.provider.proxy_url_masked}</code>
                        </>
                      ) : (
                        "У выбранного провайдера прокси не задан — запросы пойдут напрямую."
                      )}
                    </p>
                  );
                })()}
              {proxyMode === "direct" && (
                <p className="text-11 text-tertiary">
                  Запросы этой модели всегда отправляются напрямую, даже если у провайдера указан прокси.
                </p>
              )}
              {proxyMode === "custom" && (
                <div className="space-y-2">
                  {editingId && editingHasProxy && (
                    <div className="rounded border border-subtle bg-surface-1 px-3 py-2 text-12">
                      <span className="text-secondary">Текущий прокси модели: </span>
                      <code className="font-medium text-primary">{editingProxyMasked}</code>
                    </div>
                  )}
                  <div className="flex items-center gap-2">
                    <input
                      type={showProxyInput ? "text" : "password"}
                      value={proxyUrlInput}
                      onChange={(e) => setProxyUrlInput(e.target.value)}
                      placeholder={
                        editingId && editingHasProxy
                          ? "Новый URL прокси (оставьте пустым, чтобы не менять)"
                          : "https://user:pass@proxy.example.com:8443 или socks5h://user:pass@1.2.3.4:1080"
                      }
                      autoComplete="off"
                      className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
                    />
                    <Button
                      variant="secondary"
                      size="sm"
                      type="button"
                      onClick={() => setShowProxyInput((prev) => !prev)}
                    >
                      {showProxyInput ? "Скрыть" : "Показать"}
                    </Button>
                  </div>
                  <p className="text-11 text-tertiary">
                    Поддерживаются <code>https://</code>, <code>http://</code>, <code>socks5://</code> и{" "}
                    <code>socks5h://</code> (удалённый DNS-резолвинг для SOCKS5). Шифруется (Fernet) в БД.
                  </p>
                </div>
              )}
            </div>

            {/* Input Modalities */}
            <fieldset className="space-y-2 md:col-span-2">
              <legend className="font-medium text-primary">Входные модальности (Input modalities) *</legend>
              <div className="flex flex-wrap gap-2">
                {INPUT_MODALITIES.map((mod) => {
                  const active = inputModalities.includes(mod);
                  return (
                    <button
                      key={mod}
                      type="button"
                      onClick={() => toggleInputModality(mod)}
                      className={cn(
                        "rounded-full border px-3 py-1 text-12 transition-colors",
                        active
                          ? "border-accent-primary bg-accent-subtle font-medium text-accent-primary"
                          : "border-subtle bg-surface-1 text-secondary hover:text-primary"
                      )}
                    >
                      {mod}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            {/* Output Modalities */}
            <fieldset className="space-y-2 md:col-span-2">
              <legend className="font-medium text-primary">Выходные модальности (Output modalities) *</legend>
              <div className="flex flex-wrap gap-2">
                {OUTPUT_MODALITIES.map((mod) => {
                  const active = outputModalities.includes(mod);
                  return (
                    <button
                      key={mod}
                      type="button"
                      onClick={() => toggleOutputModality(mod)}
                      className={cn(
                        "rounded-full border px-3 py-1 text-12 transition-colors",
                        active
                          ? "border-accent-primary bg-accent-subtle font-medium text-accent-primary"
                          : "border-subtle bg-surface-1 text-secondary hover:text-primary"
                      )}
                    >
                      {mod}
                    </button>
                  );
                })}
              </div>
            </fieldset>

            {/* Pricing */}
            <div className="grid grid-cols-2 gap-3 md:col-span-2 lg:grid-cols-4">
              <label className="space-y-1">
                <span className="block text-12 text-secondary">Цена входа ($ / 1M ток)</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={inputPrice}
                  onChange={(e) => setInputPrice(e.target.value)}
                  placeholder="2.50"
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
                />
              </label>
              <label className="space-y-1">
                <span className="block text-12 text-secondary">Цена кэша ($ / 1M ток)</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={cachedInputPrice}
                  onChange={(e) => setCachedInputPrice(e.target.value)}
                  placeholder="1.25"
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
                />
              </label>
              <label className="space-y-1">
                <span className="block text-12 text-secondary">Цена выхода ($ / 1M ток)</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={outputPrice}
                  onChange={(e) => setOutputPrice(e.target.value)}
                  placeholder="10.00"
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
                />
              </label>
              <label className="space-y-1">
                <span className="block text-12 text-secondary">Цена изображения ($)</span>
                <input
                  type="number"
                  step="0.0001"
                  min="0"
                  value={imagePrice}
                  onChange={(e) => setImagePrice(e.target.value)}
                  placeholder="0.04"
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-1.5"
                />
              </label>
            </div>

            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Описание</span>
              <textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Назначение модели, размер контекста..."
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Теги (через запятую)</span>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="vision, flagship, fast"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Режим бенчмарков (опционально)</span>
              <select
                value={benchmarkMode}
                onChange={(e) => setBenchmarkMode(e.target.value as TAIBenchmarkMode)}
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              >
                <option value="manual">Вручную (JSON-метрики)</option>
                <option value="auto">Авто (запуск тестового прогона)</option>
              </select>
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Бенчмарки JSON (опционально)</span>
              <textarea
                rows={2}
                value={benchmarksJson}
                onChange={(e) => setBenchmarksJson(e.target.value)}
                placeholder='{"mmlu": 88.7, "humaneval": 90.2, "context_window": 128000}'
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
            </label>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-4 pt-2">
            <div className="flex flex-wrap items-center gap-6">
              <div className="flex items-center gap-2">
                <ToggleSwitch value={isActive} size="sm" onChange={() => setIsActive(!isActive)} />
                <span className="text-primary">Модель активна</span>
              </div>
              <div className="flex items-center gap-2">
                <ToggleSwitch value={isDefault} size="sm" onChange={() => setIsDefault(!isDefault)} />
                <span className="text-primary">Использовать по умолчанию в Gizmo</span>
              </div>
            </div>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" onClick={resetForm}>
                Отмена
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={isSaving}
                disabled={
                  !apiKeyId ||
                  !name.trim() ||
                  !modelId.trim() ||
                  (proxyMode === "custom" && !proxyUrlInput.trim() && !editingHasProxy)
                }
                onClick={() => void handleSave()}
              >
                {editingId ? "Сохранить" : "Создать"}
              </Button>
            </div>
          </div>
        </section>
      )}

      {models && models.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-subtle">
          <table className="w-full text-13">
            <thead className="bg-layer-1 text-tertiary">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Модель / ID</th>
                <th className="px-4 py-2 text-left font-medium">Ключ / Эндпоинт</th>
                <th className="px-4 py-2 text-left font-medium">Модальности</th>
                <th className="px-4 py-2 text-left font-medium">Бенчмарки</th>
                <th className="px-4 py-2 text-right font-medium">Действия</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle">
              {models.map((model) => {
                const autoBm = model.benchmarks?.auto;
                return (
                  <tr key={model.id} className="text-primary">
                    <td className="px-4 py-2.5">
                      <div className="flex items-center gap-1.5 font-medium">
                        {model.is_default && <Star className="h-3.5 w-3.5 text-warning-primary" />}
                        <span>{model.name}</span>
                        {!model.is_active && (
                          <span className="rounded bg-layer-2 px-1.5 py-0.5 text-10 text-tertiary">выкл</span>
                        )}
                      </div>
                      <code className="text-11 text-secondary">{model.model_id}</code>
                      {model.tags.length > 0 && (
                        <div className="mt-1 flex flex-wrap gap-1">
                          {model.tags.map((tag) => (
                            <span key={tag} className="rounded bg-layer-2 px-1.5 py-0.5 text-10 text-secondary">
                              {tag}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2.5 text-12">
                      <div className="text-primary">
                        {model.api_key.provider_name} / {model.api_key.name}
                      </div>
                      <div
                        className="font-mono max-w-xs truncate text-11 text-tertiary"
                        title={model.resolved_endpoint}
                      >
                        [{model.endpoint_mode}] {model.resolved_path}
                      </div>
                      {model.effective_proxy_masked ? (
                        <div className="mt-0.5 text-11 text-accent-primary">
                          Прокси ({model.effective_proxy_source === "model" ? "модель" : "провайдер"}):{" "}
                          <code>{model.effective_proxy_masked}</code>
                        </div>
                      ) : model.proxy_mode === "direct" && model.api_key.provider_has_proxy ? (
                        <div className="mt-0.5 text-11 text-tertiary">Напрямую (без прокси провайдера)</div>
                      ) : null}
                    </td>
                    <td className="space-y-1 px-4 py-2.5 text-11">
                      <div>
                        <span className="text-tertiary">In:</span>{" "}
                        {model.input_modalities.map((m) => (
                          <span key={m} className="mr-1 rounded bg-layer-2 px-1.5 py-0.5 text-primary">
                            {m}
                          </span>
                        ))}
                      </div>
                      <div>
                        <span className="text-tertiary">Out:</span>{" "}
                        {model.output_modalities.map((m) => (
                          <span key={m} className="mr-1 rounded bg-accent-subtle px-1.5 py-0.5 text-accent-primary">
                            {m}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="px-4 py-2.5 text-12 text-secondary">
                      {autoBm ? (
                        <div>
                          <span
                            className={cn(
                              "font-medium",
                              autoBm.status === "success" ? "text-success-primary" : "text-danger-primary"
                            )}
                          >
                            {autoBm.status}
                          </span>{" "}
                          · TTFB {autoBm.ttfb_ms ?? "—"} мс · {autoBm.total_ms ?? "—"} мс
                          {autoBm.tokens_per_second ? ` · ${autoBm.tokens_per_second} tok/s` : ""}
                        </div>
                      ) : Object.keys(model.benchmarks || {}).length > 0 ? (
                        <span className="text-11">Заданы вручную ({Object.keys(model.benchmarks).length} полей)</span>
                      ) : (
                        <span className="text-tertiary">Не запускался</span>
                      )}
                    </td>
                    <td className="px-4 py-2.5 text-right whitespace-nowrap">
                      <button
                        type="button"
                        disabled={benchmarkingId === model.id}
                        className="mr-1.5 rounded p-1 text-tertiary hover:bg-layer-2 hover:text-accent-primary disabled:opacity-50"
                        title="Запустить авто-бенчмарк"
                        onClick={() => void handleRunBenchmark(model)}
                      >
                        <Gauge className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        className="mr-1.5 rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                        title="Редактировать"
                        onClick={() => openEdit(model)}
                      >
                        <Pencil className="h-4 w-4" />
                      </button>
                      <button
                        type="button"
                        className="rounded p-1 text-tertiary hover:bg-danger-subtle hover:text-danger-primary"
                        title="Удалить"
                        onClick={() => void handleDelete(model)}
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-md border border-subtle px-4 py-10 text-center text-13 text-tertiary">
          AI-модели ещё не добавлены.
        </div>
      )}
    </div>
  );
}
