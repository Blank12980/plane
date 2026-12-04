/**
 * Copyright (c) 2023-present Gizmo Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export function TelegramGuideTab() {
  return (
    <div className="max-w-3xl space-y-5 text-13 text-secondary">
      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">1. Создание бота в Telegram</h3>
        <ol className="list-decimal space-y-1 pl-5">
          <li>
            Откройте официальный бот <code>@BotFather</code> в Telegram.
          </li>
          <li>
            Отправьте команду <code>/newbot</code>, задайте имя и username бота (должен оканчиваться на <code>bot</code>
            ).
          </li>
          <li>Скопируйте выданный HTTP API токен и вставьте его на вкладке «Бот и подключение».</li>
          <li>
            Нажмите «Сохранить настройки бота» — Gizmo проверит токен через <code>getMe</code> и сохранит его в
            зашифрованном виде.
          </li>
        </ol>
      </section>

      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">2. Режим работы: Cloudflare Workers vs Webhook / Polling</h3>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            <strong>Cloudflare Workers (рекомендуется):</strong> код бота, проверка входящих webhook Telegram (
            <code>/webhooks/telegram</code>) и отправка уведомлений (<code>/webhooks/tracker</code>) выполняются на
            Cloudflare Workers + D1. Основной сервер Gizmo не обращается к <code>api.telegram.org</code> и не хранит{" "}
            <code>BOT_TOKEN</code>.
          </li>
          <li>
            <strong>Webhook (прямой HTTPS на Gizmo):</strong> Telegram отправляет входящие команды на{" "}
            <code>/api/integrations/telegram/webhook/</code> с проверкой заголовка{" "}
            <code>X-Telegram-Bot-Api-Secret-Token</code>.
          </li>
          <li>
            <strong>Long Polling (локальная сеть / разработка без HTTPS):</strong> выберите режим «Long Polling». Celery
            Beat автоматически забирает команды раз в минуту, либо запустите{" "}
            <code>python manage.py run_telegram_bot</code>.
          </li>
        </ul>
      </section>

      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">
          2.1. Развёртывание Cloudflare Worker (<code>apps/telegram-worker</code>)
        </h3>
        <ol className="list-decimal space-y-1 pl-5">
          <li>
            Создайте базу D1 и примените миграцию: <code>npx wrangler d1 create gizmo-bot-receipts</code> → впишите{" "}
            <code>database_id</code> и <code>TRACKER_BASE_URL</code> в <code>wrangler.jsonc</code> →{" "}
            <code>npx wrangler d1 migrations apply gizmo-bot-receipts --remote</code>.
          </li>
          <li>
            На вкладке «Бот и подключение» выберите режим <strong>Cloudflare Workers</strong> и нажмите «Сгенерировать
            секреты».
          </li>
          <li>
            Загрузите секреты в Worker: <code>BOT_TOKEN</code>, <code>TELEGRAM_WEBHOOK_SECRET</code>,{" "}
            <code>TRACKER_API_KEY</code> и <code>TRACKER_HMAC_SECRET</code> через{" "}
            <code>npx wrangler secret put &lt;NAME&gt;</code>, затем выполните <code>npx wrangler deploy</code>.
          </li>
          <li>
            Проверьте связь с российского VPS (<code>scripts/preflight_check.sh</code>) и зарегистрируйте Telegram
            Webhook скриптом <code>python3 scripts/register_webhook.py</code>.
          </li>
        </ol>
      </section>

      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">3. Как подключаются пользователи</h3>
        <ol className="list-decimal space-y-1 pl-5">
          <li>
            Пользователь открывает «Настройки профиля → Уведомления» в Gizmo (или использует MCP-инструмент{" "}
            <code>start_telegram_link</code>).
          </li>
          <li>
            Нажимает «Привязать Telegram» — создаётся одноразовая ссылка на 10 минут (в БД хранится только её SHA-256
            хеш).
          </li>
          <li>
            Переходит по ссылке и нажимает «Start» в личном чате с ботом (групповые чаты заблокированы из соображений
            безопасности).
          </li>
          <li>Включает рассылку и настраивает нужные события, тихие часы и фильтры по проектам/пространствам.</li>
        </ol>
      </section>

      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">4. Проксирование Telegram Bot API (HTTPS / SOCKS5)</h3>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            Если серверу недоступен прямой выход к <code>https://api.telegram.org</code>, на вкладке «Бот и подключение»
            можно указать прокси (<code>https://</code>, <code>http://</code>, <code>socks5://</code> или{" "}
            <code>socks5h://</code>, с логином/паролем или без).
          </li>
          <li>
            Прокси применяется <strong>исключительно</strong> к исходящим запросам Telegram Bot API и не влияет на SMTP,
            AI-провайдеры, вебхуки или другие интеграции Gizmo.
          </li>
          <li>
            Для <code>socks5://</code> резолвинг DNS автоматически выполняется на стороне прокси (
            <code>socks5h://</code>
            ). В режиме Long Polling вся работа бота идёт полностью через прокси; в режиме Webhook проксируется
            регистрация/отправка сообщений, но сам Telegram по-прежнему должен иметь доступ к вашему публичному HTTPS
            Webhook URL.
          </li>
        </ul>
      </section>

      <section className="space-y-2">
        <h3 className="text-14 font-medium text-primary">5. Команды бота</h3>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            <code>/start &lt;token&gt;</code> — привязка аккаунта Gizmo
          </li>
          <li>
            <code>/tasks</code> — до 10 назначенных пользователю задач
          </li>
          <li>
            <code>/issue WEB-123</code> — краткая карточка задачи
          </li>
          <li>
            <code>/status</code> — текущий статус привязки и активных событий
          </li>
          <li>
            <code>/resume</code> / <code>/pause</code> — быстро включить или приостановить уведомления
          </li>
          <li>
            <code>/unlink</code> — отвязать аккаунт
          </li>
          <li>
            <code>/help</code> — справка
          </li>
        </ul>
      </section>
    </div>
  );
}
