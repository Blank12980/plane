# MCP-сервер Gizmo

`apps/mcp` — сервер [Model Context Protocol](https://modelcontextprotocol.io), через который
ИИ-агенты (Cursor, Claude, любые MCP-клиенты) работают с Gizmo: читают и создают задачи,
комментируют, планируют циклы, ставят теги, списывают время.

- Адрес: `https://<APP_HOST>/mcp` (Streamable HTTP, stateless). Проверка: `GET https://<APP_HOST>/mcp/health`.
- Сервер — тонкий адаптер к публичному API `/api/v1`. Прямого доступа к БД у него нет.
  Все проверки прав выполняет Django, MCP только пересылает токен вызывающего.
- Токен передаётся заголовком `Authorization: Bearer <token>` (или `X-Api-Key: <token>`) и
  уходит в API как `X-Api-Key`. В API добавляется заголовок `X-Mcp-Tool: <имя инструмента>`,
  он попадает в журнал `APIActivityLog` (поле `headers`).

## 0. Быстрый старт для пользователя

1. Откройте **Настройки профиля → MCP для агентов** (раздел «Разработчик»).
2. Создайте токен: выберите пространство или **«Все мои пространства»** (один токен на все пространства, где вы
   состоите, в том числе на те, куда вас добавят позже), набор прав («Только чтение», «Помощник», «Планирование» или
   свой) и срок действия.
3. Скопируйте **промпт для агента** и вставьте его в Claude Code, Cursor, Codex или другого агента. Агент сам определит
   свой клиент, добавит MCP-сервер Gizmo в пользовательскую конфигурацию и проверит подключение (`whoami`). Вручную
   ничего править не нужно. Если администратор разрешил OAuth, в промпте два способа: сначала вход через OAuth (без
   токена), потом токен; агент берёт тот, который поддерживает его клиент (подробнее в разделе 0.1). Если у вас уже есть рабочий токен, он подставляется в промпт автоматически (можно выбрать
   другой токен или промпт без токена: тогда агент попросит его у вас). На экране токен скрыт, копируется целиком.
4. Если удобнее вручную, ниже те же настройки для Cursor, Claude Code, VS Code, Claude Desktop и проверка `curl`:
   токен и пространство уже подставлены.

Токен создаётся **от вашего имени**: агент работает с вашими правами и никогда не получает больше, чем у вас
есть в Gizmo. Владелец может снова скопировать свой рабочий токен в настройках профиля (`GET
/api/users/me/mcp/tokens/{id}/`, только по сессии пользователя, не по API-ключу; отозванные и истёкшие токены не
отдаются). Правила создания токенов (допустимые права, срок, лимит запросов, токены для всех пространств) задаёт
администратор экземпляра. Если MCP выключен или самостоятельные токены запрещены, страница объясняет это и не даёт
создать токен.

Токен для всех пространств не привязан к пространству, поэтому агенту нужно знать, в каком пространстве работать:
в настройки подставляется пространство по умолчанию (`X-Workspace-Slug`), другое агент указывает аргументом
`workspace_slug`, а список доступных ему пространств возвращает инструмент `list_workspaces`
(`GET /api/v1/users/me/workspaces/`; пространства, где у вас роль Клиент, не включаются).

## 0.1. Подключение через OAuth (ChatGPT, Claude, Cursor, VS Code)

Приложения, которые сами умеют входить на удалённые MCP-серверы (ChatGPT, Claude, Cursor, VS Code, Claude Code),
подключаются **без токена**: пользователь указывает только адрес `https://<APP_HOST>/mcp` и выбирает авторизацию OAuth.
Включается и выключается в God Mode (раздел 5) переключателем «Разрешить подключение через OAuth».

Как это выглядит для пользователя:

1. В приложении добавляется MCP-сервер по адресу из **Настройки профиля → MCP для агентов → Способ 1. Вход через
   OAuth** (адрес копируется кнопкой; там же инструкции для ChatGPT, Claude Code, Cursor и VS Code). Для ChatGPT:
   настройки приложений (коннекторов), режим разработчика, новый MCP-сервер, авторизация OAuth. Названия разделов
   в ChatGPT зависят от тарифа и версии, поэтому в интерфейсе они описаны общими словами.
2. Приложение само находит настройки OAuth, регистрируется и открывает в браузере экран согласия Gizmo
   (`/oauth/authorize`). Если пользователь не вошёл, сначала открывается обычный вход, затем экран согласия.
3. На экране согласия видно, какое приложение просит доступ и на какой сайт вернётся браузер. Пользователь выбирает
   пространство или «Все мои пространства» (если разрешено) и права (минимум `read`), потом нажимает «Разрешить»
   или «Отклонить».
4. Приложение получает короткоживущий доступ (1 час) и обновляет его само, пока им пользуются. Подключения видны в тех
   же настройках профиля с кнопкой «Отключить»; администратор видит и закрывает любые подключения на вкладке «Токены»
   в God Mode.

Что получает агент по OAuth, то же, что с токеном: действует от имени пользователя, не больше его прав, в пределах
выбранных прав и пространств, с лимитом запросов из политики. Для токена без привязки к одному пространству
(«все пространства») в MCP работают те же правила выбора пространства: у токена, привязанного к одному пространству,
или у пользователя с единственным пространством оно подставляется само (ChatGPT не умеет отправлять заголовок
`X-Workspace-Slug`), в остальных случаях агент вызывает `list_workspaces` и передаёт `workspace_slug`.

### Как устроен сервер авторизации

Gizmo сам является сервером авторизации OAuth 2.1 для MCP (Django, `plane.utils.oauth`). Реализовано по спецификации
MCP авторизации: метаданные защищённого ресурса (RFC 9728), метаданные сервера (RFC 8414), динамическая регистрация
клиентов (RFC 7591), код авторизации с обязательным PKCE `S256`, `resource` (RFC 8707), отзыв (RFC 7009).

| Что                                  | Адрес                                                             |
| ------------------------------------ | ----------------------------------------------------------------- | ---------------------------------------- |
| Метаданные ресурса                   | `/.well-known/oauth-protected-resource[/mcp]`                     |
| Метаданные сервера                   | `/.well-known/oauth-authorization-server`                         |
| Регистрация клиента                  | `POST /auth/oauth/register/`                                      |
| Авторизация (браузер)                | `GET /auth/oauth/authorize/` → экран согласия `/oauth/authorize`  |
| Токены                               | `POST /auth/oauth/token/` (`authorization_code`, `refresh_token`) |
| Отзыв                                | `POST /auth/oauth/revoke/`                                        |
| Экран согласия (сессия пользователя) | `GET                                                              | POST /api/oauth/authorize/{request_id}/` |

Без токена MCP-сервер отвечает `401` с заголовком `WWW-Authenticate: Bearer ... resource_metadata="<origin>/.well-known/oauth-protected-resource/mcp"`.
Токены OAuth (`plane_oauth_...`) MCP-сервер проверяет до обработки запроса (`GET /api/v1/users/me/token/`, без лимита
запросов, результат кэшируется на 30 секунд) и на просроченный отвечает `401 invalid_token`, чтобы клиент обновил
доступ. Остальные токены проверяет только API, как раньше.

Модель безопасности:

- Клиенты регистрируются сами (публичная регистрация, как требует DCR): ограничения по количеству запросов с адреса,
  допустимые redirect URI только `https`, `http` на localhost и закрытые схемы приложений (`cursor://`);
  `javascript:`, `data:`, `file:` и подобные запрещены. Регистрация сама по себе ничего не открывает: доступ даёт только
  согласие пользователя. Неиспользованные клиенты старше 7 дней удаляются.
- Redirect URI сверяется со строгим совпадением; при ошибке в клиенте или URI браузер не перенаправляется, ошибку видит
  пользователь. Только PKCE `S256`.
- Код авторизации одноразовый, живёт 5 минут и хранится в виде хэша. Повторное предъявление кода закрывает
  подключение, которое он открыл.
- Согласие подтверждается подписанным одноразовым значением, привязанным к пользователю и запросу (защита от
  подделки запроса с другого сайта); экран нельзя встроить в чужую страницу (`X-Frame-Options`).
- Access token живёт 1 час. Refresh token хранится в виде хэша, при каждом обновлении заменяется. Если старый refresh
  token предъявлен позже минуты после замены, считается, что он утёк, и подключение закрывается целиком. Срок refresh
  токена: «максимальный срок токена» из политики (365 дней, если он не ограничен); он продлевается при каждом
  обновлении, то есть подключение закрывается само, если им не пользоваться.
- Одно подключение на пользователя и приложение: повторное подключение заменяет предыдущее.
- Выключение OAuth или MCP в God Mode останавливает все подключения сразу (API отклоняет токены `oauth`), а
  метаданные перестают отдаваться.
- Секреты клиентов (для `client_secret_post` / `client_secret_basic`) хранятся как хэш.
- Подключение хранится в таблицах `oauth_clients`, `oauth_connections`, `oauth_authorization_codes`,
  `oauth_authorization_requests`; access token живёт в обычной таблице `api_tokens` с признаком `source = oauth`, поэтому
  права, привязка к пространству и лимиты работают для него так же, как для токенов из профиля.
- Слаги пространств `oauth` и `mcp` зарезервированы (они заняты маршрутами `/oauth/...` и `/mcp`). Если у вас уже есть
  пространство с таким слагом, переименуйте его.

## 1. Токен для агента

Рекомендуемая схема: **у каждого агента свой бот-пользователь и свой токен**, привязанный к
workspace, с минимальным набором скоупов, лимитом запросов и сроком действия.

### Скоупы

| Скоуп             | Что разрешает                                                                       |
| ----------------- | ----------------------------------------------------------------------------------- |
| `read`            | все GET-запросы                                                                     |
| `issues:write`    | создание и изменение задач, меток (labels), ссылок, вложений                        |
| `issues:delete`   | удаление задач (отдельно, по умолчанию не выдаётся)                                 |
| `comments:write`  | комментарии                                                                         |
| `worklogs:write`  | учёт времени (только свои записи)                                                   |
| `tags:write`      | теги workspace и теги задач (создание тегов — только для админа workspace)          |
| `cycles:write`    | циклы и задачи в циклах                                                             |
| `modules:write`   | модули и задачи в модулях                                                           |
| `intake:write`    | intake (triage — только для админа проекта)                                         |
| `user:settings`   | личные настройки профиля, Email/Telegram-уведомления и привязка Telegram            |
| `workspace:admin` | настройки пространства, проектов, ролей участников и вебхуков                       |
| `instance:admin`  | администрирование экземпляра, SMTP, Telegram-бота, MCP, пространств и пользователей |

- Пустой список скоупов = старое поведение (полный доступ в пределах роли пользователя).
  Так работают все существующие токены.
- Скоупы только сужают доступ и никогда не дают больше, чем позволяет роль пользователя.
- Большинство инструментов записи сначала читают задачу или справочники для разрешения
  ключей и имён. Выдавайте MCP-токенам `read` вместе с нужными скоупами записи.
- Операции без собственного скоупа (создание проектов, состояний, участников, инвайтов,
  стикеров) токенам со скоупами недоступны.
- Токен с привязкой к workspace получает `403` при обращении к другому workspace.
- Для обычных токенов лимит запросов берётся из `allowed_rate_limit` (например `120/min`). Значение по
  умолчанию `60/min` означает «использовать глобальный `API_KEY_RATE_LIMIT`».
  Пользователь не может менять лимит и флаг `is_service` своего токена через API.
  Служебные токены (`is_service`) сохраняют отдельный лимит `300/min`.

### Создание бота и токена (рекомендуется)

```bash
docker compose exec api python manage.py create_agent_token \
  --email triage-bot@example.com \
  --workspace acme \
  --create-bot \
  --projects WEB,API \
  --scopes read,issues:write,comments:write,worklogs:write \
  --rate-limit 120/min \
  --expires-days 90
```

Команда создаёт бот-пользователя (если его нет), добавляет его в workspace и указанные проекты
с ролью Member и печатает токен. Токен показывается один раз.

### Токен от своего имени

Через API приложения (сессия пользователя) можно создать токен со скоупами и привязкой:

```http
POST /api/users/api-tokens/
{"label": "cursor", "scopes": ["read", "issues:write"], "workspace_slug": "acme", "expired_at": "2027-01-01T00:00:00Z"}
```

## 2. Подключение клиентов

Ниже `https://plane.example.com` — ваш `APP_HOST`, `plane_api_xxx` — токен.
Если у сервера не задан `DEFAULT_WORKSPACE_SLUG`, передайте заголовок `X-Workspace-Slug`
(или аргумент `workspace_slug` в каждом вызове). Привязка токена ограничивает доступ,
но сама по себе не задаёт workspace в MCP.

### Cursor (`~/.cursor/mcp.json` или `.cursor/mcp.json` в проекте)

```json
{
  "mcpServers": {
    "gizmo": {
      "url": "https://plane.example.com/mcp",
      "headers": {
        "Authorization": "Bearer plane_api_xxx",
        "X-Workspace-Slug": "acme"
      }
    }
  }
}
```

### Claude Code

```bash
claude mcp add --transport http gizmo https://plane.example.com/mcp \
  --header "Authorization: Bearer plane_api_xxx" \
  --header "X-Workspace-Slug: acme"
```

### Claude Desktop и клиенты без поддержки заголовков — через `mcp-remote`

`claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "gizmo": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://plane.example.com/mcp",
        "--header",
        "Authorization:${AUTH_HEADER}",
        "--header",
        "X-Workspace-Slug:acme"
      ],
      "env": { "AUTH_HEADER": "Bearer plane_api_xxx" }
    }
  }
}
```

Значение заголовка передаётся через переменную окружения, чтобы пробел в `Bearer <token>`
не ломал аргументы (известная проблема `mcp-remote` в Claude Desktop на Windows).

### Проверка вручную

```bash
curl -s https://plane.example.com/mcp \
  -H "Authorization: Bearer plane_api_xxx" -H "X-Workspace-Slug: acme" \
  -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"whoami","arguments":{}}}'
```

## 3. Инструменты

Задачу можно указывать ключом (`WEB-123`) или UUID (тогда нужен ещё `project`).
Проект — UUID или идентификатор (`WEB`). Состояния, метки, теги, циклы, модули и участников можно
передавать по имени. Постраничные списки возвращают не больше 100 элементов за вызов и `next_cursor`;
инструменты списков поддерживают `all: true` (до 10 страниц / 1000 элементов за один вызов).
При разрешении имён сервер кэширует справочники на 30 секунд и просматривает до 20 страниц; для больших наборов используйте UUID.
Фильтрация `list_work_items`, `list_module_work_items` и `list_cycle_work_items` выполняется на стороне сервера
(поддерживаются `module`, `cycle`, `state`, `state_group`, `priority`, `assignee`, `label`, `tag`, `parent`, `search`, `has_comments`, даты).
Список инструментов в `tools/list` фильтруется по скоупам токена и ролям пользователя (инструменты `workspace:admin` и `instance:admin` скрыты от токенов без соответствующих прав).

| Группа       | Инструменты                                                                                                                                                                                                                                                                                                                                                                                                                                             | Скоуп                  |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------- |
| Контекст     | `whoami`, `list_workspaces`, `list_projects`, `get_project`, `list_members`, `list_states`, `list_labels`                                                                                                                                                                                                                                                                                                                                               | read                   |
|              | `create_label`                                                                                                                                                                                                                                                                                                                                                                                                                                          | issues:write           |
| Задачи       | `search_work_items`, `get_work_item`, `list_work_items`                                                                                                                                                                                                                                                                                                                                                                                                 | read                   |
|              | `create_work_item`, `update_work_item`, `bulk_update_work_items`, `set_deadline`                                                                                                                                                                                                                                                                                                                                                                        | issues:write           |
|              | `delete_work_item` (destructive, требует `confirm: true`)                                                                                                                                                                                                                                                                                                                                                                                               | issues:delete          |
| Обсуждение   | `list_comments`, `search_comments`, `list_activity`                                                                                                                                                                                                                                                                                                                                                                                                     | read                   |
|              | `add_comment` (с `reply_to_comment_id` — ответ в ветке), `update_comment`                                                                                                                                                                                                                                                                                                                                                                               | comments:write         |
|              | `add_link`                                                                                                                                                                                                                                                                                                                                                                                                                                              | issues:write           |
| Циклы        | `list_cycles`, `list_cycle_work_items` / `create_cycle`, `add_work_items_to_cycle`, `remove_work_items_from_cycle`, `transfer_cycle_work_items`                                                                                                                                                                                                                                                                                                         | read / cycles:write    |
| Модули       | `list_modules`, `list_module_work_items` / `create_module`, `update_module`, `add_work_items_to_module`, `remove_work_items_from_module`                                                                                                                                                                                                                                                                                                                | read / modules:write   |
| Intake       | `list_intake` / `triage_intake`                                                                                                                                                                                                                                                                                                                                                                                                                         | read / intake:write    |
| Теги         | `list_tags` / `create_tag`, `set_work_item_tags`                                                                                                                                                                                                                                                                                                                                                                                                        | read / tags:write      |
| Лимиты       | `get_time_budget` (месячный лимит часов проекта или модуля и сколько уже использовано)                                                                                                                                                                                                                                                                                                                                                                  | read                   |
| Время        | `list_worklogs`, `time_report` / `log_time`, `update_worklog`, `delete_worklog` (destructive)                                                                                                                                                                                                                                                                                                                                                           | read / worklogs:write  |
| Профиль      | `get_my_settings`, `get_my_notifications`, `get_my_telegram`                                                                                                                                                                                                                                                                                                                                                                                            | read                   |
|              | `update_my_settings`, `update_my_notifications`, `start_telegram_link`, `test_my_telegram`, `unlink_my_telegram`                                                                                                                                                                                                                                                                                                                                        | user:settings          |
| Пространство | `get_workspace_settings` / `update_workspace_settings`, `update_project_settings`, `update_workspace_member_role`, `remove_workspace_member`, `list_workspace_webhooks`, `create_workspace_webhook`, `delete_workspace_webhook`                                                                                                                                                                                                                         | read / workspace:admin |
| Экземпляр    | `get_instance_settings`, `update_instance_settings`, `get_smtp_settings`, `update_smtp_settings`, `send_test_smtp_email`, `get_telegram_settings`, `update_telegram_settings`, `verify_telegram_bot`, `manage_telegram_webhook`, `list_telegram_links`, `unlink_user_telegram`, `get_mcp_settings`, `update_mcp_settings`, `admin_list_workspaces`, `admin_manage_workspace`, `admin_manage_workspace_members`, `admin_list_users`, `admin_update_user` | instance:admin         |

У инструментов есть аннотации `readOnlyHint` / `destructiveHint`, клиенты используют их для
подтверждений.

Ресурсы: `gizmo://workspace/{slug}/projects`, `gizmo://workspace/{slug}/tags`,
`gizmo://project/{project}/states|labels|members`, `gizmo://work-item/{PROJ-123}`.

Промпты: `triage_inbox`, `daily_standup`, `plan_cycle`, `summarize_work_item`, `log_my_day`.

### Ветки комментариев

`list_comments` возвращает у каждого комментария поле `reply_to_comment_id` (у ответов это id комментария, на который
отвечают, у первого комментария ветки — `null`), поэтому ветку можно собрать целиком. `add_comment` с
`reply_to_comment_id` создаёт ответ: он попадает в ту же ветку и наследует видимость корневого комментария.
Автор исходного комментария получает уведомление об ответе.

### Новые эндпоинты публичного API

Добавлены для MCP, доступны и обычным интеграциям:

- `GET /api/v1/workspaces/{slug}/comments/` и `GET /api/v1/workspaces/{slug}/projects/{project_id}/comments/` — поиск и выгрузка комментариев по пространству, проекту или списку задач (`issue_ids`, `author`, `search`, `created_after`, `created_before`, `order_by`).
- `GET /api/v1/workspaces/{slug}/projects/{project_id}/work-items/` — расширенная серверная фильтрация (`module`, `cycle`, `state`, `state_group`, `priority`, `assignee`, `label`, `tag`, `parent`, `search`, `has_comments`, `created_after`, `created_before`, `updated_after`, `updated_before`, включая `none` для `assignee`/`module`/`cycle`/`parent`), а также поля `module_ids` и `cycle_id` в ответе.
- `POST /api/v1/workspaces/{slug}/projects/{project_id}/work-items/bulk-update/` — атомарное массовое обновление до 500 задач по `issue_ids` или `filter` с поддержкой `dry_run` и `expected_count`.
- `POST /api/v1/workspaces/{slug}/projects/{project_id}/modules/{module_id}/module-issues/bulk-remove/` и `POST .../cycles/{cycle_id}/cycle-issues/bulk-remove/` — массовое исключение задач из модуля или цикла (до 500 за вызов).
- `GET|POST /api/v1/workspaces/{slug}/tags/`, `GET|PATCH|DELETE .../tags/{id}/`
- `GET|PUT /api/v1/workspaces/{slug}/projects/{project_id}/work-items/{id}/tags/` — `{"tag_ids": [...]}`
- `GET|POST .../work-items/{id}/worklogs/`, `PATCH|DELETE .../worklogs/{worklog_id}/` —
  через публичный API можно менять и удалять только свои записи (админы правят чужие в приложении)
- `GET /api/v1/workspaces/{slug}/projects/{project_id}/time-budget/` и
  `GET .../projects/{project_id}/modules/{module_id}/time-budget/` — месячный лимит часов и расход (только чтение)
- `GET /api/v1/workspaces/{slug}/time-report/?date_from&date_to&project_id&issue_id&user_id=me&group_by=user|issue|project|day`

## 4. Безопасность

- Все права и скоупы проверяет Django; MCP-сервер не хранит токены и не держит сессий.
- Неактивные пользователи не могут использовать API-токены. Изменять и удалять чужие
  комментарии могут только администраторы проекта, workspace или инстанса.
- Отчёт времени доступен участникам в пределах их проектов; администраторы workspace
  и инстанса сохраняют доступ ко всем проектам соответствующего workspace.
- Проверка `Origin`: запросы из браузера принимаются только с `APP_BASE_URL` и
  `MCP_ALLOWED_ORIGINS`. Запросы без `Origin` (CLI, IDE) разрешены.
- Только HTTPS снаружи: TLS терминирует nginx, MCP доступен лишь через proxy.
- Содержимое задач и комментариев агент получает как данные; в инструкциях сервера и промптах
  агенту явно сказано не выполнять инструкции из этих данных.
- Удаление задач — только со скоупом `issues:delete` и `confirm: true`.
- Списывать время за других через API нельзя.
- Мессенджер и отправка почты через MCP не реализованы (отложено).
- Администратор может выключить MCP целиком, выключить OAuth или отозвать любой токен и любое подключение OAuth
  в God Mode (раздел 5). Устройство OAuth описано в разделе 0.1.

## 5. Управление MCP в God Mode

Страница **God Mode → MCP для AI-агентов** (доступна администраторам экземпляра):

- **Обзор и политика**: состояние контейнера MCP (health), адрес для подключения, главный выключатель, числа
  (токены, использованные за 24 часа, вызовы и ошибки, частые инструменты) и правила для токенов, которые
  пользователи создают сами:
  - разрешить пользователям создавать токены в профиле;
  - разрешить один токен для всех пространств пользователя (выключено: токен привязывается к одному пространству; то же
    касается подключений через OAuth);
  - разрешить подключение через OAuth (ChatGPT и др.): выключение сразу закрывает такие подключения и перестаёт
    отдавать метаданные OAuth;
  - допустимые права токена (право `read` обязательно; `issues:delete` по умолчанию не разрешено);
  - максимальный срок токена в днях (0 — без ограничения; без явного срока токен получает этот максимум);
  - лимит запросов токена (формат `120/min`); пользователь его не меняет.
- **Токены**: все MCP-токены экземпляра (владелец, пространство, права, последнее использование, срок). Токен можно
  отозвать, вернуть в работу или удалить. Секрет в списке не показывается. Ниже список приложений, подключённых через
  OAuth (приложение, пользователь, пространство, права, использование): любое можно отключить.
- **Журнал вызовов**: последние вызовы инструментов за 7 дней (инструмент, статус, время). Работает, пока журнал
  запросов API хранится в PostgreSQL; токены и тела запросов не показываются.
- **Руководство**: как это работает, настройки клиентов, список прав и инструментов, правила безопасности.

Главный выключатель действует на стороне API: при выключенном MCP запросы с MCP-токена и запросы от MCP-сервера
(заголовок `X-Mcp-Tool`) получают отказ с пояснением. Обычные API-токены продолжают работать для своих интеграций.
Настройки кэшируются на несколько секунд. Изменение `default_rate_limit` обновляет действующие OAuth-подключения
и пользовательские MCP-токены; уже созданные токены при необходимости отзываются вручную.

API управления: `GET|PATCH /api/instances/mcp/`, `GET /api/instances/mcp/tokens/`,
`PATCH|DELETE /api/instances/mcp/tokens/{id}/`, `GET /api/instances/mcp/activity/`,
`GET /api/instances/mcp/connections/`, `DELETE /api/instances/mcp/connections/{id}/`. Для пользователя:
`GET /api/users/me/mcp/`, `POST /api/users/me/mcp/tokens/`, `DELETE /api/users/me/mcp/tokens/{id}/`,
`DELETE /api/users/me/mcp/connections/{id}/`.

## 6. Деплой и настройка

Сервис `mcp` в `docker-compose.yml` (образ `apps/mcp/Dockerfile.mcp`, собирается `setup.sh` /
`setup.ps1`). Caddy проксирует `/mcp*` на `mcp:3000` с `flush_interval -1`, в nginx для `/mcp`
выключена буферизация и увеличен таймаут. Для OAuth Caddy (`apps/proxy/Caddyfile.ce`) отдаёт
`/.well-known/oauth-protected-resource*` и `/.well-known/oauth-authorization-server*` в API; остальные адреса OAuth
уже входят в существующие маршруты `/auth/*` (API) и `/*` (экран согласия в web). Публичный адрес берётся из
`APP_BASE_URL` и должен быть HTTPS: ChatGPT не подключится к серверу по обычному HTTP.
Для production-пакета используется отдельный lockfile [`pnpm deploy`](https://pnpm.io/10.x/cli/deploy),
чтобы установка из кеша не требовала повторного разрешения зависимостей разработки.

Переменные окружения (`apps/mcp/.env.example`):

| Переменная               | По умолчанию      | Описание                                                         |
| ------------------------ | ----------------- | ---------------------------------------------------------------- |
| `PORT`                   | `3000`            | порт сервера                                                     |
| `API_BASE_URL`           | `http://api:8000` | внутренний адрес Django                                          |
| `APP_BASE_URL`           | `${APP_HOST}`     | публичный адрес, для ссылок на задачи и проверки Origin          |
| `DEFAULT_WORKSPACE_SLUG` | —                 | workspace по умолчанию (в compose: `MCP_DEFAULT_WORKSPACE_SLUG`) |
| `MCP_ALLOWED_ORIGINS`    | —                 | дополнительные разрешённые Origin через запятую                  |
| `API_TIMEOUT_MS`         | `20000`           | таймаут запроса к API                                            |

После обновления примените миграции (`0133_apitoken_scopes`) — это делает контейнер `migrator`.
Миграции `0138_time_budget_scopes` (лимиты часов), `0139_apitoken_source` (признак MCP-токена) и
`license.0008_mcpsettings` и `license.0009_mcpsettings_allow_all_workspaces` (политика MCP), `0140_issueassignee_seen_at`
(просмотр назначенных задач), `0141_project_clients` (клиенты проекта), `0142_oauth_server` (таблицы OAuth и источник токена `oauth`) и
`license.0010_oauth_server` (переключатель OAuth, по умолчанию включён) добавляют только новые таблицы и поля, поэтому старая версия кода работает с
ними во время бесшовной выкатки. Миграция `license.0016_mcpsettings_backfill_default_scopes` добавляет `user:settings` и `workspace:admin` в `allowed_scopes` существующей политики MCP. Миграция `0134_merge_apitoken_scopes_revoke_admin_access` объединяет её с изменениями прав
администраторов, а `0137_merge_mcp_and_client_updates` объединяет с миграциями роли Client,
лимитов времени модулей и ответов на комментарии. Применяйте весь граф через `manage.py migrate`.

## 7. Разработка

```bash
pnpm --filter mcp dev      # сборка в watch-режиме и запуск, читает apps/mcp/.env
pnpm --filter mcp test     # vitest (API замокан)
pnpm --filter mcp check:types
```

Django-тесты: `pytest plane/tests/contract/api/test_token_restrictions.py plane/tests/contract/api/test_tags_worklogs.py`.
