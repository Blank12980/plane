# Gizmo × Telegram: Cloudflare Worker

Cloudflare Worker для приёма webhook-обновлений от Telegram, вызова внутреннего API Gizmo и доставки уведомлений из Outbox Gizmo в Telegram без прямых запросов к `api.telegram.org` с российского VPS.

## Структура

- `src/index.ts` — Worker (`GET /health`, `POST /webhooks/telegram`, `POST /webhooks/tracker`, `POST /webhooks/tracker/verify`, `scheduled`)
- `migrations/0001_receipts.sql` — схема D1 для дедупликации и 90-секундных lease
- `wrangler.jsonc` — конфигурация Worker, D1 (`DB`) и Cron (`15 3 * * *`)
- `scripts/register_webhook.py` — регистрация Telegram webhook на Worker URL
- `scripts/send_test_event.py` — тестовая отправка HMAC-подписанного события
- `scripts/preflight_check.sh` — проверка доступности Worker с российского VPS

## Развёртывание

1. Установите зависимости и авторизуйтесь в Cloudflare:

   ```bash
   cd apps/telegram-worker
   npm install
   npx wrangler login
   npx wrangler d1 create gizmo-bot-receipts
   ```

2. Впишите выданный `database_id` в `wrangler.jsonc` и укажите ваш домен в `vars.TRACKER_BASE_URL` (например, `https://tracker.example.com`).

3. Примените миграцию D1 и задеплойте Worker:

   ```bash
   npx wrangler d1 migrations apply gizmo-bot-receipts --remote
   npx wrangler deploy
   ```

4. В админке Gizmo (**God Mode → Telegram → Бот и подключение**) выберите режим **Cloudflare Workers**, сгенерируйте `TRACKER_API_KEY` и `TRACKER_HMAC_SECRET`, затем загрузите 4 секрета в Worker:

   ```bash
   npx wrangler secret put BOT_TOKEN
   npx wrangler secret put TELEGRAM_WEBHOOK_SECRET
   npx wrangler secret put TRACKER_API_KEY
   npx wrangler secret put TRACKER_HMAC_SECRET
   npx wrangler deploy
   ```

5. Проверьте доступность с российского VPS:

   ```bash
   WORKER_URL="https://gizmo-telegram-bot.<subdomain>.workers.dev" bash scripts/preflight_check.sh
   ```

6. Зарегистрируйте Telegram Webhook (с машины, где доступен `api.telegram.org`):

   ```bash
   python3 scripts/register_webhook.py
   ```

7. В админке Gizmo укажите `Worker URL`, `Username бота`, нажмите **Проверить Worker и бота** и включите интеграцию.

## Локальные тесты

```bash
npm run typecheck
npm test
python3 tests/test_receipts_sql.py
```
