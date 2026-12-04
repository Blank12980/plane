/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useState } from "react";
import { Button } from "@plane/propel/button";
import type {
  TChannelNotificationPreferences,
  TChannelNotificationPreferencesPatch,
  TNotificationDeliveryMode,
  TNotificationEventKey,
  TNotificationRelationKey,
  TNotificationScopeOverride,
  TTelegramChannelPreferences,
  TTelegramChannelPreferencesPatch,
  TUserNotificationScopes,
} from "@plane/types";
import { ToggleSwitch } from "@plane/ui";
import { SettingsControlItem } from "@/components/settings/control-item";

type TEventMeta = {
  key: TNotificationEventKey;
  title: string;
  description: string;
  indented?: boolean;
};

const EVENT_ITEMS: TEventMeta[] = [
  {
    key: "mention",
    title: "Упоминания (@)",
    description: "Когда вас упоминают в описании задачи или в комментарии.",
  },
  {
    key: "assigned",
    title: "Назначение задачи",
    description: "Когда вас назначают исполнителем задачи.",
  },
  {
    key: "comment",
    title: "Комментарии",
    description: "Новые комментарии и ответы в отслеживаемых задачах.",
  },
  {
    key: "state_change",
    title: "Изменение статуса",
    description: "Любое изменение состояния задачи.",
  },
  {
    key: "issue_completed",
    title: "Завершение задачи",
    description: "Уведомлять при переходе задачи в завершённый статус (даже если прочие статусы выключены).",
    indented: true,
  },
  {
    key: "property_change",
    title: "Изменение свойств",
    description: "Приоритет, сроки, дедлайн, метки, циклы, модули и другие поля.",
  },
  {
    key: "time_budget",
    title: "Лимит бюджета времени",
    description: "Превышение месячного лимита часов по проекту или модулю.",
  },
];

const RELATION_ITEMS: { key: TNotificationRelationKey; title: string; description: string }[] = [
  { key: "mentioned", title: "Упоминания", description: "Задачи, где вас упомянули напрямую." },
  { key: "assigned", title: "Назначенные на меня", description: "Задачи, где вы указаны исполнителем." },
  { key: "created", title: "Созданные мной", description: "Задачи, автором которых вы являетесь." },
  { key: "subscribed", title: "Отслеживаемые", description: "Задачи, на которые вы подписаны." },
];

type Props = {
  channel: "email" | "telegram";
  preferences: TChannelNotificationPreferences | TTelegramChannelPreferences;
  scopes?: TUserNotificationScopes;
  allowImmediateDelivery: boolean;
  includeCommentBodyAllowed?: boolean;
  disabled?: boolean;
  onPatch: (patch: TChannelNotificationPreferencesPatch & TTelegramChannelPreferencesPatch) => Promise<void>;
};

export function ChannelPreferencesEditor({
  channel,
  preferences,
  scopes,
  allowImmediateDelivery,
  includeCommentBodyAllowed = true,
  disabled = false,
  onPatch,
}: Props) {
  const [selectedScopeType, setSelectedScopeType] = useState<"project" | "workspace">("project");
  const [selectedScopeId, setSelectedScopeId] = useState("");
  const [quietStart, setQuietStart] = useState(preferences.quiet_hours.start);
  const [quietEnd, setQuietEnd] = useState(preferences.quiet_hours.end);

  useEffect(() => {
    setQuietStart(preferences.quiet_hours.start);
    setQuietEnd(preferences.quiet_hours.end);
  }, [preferences.quiet_hours.start, preferences.quiet_hours.end]);

  const tgPrefs = channel === "telegram" ? (preferences as TTelegramChannelPreferences) : null;

  const updateEvent = (key: TNotificationEventKey, value: boolean) => {
    void onPatch({ events: { [key]: value } });
  };

  const updateRelation = (key: TNotificationRelationKey, value: boolean) => {
    void onPatch({ relations: { [key]: value } });
  };

  const updateDeliveryMode = (mode: TNotificationDeliveryMode) => {
    void onPatch({ delivery_mode: mode });
  };

  const toggleMuteWorkspace = (wsId: string) => {
    const exists = preferences.muted_workspace_ids.includes(wsId);
    const next = exists
      ? preferences.muted_workspace_ids.filter((id) => id !== wsId)
      : [...preferences.muted_workspace_ids, wsId];
    void onPatch({ muted_workspace_ids: next });
  };

  const toggleMuteProject = (projId: string) => {
    const exists = preferences.muted_project_ids.includes(projId);
    const next = exists
      ? preferences.muted_project_ids.filter((id) => id !== projId)
      : [...preferences.muted_project_ids, projId];
    void onPatch({ muted_project_ids: next });
  };

  const addOverride = () => {
    if (!selectedScopeId) return;
    if (selectedScopeType === "project") {
      const next: Record<string, TNotificationScopeOverride> = {
        ...preferences.project_overrides,
        [selectedScopeId]: preferences.project_overrides[selectedScopeId] ?? {
          enabled: true,
          events: { ...preferences.events },
        },
      };
      void onPatch({ project_overrides: next });
    } else {
      const next: Record<string, TNotificationScopeOverride> = {
        ...preferences.workspace_overrides,
        [selectedScopeId]: preferences.workspace_overrides[selectedScopeId] ?? {
          enabled: true,
          events: { ...preferences.events },
        },
      };
      void onPatch({ workspace_overrides: next });
    }
    setSelectedScopeId("");
  };

  const removeOverride = (type: "project" | "workspace", id: string) => {
    if (type === "project") {
      const next = { ...preferences.project_overrides };
      delete next[id];
      void onPatch({ project_overrides: next });
    } else {
      const next = { ...preferences.workspace_overrides };
      delete next[id];
      void onPatch({ workspace_overrides: next });
    }
  };

  const updateOverrideEvent = (
    type: "project" | "workspace",
    id: string,
    eventKey: TNotificationEventKey,
    value: boolean
  ) => {
    const map = type === "project" ? preferences.project_overrides : preferences.workspace_overrides;
    const current = map[id] ?? { enabled: true, events: {} };
    const next = {
      ...map,
      [id]: {
        ...current,
        events: { ...current.events, [eventKey]: value },
      },
    };
    void onPatch(type === "project" ? { project_overrides: next } : { workspace_overrides: next });
  };

  const workspaceName = (id: string) => scopes?.workspaces.find((w) => w.id === id)?.name ?? id;
  const projectLabel = (id: string) => {
    const p = scopes?.projects.find((item) => item.id === id);
    return p ? `${p.identifier} — ${p.name}` : id;
  };

  return (
    <div className="space-y-6">
      {/* Events */}
      <section className="space-y-1">
        <h4 className="text-13 font-medium text-primary">События</h4>
        <p className="text-12 text-tertiary">Выберите, какие типы событий отправлять в этот канал.</p>
        <div className="mt-2 flex flex-col gap-y-1">
          {EVENT_ITEMS.map((item) => {
            const control = (
              <SettingsControlItem
                key={item.key}
                title={item.title}
                description={item.description}
                control={
                  <ToggleSwitch
                    value={Boolean(preferences.events[item.key])}
                    disabled={disabled}
                    onChange={(val) => updateEvent(item.key, val)}
                    size="sm"
                  />
                }
              />
            );
            return item.indented ? (
              <div key={item.key} className="border-l-3 border-subtle-1 pl-3">
                {control}
              </div>
            ) : (
              control
            );
          })}
        </div>
      </section>

      {/* Relation filters */}
      <section className="space-y-2 border-t border-subtle pt-5">
        <h4 className="text-13 font-medium text-primary">Роль в задаче</h4>
        <p className="text-12 text-tertiary">Фильтровать уведомления в зависимости от вашего отношения к задаче.</p>
        <div className="grid gap-2 sm:grid-cols-2">
          {RELATION_ITEMS.map((item) => (
            <div
              key={item.key}
              className="flex items-start justify-between gap-3 rounded-md border border-subtle p-3 text-13"
            >
              <div>
                <div className="font-medium text-primary">{item.title}</div>
                <div className="text-12 text-tertiary">{item.description}</div>
              </div>
              <ToggleSwitch
                value={Boolean(preferences.relations[item.key])}
                disabled={disabled}
                onChange={(val) => updateRelation(item.key, val)}
                size="sm"
              />
            </div>
          ))}
        </div>
      </section>

      {/* Delivery mode & Telegram display options */}
      <section className="space-y-3 border-t border-subtle pt-5">
        <h4 className="text-13 font-medium text-primary">Режим доставки</h4>
        <div className="flex flex-wrap gap-3">
          <button
            type="button"
            disabled={disabled || !allowImmediateDelivery}
            onClick={() => updateDeliveryMode("immediate")}
            className={`rounded-md border px-3 py-2 text-left text-13 transition-colors ${
              preferences.delivery_mode === "immediate"
                ? "border-accent-strong bg-accent-primary/5 text-primary"
                : "border-subtle text-secondary hover:bg-layer-1"
            } ${!allowImmediateDelivery ? "cursor-not-allowed opacity-50" : ""}`}
          >
            <div className="font-medium">Мгновенно</div>
            <div className="text-11 text-tertiary">Отправлять сразу после события</div>
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => updateDeliveryMode("batched")}
            className={`rounded-md border px-3 py-2 text-left text-13 transition-colors ${
              preferences.delivery_mode === "batched"
                ? "border-accent-strong bg-accent-primary/5 text-primary"
                : "border-subtle text-secondary hover:bg-layer-1"
            }`}
          >
            <div className="font-medium">Сводка (раз в 5 минут)</div>
            <div className="text-11 text-tertiary">Группировать обновления по задаче</div>
          </button>
        </div>
        {!allowImmediateDelivery && (
          <p className="text-12 text-tertiary">
            Администратор экземпляра ограничил доставку для этого канала режимом сводки.
          </p>
        )}

        {tgPrefs && (
          <div className="space-y-1 pt-2">
            <SettingsControlItem
              title="Показывать текст комментариев"
              description={
                includeCommentBodyAllowed
                  ? "Включать фрагмент комментария прямо в сообщение Telegram."
                  : "Отключено политикой безопасности администратора экземпляра."
              }
              control={
                <ToggleSwitch
                  value={includeCommentBodyAllowed && Boolean(tgPrefs.include_comment_body)}
                  disabled={disabled || !includeCommentBodyAllowed}
                  onChange={(val) => void onPatch({ include_comment_body: val })}
                  size="sm"
                />
              }
            />
            <SettingsControlItem
              title="Добавлять ссылку на задачу"
              description="Показывать прямую кнопку-ссылку «Открыть задачу в Gizmo»."
              control={
                <ToggleSwitch
                  value={Boolean(tgPrefs.include_link)}
                  disabled={disabled}
                  onChange={(val) => void onPatch({ include_link: val })}
                  size="sm"
                />
              }
            />
          </div>
        )}
      </section>

      {/* Quiet hours */}
      <section className="space-y-3 border-t border-subtle pt-5">
        <div className="flex items-center justify-between gap-4">
          <div>
            <h4 className="text-13 font-medium text-primary">Тихие часы (не беспокоить)</h4>
            <p className="text-12 text-tertiary">
              Действуют по часовому поясу вашего профиля Gizmo. Поддерживаются ночные интервалы (например, 22:00 –
              08:00).
            </p>
          </div>
          <ToggleSwitch
            value={preferences.quiet_hours.enabled}
            disabled={disabled}
            onChange={(enabled) => void onPatch({ quiet_hours: { enabled } })}
            size="sm"
          />
        </div>

        {preferences.quiet_hours.enabled && (
          <div className="flex flex-wrap items-end gap-4 rounded-md border border-subtle p-3 text-13">
            <label className="space-y-1">
              <span className="block text-12 text-secondary">Начало</span>
              <input
                type="time"
                value={quietStart}
                onChange={(e) => setQuietStart(e.target.value)}
                className="rounded border border-subtle bg-surface-1 px-2 py-1 text-13"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-12 text-secondary">Окончание</span>
              <input
                type="time"
                value={quietEnd}
                onChange={(e) => setQuietEnd(e.target.value)}
                className="rounded border border-subtle bg-surface-1 px-2 py-1 text-13"
              />
            </label>
            <label className="space-y-1">
              <span className="block text-12 text-secondary">Поведение в тихие часы</span>
              <select
                value={preferences.quiet_hours.mute ? "mute" : "defer"}
                onChange={(e) => void onPatch({ quiet_hours: { mute: e.target.value === "mute" } })}
                className="rounded border border-subtle bg-surface-1 px-2 py-1.5 text-13"
              >
                <option value="mute">Не отправлять</option>
                <option value="defer">Отложить до окончания тихих часов</option>
              </select>
            </label>
            <Button
              variant="secondary"
              size="sm"
              disabled={disabled}
              onClick={() => void onPatch({ quiet_hours: { start: quietStart, end: quietEnd } })}
            >
              Применить время
            </Button>
          </div>
        )}
      </section>

      {/* Per-workspace and per-project rules */}
      {scopes && (scopes.workspaces.length > 0 || scopes.projects.length > 0) && (
        <section className="space-y-3 border-t border-subtle pt-5">
          <h4 className="text-13 font-medium text-primary">Исключения по пространствам и проектам</h4>
          <p className="text-12 text-tertiary">
            Отключайте шумные пространства/проекты целиком или задавайте для них индивидуальные правила событий.
          </p>

          {/* Muted workspaces */}
          {scopes.workspaces.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-12 font-medium text-secondary">Заглушённые пространства</div>
              <div className="flex flex-wrap gap-2">
                {scopes.workspaces.map((ws) => {
                  const muted = preferences.muted_workspace_ids.includes(ws.id);
                  return (
                    <button
                      key={ws.id}
                      type="button"
                      disabled={disabled}
                      onClick={() => toggleMuteWorkspace(ws.id)}
                      className={`rounded-full border px-2.5 py-1 text-12 transition-colors ${
                        muted
                          ? "border-danger-strong/50 bg-danger-subtle text-danger-primary"
                          : "border-subtle bg-surface-1 text-secondary hover:text-primary"
                      }`}
                    >
                      {muted ? "🔇 " : "🔔 "}
                      {ws.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Muted projects */}
          {scopes.projects.length > 0 && (
            <div className="space-y-1.5">
              <div className="text-12 font-medium text-secondary">Заглушённые проекты</div>
              <div className="flex flex-wrap gap-2">
                {scopes.projects.map((proj) => {
                  const muted = preferences.muted_project_ids.includes(proj.id);
                  return (
                    <button
                      key={proj.id}
                      type="button"
                      disabled={disabled}
                      onClick={() => toggleMuteProject(proj.id)}
                      className={`rounded-full border px-2.5 py-1 text-12 transition-colors ${
                        muted
                          ? "border-danger-strong/50 bg-danger-subtle text-danger-primary"
                          : "border-subtle bg-surface-1 text-secondary hover:text-primary"
                      }`}
                    >
                      {muted ? "🔇 " : "🔔 "}
                      {proj.identifier} · {proj.name}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* Custom per-scope event overrides */}
          <div className="space-y-2 pt-2">
            <div className="text-12 font-medium text-secondary">
              Индивидуальные правила для проекта или пространства
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <select
                value={selectedScopeType}
                onChange={(e) => {
                  setSelectedScopeType(e.target.value as "project" | "workspace");
                  setSelectedScopeId("");
                }}
                className="rounded border border-subtle bg-surface-1 px-2 py-1.5 text-12"
              >
                <option value="project">Проект</option>
                <option value="workspace">Пространство</option>
              </select>
              <select
                value={selectedScopeId}
                onChange={(e) => setSelectedScopeId(e.target.value)}
                className="min-w-48 rounded border border-subtle bg-surface-1 px-2 py-1.5 text-12"
              >
                <option value="">Выберите…</option>
                {selectedScopeType === "project"
                  ? scopes.projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.identifier} — {p.name}
                      </option>
                    ))
                  : scopes.workspaces.map((w) => (
                      <option key={w.id} value={w.id}>
                        {w.name}
                      </option>
                    ))}
              </select>
              <Button variant="secondary" size="sm" disabled={disabled || !selectedScopeId} onClick={addOverride}>
                Добавить правило
              </Button>
            </div>

            {Object.entries(preferences.workspace_overrides).map(([wsId, ov]) => (
              <div key={`ws-${wsId}`} className="space-y-2 rounded-md border border-subtle p-3 text-12">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-primary">Пространство: {workspaceName(wsId)}</span>
                  <Button variant="ghost" size="sm" onClick={() => removeOverride("workspace", wsId)}>
                    Удалить
                  </Button>
                </div>
                <div className="flex flex-wrap gap-3">
                  {EVENT_ITEMS.map((ev) => (
                    <label key={ev.key} className="flex items-center gap-1.5 text-secondary">
                      <input
                        type="checkbox"
                        checked={Boolean(ov.events?.[ev.key] ?? preferences.events[ev.key])}
                        onChange={(e) => updateOverrideEvent("workspace", wsId, ev.key, e.target.checked)}
                      />
                      {ev.title}
                    </label>
                  ))}
                </div>
              </div>
            ))}

            {Object.entries(preferences.project_overrides).map(([projId, ov]) => (
              <div key={`proj-${projId}`} className="space-y-2 rounded-md border border-subtle p-3 text-12">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-primary">Проект: {projectLabel(projId)}</span>
                  <Button variant="ghost" size="sm" onClick={() => removeOverride("project", projId)}>
                    Удалить
                  </Button>
                </div>
                <div className="flex flex-wrap gap-3">
                  {EVENT_ITEMS.map((ev) => (
                    <label key={ev.key} className="flex items-center gap-1.5 text-secondary">
                      <input
                        type="checkbox"
                        checked={Boolean(ov.events?.[ev.key] ?? preferences.events[ev.key])}
                        onChange={(e) => updateOverrideEvent("project", projId, ev.key, e.target.checked)}
                      />
                      {ev.title}
                    </label>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
