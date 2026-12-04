/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { AiManagementService } from "@plane/services";
import type { TAIProvider, TAIProviderType } from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const aiService = new AiManagementService();

const PROVIDER_TYPE_OPTIONS: { value: TAIProviderType; label: string; defaultUrl: string }[] = [
  { value: "openai", label: "OpenAI", defaultUrl: "https://api.openai.com/v1" },
  {
    value: "openai_compatible",
    label: "OpenAI-совместимый (vLLM, LiteLLM и др.)",
    defaultUrl: "https://api.openai.com/v1",
  },
  { value: "openrouter", label: "OpenRouter", defaultUrl: "https://openrouter.ai/api/v1" },
  { value: "anthropic", label: "Anthropic (Claude)", defaultUrl: "https://api.anthropic.com" },
  { value: "google_gemini", label: "Google Gemini", defaultUrl: "https://generativelanguage.googleapis.com/v1beta" },
  { value: "ollama", label: "Ollama / Локальный", defaultUrl: "http://ollama:11434/v1" },
  { value: "custom", label: "Пользовательский", defaultUrl: "" },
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

export function AIProvidersTab() {
  const { data, error, isLoading, mutate } = useSWR("AI_PROVIDERS", () => aiService.listProviders());

  const [editingId, setEditingId] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [providerType, setProviderType] = useState<TAIProviderType>("openai_compatible");
  const [baseUrl, setBaseUrl] = useState("https://api.openai.com/v1");
  const [proxyUrlInput, setProxyUrlInput] = useState("");
  const [showProxyInput, setShowProxyInput] = useState(false);
  const [editingHasProxy, setEditingHasProxy] = useState(false);
  const [editingProxyMasked, setEditingProxyMasked] = useState("");
  const [clearProxy, setClearProxy] = useState(false);
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [headersJson, setHeadersJson] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [isSaving, setIsSaving] = useState(false);

  const resetForm = () => {
    setEditingId(null);
    setShowForm(false);
    setName("");
    setProviderType("openai_compatible");
    setBaseUrl("https://api.openai.com/v1");
    setProxyUrlInput("");
    setShowProxyInput(false);
    setEditingHasProxy(false);
    setEditingProxyMasked("");
    setClearProxy(false);
    setDescription("");
    setTagsInput("");
    setHeadersJson("");
    setIsActive(true);
  };

  const openEdit = (provider: TAIProvider) => {
    setEditingId(provider.id);
    setName(provider.name);
    setProviderType(provider.provider_type);
    setBaseUrl(provider.base_url);
    setProxyUrlInput("");
    setShowProxyInput(false);
    setEditingHasProxy(provider.has_proxy);
    setEditingProxyMasked(provider.proxy_url_masked);
    setClearProxy(false);
    setDescription(provider.description);
    setTagsInput(provider.tags.join(", "));
    setHeadersJson(
      Object.keys(provider.default_headers || {}).length > 0 ? JSON.stringify(provider.default_headers, null, 2) : ""
    );
    setIsActive(provider.is_active);
    setShowForm(true);
  };

  const handleSave = async () => {
    let parsedHeaders: Record<string, string> = {};
    if (headersJson.trim()) {
      try {
        const parsed = JSON.parse(headersJson);
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          throw new Error("invalid");
        }
        parsedHeaders = parsed as Record<string, string>;
      } catch {
        setToast({
          type: TOAST_TYPE.ERROR,
          title: "Некорректный JSON заголовков",
          message: 'Укажите объект JSON вида {"X-Title": "Gizmo"} или оставьте поле пустым.',
        });
        return;
      }
    }

    setIsSaving(true);
    try {
      const payload = {
        name: name.trim(),
        provider_type: providerType,
        base_url: baseUrl.trim(),
        ...(clearProxy ? { clear_proxy_url: true } : proxyUrlInput.trim() ? { proxy_url: proxyUrlInput.trim() } : {}),
        description: description.trim(),
        tags: parseTags(tagsInput),
        default_headers: parsedHeaders,
        is_active: isActive,
      };
      if (editingId) {
        await aiService.updateProvider(editingId, payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "Провайдер обновлён" });
      } else {
        await aiService.createProvider(payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "Провайдер создан" });
      }
      await mutate();
      await globalMutate("AI_OVERVIEW");
      await globalMutate("AI_KEYS");
      await globalMutate("AI_MODELS");
      resetForm();
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async (provider: TAIProvider) => {
    if (!window.confirm(`Удалить провайдера «${provider.name}» вместе со связанными ключами и моделями?`)) return;
    try {
      await aiService.deleteProvider(provider.id);
      await mutate();
      await globalMutate("AI_OVERVIEW");
      await globalMutate("AI_KEYS");
      await globalMutate("AI_MODELS");
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Провайдер удалён" });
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
    return <p className="text-13 text-danger-primary">Не удалось загрузить список провайдеров ИИ.</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-13 text-secondary">
          Провайдер определяет базовый URL (Base URL), протокол и общие заголовки. На провайдера ссылаются API-ключи.
        </p>
        <Button
          variant="primary"
          size="sm"
          onClick={() => {
            resetForm();
            setShowForm(true);
          }}
        >
          <Plus className="mr-1.5 h-4 w-4" />
          Добавить провайдера
        </Button>
      </div>

      {showForm && (
        <section className="space-y-4 rounded-md border border-subtle bg-layer-1 p-4 text-13">
          <div className="text-14 font-medium text-primary">
            {editingId ? "Редактировать провайдера" : "Новый AI-провайдер"}
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="space-y-1">
              <span className="block font-medium text-primary">Название *</span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Например: OpenAI Production"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Тип протокола</span>
              <select
                value={providerType}
                onChange={(e) => {
                  const next = e.target.value as TAIProviderType;
                  setProviderType(next);
                  const found = PROVIDER_TYPE_OPTIONS.find((o) => o.value === next);
                  if (!editingId && found?.defaultUrl) setBaseUrl(found.defaultUrl);
                }}
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              >
                {PROVIDER_TYPE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Base URL *</span>
              <input
                type="url"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://api.openai.com/v1"
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
              <span className="block text-11 text-tertiary">
                Для приватных/локальных хостов (Ollama, vLLM) задайте <code>AI_ALLOW_PRIVATE_HOSTS=1</code> или{" "}
                <code>AI_ALLOWED_INTERNAL_HOSTS</code> на сервере API.
              </span>
            </label>
            <div className="space-y-2 md:col-span-2">
              {editingHasProxy && !clearProxy && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-subtle bg-surface-1 px-3 py-2 text-12">
                  <div>
                    <span className="text-secondary">Текущий прокси провайдера: </span>
                    <code className="font-medium text-primary">{editingProxyMasked}</code>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    type="button"
                    onClick={() => {
                      setClearProxy(true);
                      setProxyUrlInput("");
                    }}
                  >
                    Удалить прокси
                  </Button>
                </div>
              )}
              {clearProxy && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-warning-subtle bg-warning-subtle/20 px-3 py-2 text-12">
                  <span className="text-secondary">Прокси провайдера будет удалён после сохранения.</span>
                  <Button variant="ghost" size="sm" type="button" onClick={() => setClearProxy(false)}>
                    Отменить
                  </Button>
                </div>
              )}
              <label className="block space-y-1">
                <span className="block font-medium text-primary">
                  {editingHasProxy && !clearProxy
                    ? "Новый прокси провайдера (оставьте пустым, чтобы не менять)"
                    : "Прокси провайдера (HTTPS / SOCKS5, необязательно)"}
                </span>
                <div className="flex items-center gap-2">
                  <input
                    type={showProxyInput ? "text" : "password"}
                    value={proxyUrlInput}
                    onChange={(e) => {
                      setProxyUrlInput(e.target.value);
                      if (e.target.value.trim()) setClearProxy(false);
                    }}
                    placeholder="https://user:pass@proxy.example.com:8443 или socks5h://user:pass@1.2.3.4:1080"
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
                <span className="block text-11 text-tertiary">
                  Используется по умолчанию для всех моделей этого провайдера (если у модели не задан отдельный режим).
                  Поддерживаются <code>https://</code>, <code>http://</code>, <code>socks5://</code> и{" "}
                  <code>socks5h://</code> (для SOCKS5 DNS-резолвинг идёт через прокси). Шифруется (Fernet) в БД.
                </span>
              </label>
            </div>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Описание</span>
              <textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Назначение провайдера, регион, SLA..."
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Теги (через запятую)</span>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="prod, cloud, openai"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Доп. заголовки JSON (опционально, без секретов)</span>
              <input
                type="text"
                value={headersJson}
                onChange={(e) => setHeadersJson(e.target.value)}
                placeholder='{"X-Title": "Gizmo"}'
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
            </label>
          </div>
          <div className="flex items-center justify-between pt-2">
            <div className="flex items-center gap-2">
              <ToggleSwitch value={isActive} size="sm" onChange={() => setIsActive(!isActive)} />
              <span className="text-primary">Провайдер активен</span>
            </div>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" onClick={resetForm}>
                Отмена
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={isSaving}
                disabled={!name.trim() || !baseUrl.trim()}
                onClick={() => void handleSave()}
              >
                {editingId ? "Сохранить" : "Создать"}
              </Button>
            </div>
          </div>
        </section>
      )}

      {data && data.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-subtle">
          <table className="w-full text-13">
            <thead className="bg-layer-1 text-tertiary">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Название</th>
                <th className="px-4 py-2 text-left font-medium">Base URL</th>
                <th className="px-4 py-2 text-left font-medium">Теги</th>
                <th className="px-4 py-2 text-left font-medium">Ключи</th>
                <th className="px-4 py-2 text-left font-medium">Статус</th>
                <th className="px-4 py-2 text-right font-medium">Действия</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle">
              {data.map((provider) => (
                <tr key={provider.id} className="text-primary">
                  <td className="px-4 py-2.5">
                    <div className="font-medium">{provider.name}</div>
                    <div className="text-11 text-tertiary">{provider.provider_type}</div>
                    {provider.description && (
                      <div className="mt-0.5 max-w-xs truncate text-12 text-secondary" title={provider.description}>
                        {provider.description}
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="font-mono text-12 text-secondary">{provider.base_url}</div>
                    {provider.has_proxy && (
                      <div className="mt-0.5 text-11 text-accent-primary">
                        Прокси: <code>{provider.proxy_url_masked}</code>
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap gap-1">
                      {provider.tags.length > 0 ? (
                        provider.tags.map((tag) => (
                          <span key={tag} className="rounded bg-layer-2 px-1.5 py-0.5 text-11 text-secondary">
                            {tag}
                          </span>
                        ))
                      ) : (
                        <span className="text-tertiary">—</span>
                      )}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 text-secondary">{provider.keys_count}</td>
                  <td className="px-4 py-2.5">
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 text-11",
                        provider.is_active ? "bg-success-subtle text-success-primary" : "bg-layer-2 text-tertiary"
                      )}
                    >
                      {provider.is_active ? "активен" : "выключен"}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-right whitespace-nowrap">
                    <button
                      type="button"
                      className="mr-2 rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                      title="Редактировать"
                      onClick={() => openEdit(provider)}
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-tertiary hover:bg-danger-subtle hover:text-danger-primary"
                      title="Удалить"
                      onClick={() => void handleDelete(provider)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-md border border-subtle px-4 py-10 text-center text-13 text-tertiary">
          Провайдеры ИИ ещё не добавлены. Создайте первого провайдера (например OpenAI, OpenRouter или Ollama).
        </div>
      )}
    </div>
  );
}
