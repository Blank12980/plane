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
        <h3 className="text-14 font-medium text-primary">2. Режим Webhook vs Long Polling</h3>
        <ul className="list-disc space-y-1 pl-5">
          <li>
            <strong>Webhook (продакшен с HTTPS):</strong> нажмите «Зарегистрировать Webhook». Telegram будет отправлять
            входящие команды на <code>/api/integrations/telegram/webhook/</code> с проверкой криптостойкого заголовка{" "}
            <code>X-Telegram-Bot-Api-Secret-Token</code>.
          </li>
          <li>
            <strong>Long Polling (локальная сеть / разработка без HTTPS):</strong> выберите режим «Long Polling». Celery
            Beat автоматически забирает команды раз в минуту, либо запустите{" "}
            <code>python manage.py run_telegram_bot</code> для мгновенного отклика.
          </li>
        </ul>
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
