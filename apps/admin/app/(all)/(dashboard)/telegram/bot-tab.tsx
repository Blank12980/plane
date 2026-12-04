/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useEffect, useRef, useState } from "react";
import useSWR from "swr";
import { Button } from "@plane/propel/button";
import { TOAST_TYPE, setToast } from "@plane/propel/toast";
import { NotificationsService } from "@plane/services";
import type { TTelegramDeliveryMode, TTelegramVerifyResult } from "@plane/types";
import { Loader, ToggleSwitch } from "@plane/ui";
import { cn } from "@plane/utils";

const notificationsService = new NotificationsService();

const errorMessage = (error: unknown): string => {
  if (error && typeof error === "object") {
    const record = error as Record<string, unknown>;
    if (typeof record.error === "string") return record.error;
    const first = Object.values(record).flat()[0];
    if (typeof first === "string") return first;
  }
  return "Попробуйте ещё раз.";
};

export function TelegramBotTab() {
  const { data, error, isLoading, mutate } = useSWR(
    "TELEGRAM_ADMIN_OVERVIEW",
    () => notificationsService.adminTelegramOverview(),
    { refreshInterval: 30_000 }
  );

  const [botTokenInput, setBotTokenInput] = useState("");
  const [proxyUrlInput, setProxyUrlInput] = useState("");
  const [showProxyInput, setShowProxyInput] = useState(false);
  const [deliveryMode, setDeliveryMode] = useState<TTelegramDeliveryMode>("webhook");
  const [webhookUrlInput, setWebhookUrlInput] = useState("");
  const [verifyResult, setVerifyResult] = useState<TTelegramVerifyResult | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const initializedRef = useRef(false);

  useEffect(() => {
    if (data && !initializedRef.current) {
      initializedRef.current = true;
      setDeliveryMode(data.settings.delivery_mode);
      setWebhookUrlInput(data.settings.webhook_url || data.default_webhook_url || "");
    }
  }, [data]);

  if (isLoading || !data) {
    return error ? (
      <p role="alert" className="text-13 text-danger-primary">
        Не удалось загрузить настройки Telegram.
      </p>
    ) : (
      <Loader className="space-y-3">
        <Loader.Item height="80px" />
        <Loader.Item height="180px" />
      </Loader>
    );
  }

  const { settings, stats, active } = data;

  const toggleEnabled = async (enabled: boolean) => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings({ enabled });
      await mutate(updated, false);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: enabled ? "Telegram включён" : "Telegram выключен",
        message: enabled
          ? "Интеграция Telegram активна. Пользователи могут привязать свои аккаунты."
          : "Доставка уведомлений в Telegram остановлена.",
      });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const saveBotConfig = async () => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings({
        ...(botTokenInput.trim() ? { bot_token: botTokenInput.trim() } : {}),
        ...(proxyUrlInput.trim() ? { proxy_url: proxyUrlInput.trim() } : {}),
        delivery_mode: deliveryMode,
      });
      await mutate(updated, false);
      setBotTokenInput("");
      setProxyUrlInput("");
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Сохранено", message: "Настройки бота обновлены." });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка сохранения", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const clearProxy = async () => {
    if (!window.confirm("Удалить настройки прокси для Telegram Bot API?")) return;
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings({ clear_proxy_url: true });
      await mutate(updated, false);
      setProxyUrlInput("");
      setVerifyResult(null);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Прокси удалён" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const clearToken = async () => {
    if (!window.confirm("Удалить токен бота? Интеграция Telegram будет отключена.")) return;
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminUpdateTelegramSettings({ clear_bot_token: true });
      await mutate(updated, false);
      setVerifyResult(null);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Токен удалён" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const verifyBot = async () => {
    setIsBusy(true);
    try {
      const res = await notificationsService.adminVerifyTelegram({
        bot_token: botTokenInput.trim() || undefined,
        proxy_url: proxyUrlInput.trim() || undefined,
      });
      setVerifyResult(res);
      await mutate();
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Бот доступен",
        message: `Подключён @${res.bot.username} (${res.bot.first_name}).`,
      });
    } catch (err) {
      setVerifyResult(null);
      setToast({ type: TOAST_TYPE.ERROR, title: "Проверка не пройдена", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const registerWebhook = async () => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminSetTelegramWebhook(webhookUrlInput.trim() || undefined);
      await mutate(updated, false);
      setToast({
        type: TOAST_TYPE.SUCCESS,
        title: "Webhook зарегистрирован",
        message: "Telegram будет отправлять команды бота на защищённый URL с проверкой секрета.",
      });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Не удалось настроить webhook", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  const deleteWebhook = async () => {
    setIsBusy(true);
    try {
      const updated = await notificationsService.adminDeleteTelegramWebhook();
      await mutate(updated, false);
      setToast({ type: TOAST_TYPE.SUCCESS, title: "Webhook удалён" });
    } catch (err) {
      setToast({ type: TOAST_TYPE.ERROR, title: "Ошибка", message: errorMessage(err) });
    } finally {
      setIsBusy(false);
    }
  };

  return (
    <div className="max-w-4xl space-y-6">
      {/* Master switch + status */}
      <section className="space-y-4 rounded-md border border-subtle p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-14 font-medium text-primary">
              Интеграция Telegram
              <span
                className={cn("rounded-full px-2 py-0.5 text-11", {
                  "bg-success-subtle text-success-primary": active,
                  "bg-layer-2 text-tertiary": !active,
                })}
              >
                {active ? `Активна (@${settings.bot_username || "bot"})` : "Выключена"}
              </span>
            </div>
            <p className="mt-1 text-12 text-secondary">
              Включите после добавления токена от @BotFather. По умолчанию уведомления выключены у всех пользователей.
            </p>
          </div>
          <ToggleSwitch
            value={settings.enabled}
            disabled={isBusy || (!settings.enabled && !settings.has_bot_token)}
            size="sm"
            onChange={(val) => void toggleEnabled(val)}
          />
        </div>

        {/* Stats */}
        <div className="grid gap-3 border-t border-subtle pt-4 sm:grid-cols-4">
          <div className="rounded border border-subtle p-3">
            <div className="text-11 text-tertiary">Привязано аккаунтов</div>
            <div className="mt-1 text-16 font-semibold text-primary">
              {stats.active_links} / {stats.linked_users}
            </div>
          </div>
          <div className="rounded border border-subtle p-3">
            <div className="text-11 text-tertiary">С активной рассылкой</div>
            <div className="mt-1 text-16 font-semibold text-primary">{stats.users_enabled}</div>
          </div>
          <div className="rounded border border-subtle p-3">
            <div className="text-11 text-tertiary">Отправлено (24ч)</div>
            <div className="mt-1 text-16 font-semibold text-primary">{stats.sent_24h}</div>
          </div>
          <div className="rounded border border-subtle p-3">
            <div className="text-11 text-tertiary">Ошибки (24ч)</div>
            <div className="mt-1 text-16 font-semibold text-primary">{stats.errors_24h}</div>
          </div>
        </div>
      </section>

      {/* Bot token + mode */}
      <section className="space-y-4 rounded-md border border-subtle p-4">
        <h3 className="text-14 font-medium text-primary">Параметры Telegram-бота</h3>

        {settings.has_bot_token && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-layer-1 p-3 text-13">
            <div>
              <span className="text-secondary">Текущий бот: </span>
              <span className="font-medium text-primary">
                {settings.bot_display_name || "Бот"} (@{settings.bot_username || "—"})
              </span>
              <span className="ml-2 text-12 text-tertiary">
                Токен: <code>{settings.bot_token_masked}</code>
              </span>
            </div>
            <Button variant="ghost" size="sm" disabled={isBusy} onClick={() => void clearToken()}>
              Удалить токен
            </Button>
          </div>
        )}

        <label className="block space-y-1 text-13">
          <span className="block font-medium text-primary">
            {settings.has_bot_token
              ? "Новый токен бота (оставьте пустым, чтобы не менять)"
              : "Токен бота от @BotFather"}
          </span>
          <input
            type="password"
            value={botTokenInput}
            onChange={(e) => setBotTokenInput(e.target.value)}
            placeholder="123456789:AAEhBOweik6ad9r_QXMENQjCr..."
            autoComplete="off"
            className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
          />
          <span className="block text-12 text-tertiary">
            При сохранении токен проверяется через Telegram <code>getMe</code> и шифруется (Fernet) в БД.
          </span>
        </label>

        {settings.has_proxy && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded bg-layer-1 p-3 text-13">
            <div>
              <span className="text-secondary">Текущий прокси (только Bot API): </span>
              <code className="font-medium text-primary">{settings.proxy_url_masked}</code>
            </div>
            <Button variant="ghost" size="sm" disabled={isBusy} onClick={() => void clearProxy()}>
              Удалить прокси
            </Button>
          </div>
        )}

        <label className="block space-y-1 text-13">
          <span className="block font-medium text-primary">
            {settings.has_proxy
              ? "Новый прокси для Telegram Bot API (оставьте пустым, чтобы не менять)"
              : "Прокси для Telegram Bot API (HTTPS / SOCKS5, необязательно)"}
          </span>
          <div className="flex items-center gap-2">
            <input
              type={showProxyInput ? "text" : "password"}
              value={proxyUrlInput}
              onChange={(e) => setProxyUrlInput(e.target.value)}
              placeholder="https://user:pass@proxy.example.com:8443 или socks5h://user:pass@1.2.3.4:1080"
              autoComplete="off"
              className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
            />
            <Button variant="secondary" size="sm" type="button" onClick={() => setShowProxyInput((prev) => !prev)}>
              {showProxyInput ? "Скрыть" : "Показать"}
            </Button>
          </div>
          <span className="block text-12 text-tertiary">
            Используется <strong>только</strong> для исходящих запросов к Telegram Bot API (
            <code>api.telegram.org</code>) и не затрагивает другие сервисы. Поддерживаются <code>https://</code>,{" "}
            <code>http://</code>, <code>socks5://</code> и <code>socks5h://</code> (для SOCKS5 DNS-резолвинг
            автоматически выполняется через прокси). Адрес и учётные данные шифруются (Fernet) в БД.
          </span>
        </label>

        <label className="block space-y-1 text-13">
          <span className="block font-medium text-primary">Режим приёма команд бота</span>
          <select
            value={deliveryMode}
            onChange={(e) => setDeliveryMode(e.target.value as TTelegramDeliveryMode)}
            className="w-full max-w-md rounded border border-subtle bg-surface-1 p-2 text-13"
          >
            <option value="webhook">Webhook (рекомендуется для HTTPS в продакшене)</option>
            <option value="polling">Long Polling (для локальной сети / без публичного HTTPS)</option>
          </select>
          <span className="block text-12 text-tertiary">
            В режиме Polling команды (/start, /unlink) забираются задачей Celery Beat раз в минуту или командой{" "}
            <code>python manage.py run_telegram_bot</code> в реальном времени.
          </span>
        </label>

        <div className="flex flex-wrap items-center gap-3 pt-1">
          <Button variant="primary" size="base" loading={isBusy} disabled={isBusy} onClick={() => void saveBotConfig()}>
            Сохранить настройки бота
          </Button>
          <Button
            variant="secondary"
            size="base"
            disabled={isBusy || (!botTokenInput.trim() && !settings.has_bot_token)}
            onClick={() => void verifyBot()}
          >
            Проверить бота
          </Button>
        </div>

        {verifyResult && (
          <div className="space-y-1 rounded border border-success-strong/40 bg-success-subtle p-3 text-12">
            <div className="font-medium text-primary">
              Подключение успешно: @{verifyResult.bot.username} ({verifyResult.bot.first_name}, ID:{" "}
              {verifyResult.bot.id})
            </div>
            <div className="text-secondary">
              Webhook в Telegram: {verifyResult.webhook.url || "не установлен"} · Ожидающих обновлений:{" "}
              {verifyResult.webhook.pending_update_count}
              {typeof verifyResult.proxy_used === "boolean"
                ? ` · Прокси: ${verifyResult.proxy_used ? "используется" : "не используется (напрямую)"}`
                : ""}
              {verifyResult.webhook.last_error_message ? ` · Ошибка: ${verifyResult.webhook.last_error_message}` : ""}
            </div>
          </div>
        )}
      </section>

      {/* Webhook management */}
      {deliveryMode === "webhook" && (
        <section className="space-y-4 rounded-md border border-subtle p-4">
          <h3 className="text-14 font-medium text-primary">Управление Webhook</h3>
          <p className="text-12 text-secondary">
            Webhook защищён автоматически сгенерированным криптостойким секретом{" "}
            <code>X-Telegram-Bot-Api-Secret-Token</code>. URL обязан использовать публичный HTTPS.
          </p>
          <label className="block space-y-1 text-13">
            <span className="block font-medium text-primary">Webhook URL</span>
            <input
              type="url"
              value={webhookUrlInput}
              onChange={(e) => setWebhookUrlInput(e.target.value)}
              placeholder="https://gizmo.example.com/api/integrations/telegram/webhook/"
              className="w-full rounded border border-subtle bg-surface-1 p-2 text-13"
            />
          </label>
          <div className="text-12 text-tertiary">
            Статус:{" "}
            {settings.webhook_registered_at
              ? `Зарегистрирован (${new Date(settings.webhook_registered_at).toLocaleString("ru-RU")})`
              : "Не зарегистрирован"}
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <Button
              variant="primary"
              size="base"
              disabled={isBusy || !settings.has_bot_token}
              loading={isBusy}
              onClick={() => void registerWebhook()}
            >
              Зарегистрировать Webhook
            </Button>
            {settings.webhook_registered_at && (
              <Button variant="secondary" size="base" disabled={isBusy} onClick={() => void deleteWebhook()}>
                Удалить Webhook
              </Button>
            )}
          </div>
        </section>
      )}
    </div>
  );
}
