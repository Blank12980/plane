/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useState } from "react";
import useSWR, { mutate as globalMutate } from "swr";
import { Pencil, Plus, RotateCcw, Trash2 } from "lucide-react";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { AiManagementService } from "@plane/services";
import type { TAIAPIKey } from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const aiService = new AiManagementService();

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

export function AIKeysTab() {
  const { data: keys, error, isLoading, mutate } = useSWR("AI_KEYS", () => aiService.listKeys());
  const { data: providers } = useSWR("AI_PROVIDERS", () => aiService.listProviders());

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [providerId, setProviderId] = useState("");
  const [name, setName] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [budgetLimit, setBudgetLimit] = useState("");
  const [rateLimitRpm, setRateLimitRpm] = useState("");
  const [dailyTokenLimit, setDailyTokenLimit] = useState("");
  const [lifetimeDays, setLifetimeDays] = useState("");
  const [expiresAt, setExpiresAt] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [isActive, setIsActive] = useState(true);
  const [isSaving, setIsSaving] = useState(false);

  const resetForm = () => {
    setEditingId(null);
    setShowForm(false);
    setProviderId(providers?.[0]?.id ?? "");
    setName("");
    setApiSecret("");
    setBudgetLimit("");
    setRateLimitRpm("");
    setDailyTokenLimit("");
    setLifetimeDays("");
    setExpiresAt("");
    setDescription("");
    setTagsInput("");
    setIsActive(true);
  };

  const openEdit = (key: TAIAPIKey) => {
    setEditingId(key.id);
    setProviderId(key.provider_id);
    setName(key.name);
    setApiSecret("");
    setBudgetLimit(key.budget_limit_usd ?? "");
    setRateLimitRpm(key.rate_limit_rpm ? String(key.rate_limit_rpm) : "");
    setDailyTokenLimit(key.daily_token_limit ? String(key.daily_token_limit) : "");
    setLifetimeDays(key.lifetime_days ? String(key.lifetime_days) : "");
    setExpiresAt(key.expires_at ? key.expires_at.slice(0, 16) : "");
    setDescription(key.description);
    setTagsInput(key.tags.join(", "));
    setIsActive(key.is_active);
    setShowForm(true);
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      const payload = {
        provider_id: providerId,
        name: name.trim(),
        description: description.trim(),
        tags: parseTags(tagsInput),
        budget_limit_usd: budgetLimit.trim() ? budgetLimit.trim() : null,
        rate_limit_rpm: rateLimitRpm.trim() ? Number(rateLimitRpm) : null,
        daily_token_limit: dailyTokenLimit.trim() ? Number(dailyTokenLimit) : null,
        lifetime_days: lifetimeDays.trim() ? Number(lifetimeDays) : null,
        expires_at: expiresAt.trim() ? new Date(expiresAt).toISOString() : null,
        is_active: isActive,
        ...(apiSecret.trim() ? { api_secret: apiSecret.trim() } : {}),
      };
      if (editingId) {
        await aiService.updateKey(editingId, payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "API-ключ обновлён" });
      } else {
        await aiService.createKey(payload);
        setToast({ type: TOAST_TYPE.SUCCESS, title: "API-ключ создан", message: "Секрет зашифрован и сохранён." });
      }
      await mutate();
      await globalMutate("AI_OVERVIEW");
      await globalMutate("AI_MODELS");
      resetForm();
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsSaving(false);
    }
  };

  const handleResetUsage = async (key: TAIAPIKey) => {
    if (!window.confirm(`Сбросить счётчики расхода и запросов для ключа «${key.name}»?`)) return;
    try {
      await aiService.updateKey(key.id, { reset_usage: true });
      await mutate();
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Счётчики сброшены" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    }
  };

  const handleDelete = async (key: TAIAPIKey) => {
    if (!window.confirm(`Удалить API-ключ «${key.name}» и все привязанные к нему модели?`)) return;
    try {
      await aiService.deleteKey(key.id);
      await mutate();
      await globalMutate("AI_OVERVIEW");
      await globalMutate("AI_MODELS");
      setToast({ type: TOAST_TYPE.SUCCESS, title: "API-ключ удалён" });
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
    return <p className="text-13 text-danger-primary">Не удалось загрузить API-ключи ИИ.</p>;
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-13 text-secondary">
          Каждый API-ключ ссылается на провайдера, хранит зашифрованный секрет (Fernet), лимиты бюджета/RPM/токенов и
          срок действия.
        </p>
        <Button
          variant="primary"
          size="sm"
          disabled={!providers || providers.length === 0}
          onClick={() => {
            resetForm();
            setShowForm(true);
          }}
        >
          <Plus className="mr-1.5 h-4 w-4" />
          Добавить API-ключ
        </Button>
      </div>

      {(!providers || providers.length === 0) && (
        <div className="rounded-md border border-subtle bg-layer-1 p-4 text-13 text-secondary">
          Сначала создайте хотя бы одного провайдера на вкладке «Провайдеры».
        </div>
      )}

      {showForm && (
        <section className="space-y-4 rounded-md border border-subtle bg-layer-1 p-4 text-13">
          <div className="text-14 font-medium text-primary">
            {editingId ? "Редактировать API-ключ" : "Новый API-ключ"}
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="space-y-1">
              <span className="block font-medium text-primary">Провайдер *</span>
              <select
                value={providerId}
                onChange={(e) => setProviderId(e.target.value)}
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              >
                <option value="">Выберите провайдера...</option>
                {(providers || []).map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.provider_type})
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Название ключа *</span>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Например: Production Key"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">
                API Secret {editingId ? "(оставьте пустым, чтобы не менять)" : ""}
              </span>
              <input
                type="password"
                value={apiSecret}
                onChange={(e) => setApiSecret(e.target.value)}
                placeholder={editingId ? "•••••••• (введите новый секрет для замены)" : "sk-..."}
                autoComplete="new-password"
                className="font-mono w-full rounded border border-subtle bg-surface-1 px-2.5 py-2 text-12"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Лимит бюджета (USD)</span>
              <input
                type="number"
                step="0.01"
                min="0"
                value={budgetLimit}
                onChange={(e) => setBudgetLimit(e.target.value)}
                placeholder="Без ограничения"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Лимит запросов (RPM)</span>
              <input
                type="number"
                min="1"
                value={rateLimitRpm}
                onChange={(e) => setRateLimitRpm(e.target.value)}
                placeholder="Например: 60"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1">
              <span className="block font-medium text-primary">Дневной лимит токенов</span>
              <input
                type="number"
                min="1"
                value={dailyTokenLimit}
                onChange={(e) => setDailyTokenLimit(e.target.value)}
                placeholder="Без ограничения"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="block font-medium text-primary">Время жизни (дней)</span>
                <input
                  type="number"
                  min="1"
                  max="3650"
                  value={lifetimeDays}
                  onChange={(e) => setLifetimeDays(e.target.value)}
                  placeholder="90"
                  className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
                />
              </label>
              <label className="space-y-1">
                <span className="block font-medium text-primary">Или истекает в дату</span>
                <input
                  type="datetime-local"
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                  className="w-full rounded border border-subtle bg-surface-1 px-2 py-2 text-12"
                />
              </label>
            </div>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Описание</span>
              <textarea
                rows={2}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="Владелец ключа, лимиты тарифа..."
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
            <label className="space-y-1 md:col-span-2">
              <span className="block font-medium text-primary">Теги (через запятую)</span>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="team-core, billing-main"
                className="w-full rounded border border-subtle bg-surface-1 px-2.5 py-2"
              />
            </label>
          </div>
          <div className="flex items-center justify-between pt-2">
            <div className="flex items-center gap-2">
              <ToggleSwitch value={isActive} size="sm" onChange={() => setIsActive(!isActive)} />
              <span className="text-primary">Ключ активен</span>
            </div>
            <div className="flex gap-2">
              <Button variant="secondary" size="sm" onClick={resetForm}>
                Отмена
              </Button>
              <Button
                variant="primary"
                size="sm"
                loading={isSaving}
                disabled={!providerId || !name.trim()}
                onClick={() => void handleSave()}
              >
                {editingId ? "Сохранить" : "Создать"}
              </Button>
            </div>
          </div>
        </section>
      )}

      {keys && keys.length > 0 ? (
        <div className="overflow-x-auto rounded-md border border-subtle">
          <table className="w-full text-13">
            <thead className="bg-layer-1 text-tertiary">
              <tr>
                <th className="px-4 py-2 text-left font-medium">Ключ / Провайдер</th>
                <th className="px-4 py-2 text-left font-medium">Секрет</th>
                <th className="px-4 py-2 text-left font-medium">Лимиты и расход</th>
                <th className="px-4 py-2 text-left font-medium">Время жизни</th>
                <th className="px-4 py-2 text-left font-medium">Статус</th>
                <th className="px-4 py-2 text-right font-medium">Действия</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-subtle">
              {keys.map((key) => (
                <tr key={key.id} className="text-primary">
                  <td className="px-4 py-2.5">
                    <div className="font-medium">{key.name}</div>
                    <div className="text-12 text-secondary">{key.provider.name}</div>
                    {key.tags.length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {key.tags.map((tag) => (
                          <span key={tag} className="rounded bg-layer-2 px-1.5 py-0.5 text-11 text-secondary">
                            {tag}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                  <td className="font-mono px-4 py-2.5 text-12 text-secondary">
                    {key.has_secret ? key.secret_hint : <span className="text-tertiary">не задан</span>}
                  </td>
                  <td className="space-y-0.5 px-4 py-2.5 text-12 text-secondary">
                    <div>
                      Расход: <strong>${Number(key.spent_usd || 0).toFixed(4)}</strong>
                      {key.budget_limit_usd ? ` / $${Number(key.budget_limit_usd).toFixed(2)}` : " (без лимита)"}
                    </div>
                    <div>
                      Запросов: {key.total_requests} · Токенов: {key.total_tokens.toLocaleString("ru-RU")}
                    </div>
                    <div className="text-11 text-tertiary">
                      {key.rate_limit_rpm ? `${key.rate_limit_rpm} RPM` : "RPM ∞"} ·{" "}
                      {key.daily_token_limit
                        ? `${key.daily_token_limit.toLocaleString("ru-RU")} ток/день`
                        : "Ток/день ∞"}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 text-12 whitespace-nowrap text-secondary">
                    {key.expires_at ? new Date(key.expires_at).toLocaleString("ru-RU") : "Бессрочно"}
                  </td>
                  <td className="px-4 py-2.5">
                    <span
                      className={cn(
                        "rounded-full px-2 py-0.5 text-11",
                        !key.is_active
                          ? "bg-layer-2 text-tertiary"
                          : key.is_expired || key.is_budget_exceeded
                            ? "bg-danger-subtle text-danger-primary"
                            : "bg-success-subtle text-success-primary"
                      )}
                    >
                      {!key.is_active
                        ? "выключен"
                        : key.is_expired
                          ? "истёк"
                          : key.is_budget_exceeded
                            ? "лимит исчерпан"
                            : "активен"}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-right whitespace-nowrap">
                    <button
                      type="button"
                      className="mr-1.5 rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                      title="Сбросить счётчики расхода"
                      onClick={() => void handleResetUsage(key)}
                    >
                      <RotateCcw className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className="mr-1.5 rounded p-1 text-tertiary hover:bg-layer-2 hover:text-primary"
                      title="Редактировать"
                      onClick={() => openEdit(key)}
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className="rounded p-1 text-tertiary hover:bg-danger-subtle hover:text-danger-primary"
                      title="Удалить"
                      onClick={() => void handleDelete(key)}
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
          API-ключи ещё не добавлены.
        </div>
      )}
    </div>
  );
}
