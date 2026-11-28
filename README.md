# CRM

Корпоративная CRM-система с модулем управления заказами (Канбан и список), админ-панелью руководителя, чатом реального времени (WebSocket) и внешним REST API для интеграции с внешними системами.

---

## О проекте и стек

- **Backend:** FastAPI, SQLAlchemy, Pydantic, WebSockets (`ws://` / `wss://`)
- **База данных:** PostgreSQL 16 (драйвер `psycopg[binary]`)
- **Frontend:** Jinja2, Tailwind CSS
- **Инфраструктура:** Docker, Docker Compose

**Основные модули:**
- **Заказы (`orders.py`)** — канбан-доска и табличный список, статусы, склады, этапы оплаты, история изменений (`order_history`), автоматический расчёт дедлайнов и просрочек, а также External API (`/api/v1/external/...`).
- **Чаты (`chat/`)** — личные и групповые (включая межкорпоративные) чаты в реальном времени по WebSocket, загрузка вложений в `/uploads`.
- **Админ-панель (`admin.py`)** — сводная статистика по заказам, управление складами, просмотр списка пользователей и их организаций (доступно для роли `owner`).

---

## Быстрый запуск локально

### 1. Клонирование и установка зависимостей
```bash
git clone <repository-url>
cd CRM
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Настройка переменных окружения
Скопируйте шаблон `.env.example` в `.env` и укажите свои значения:
```bash
cp .env.example .env
```
Загрузите переменные в текущую сессию терминала (или передайте их через среду запуска):
```bash
set -a
source .env
set +a
```

### 3. Подготовка базы данных
Выполните базовые SQL-скрипты из каталога `sql/` в указанном порядке:
```bash
psql -U <user> -d <database> -f sql/auth_users.sql
psql -U <user> -d <database> -f sql/chat_migration.sql
psql -U <user> -d <database> -f sql/chat_v2_migration.sql
# Опционально — тестовые организации и привязки:
psql -U <user> -d <database> -f sql/seed_test_orgs.sql
```
> Примечание: при старте приложения (`main.py`) автоматически выполняются `Base.metadata.create_all()` и миграция `sql/orders_v2_migration.sql` (добавляет поля `assignee_id`, `shipped_at`, `payment_trigger_status` в `orders` и таблицу `order_history`), а также создаются базовые склады, если таблица `warehouses` пуста.

### 4. Запуск сервера
```bash
uvicorn main:app --reload
```
Приложение будет доступно по адресу `http://127.0.0.1:8000`, интерактивная документация Swagger UI — `http://127.0.0.1:8000/docs`.

---

## Переменные окружения

| Название | Обязательность | Описание |
| --- | --- | --- |
| `DATABASE_URL` | Обязательна для прода | Строка подключения к PostgreSQL для SQLAlchemy (например, `postgresql+psycopg://user:password@host:5432/crm_db`). По умолчанию в коде: `postgresql://postgres:postgres@localhost:5432/crm_db`. |
| `CRM_API_KEY` | Обязательна для прода | Секретный ключ для доступа к External API через заголовок `X-API-Key`. По умолчанию в коде: `dev-crm-api-key`. |
| `PORT` | Необязательна | Порт запуска Uvicorn внутри Docker-контейнера (`Dockerfile`). По умолчанию: `8000`. |

---

## Структура проекта

```text
CRM/
├── main.py                 # Точка входа FastAPI, роутеры, /login, /logout, статика /uploads, авто-миграции на старте
├── database.py             # Подключение к PostgreSQL, engine, SessionLocal, get_db()
├── models.py               # SQLAlchemy-модели (пользователи, организации, чаты, заказы, склады, оплаты)
├── orders.py               # Внутреннее API заказов, логика сроков оплаты, ролевая фильтрация и External API
├── admin.py                # Админ-панель руководителя (/admin, /api/admin/*)
├── chat/
│   ├── router.py           # HTTP и WebSocket-маршруты чатов
│   ├── ws.py               # Менеджер активных WebSocket-подключений
│   └── uploads.py          # Загрузка и сохранение вложений чата
├── sql/
│   ├── auth_users.sql      # Схема пользователей, ролей и организаций (основа для слияния с продовой БД)
│   ├── chat_migration.sql  # Базовая таблица сообщений
│   ├── chat_v2_migration.sql    # Таблицы групповых чатов, участников, контактов и вложений
│   ├── orders_v2_migration.sql  # Расширение orders (assignee_id, shipped_at, payment_trigger_status) и order_history
│   └── seed_test_orgs.sql  # Тестовые организации и права доступа
├── templates/              # HTML-шаблоны Jinja2 (app.html, login.html, chat.html, orders.html, admin.html)
├── uploads/                # Локальное хранилище загруженных файлов (в .gitignore)
├── requirements.txt        # Python-зависимости
├── Dockerfile              # Сборка образа приложения
├── docker-compose.yml      # Локальный стенд (PostgreSQL 16 + FastAPI)
└── .env.example            # Шаблон переменных окружения
```

---

## Структура БД (для интеграции)

При слиянии с основной продовой БД ключевыми являются таблицы пользователей/организаций (из `auth_users.sql`) и таблицы модуля заказов.

### Пользователи и организации (общие с продовой БД)
- **`users`** (`id` `VARCHAR(36)` PK, `login`, `password_hash`, `display_name`, `role`, `active`, `archived`, `role_id` -> `access_roles.id`) — учётные записи сотрудников и руководителей.
- **`access_roles`** (`id` `VARCHAR(36)` PK, `name`, `permissions`, `scope`, `revision`) — справочник ролей доступа.
- **`organizations`** (`id` `VARCHAR(36)` PK, `inn`, `name`, `state`) — компании/контрагенты.
- **`organization_grants`** (`organization_id` -> `organizations.id`, `user_id` -> `users.id`, `active`) — связь пользователей с организациями.

### Модуль заказов
- **`warehouses`** (`id` PK, `name`, `address`) — склады отгрузки.
- **`orders`** (`id` PK, `order_number` UNIQUE, `client_name`, `client_inn`, `warehouse_id` -> `warehouses.id`, `manager_id`, `assignee_id`, `status`, `total_amount`, `payment_type`, `payment_term_days`, `payment_term_type`, `payment_trigger_status`, `shipped_at`, `delivered_at`, `created_at`):
  - `assignee_id` (`VARCHAR(36)`) — ID ответственного менеджера (логически ссылается на `users.id`, используется индекс `idx_orders_assignee_id`).
  - `warehouse_id` — внешний ключ на `warehouses.id`.
- **`order_items`** (`id` PK, `order_id` -> `orders.id` `ON DELETE CASCADE`, `name`, `quantity`, `unit_price`) — товарные позиции заказа.
- **`order_payments`** (`id` PK, `order_id` -> `orders.id` `ON DELETE CASCADE`, `amount`, `stage`, `paid_at`, `comment`) — зафиксированные оплаты по заказу.
- **`order_history`** (`id` PK, `order_id` -> `orders.id` `ON DELETE CASCADE`, `user_id`, `action`, `details`, `created_at`) — аудит действий по заказу (создание, смена статуса, оплаты, назначение).

### Модуль чатов
- **`chats`** (`id` PK, `type`, `name`, `created_by` -> `users.id`, `created_at`) — личные и групповые чаты.
- **`chat_members`** (`chat_id` -> `chats.id`, `user_id` -> `users.id`, `is_pinned`, `joined_at`) — участники чатов.
- **`chat_contacts`** (`user_id` -> `users.id`, `contact_user_id` -> `users.id`, `created_at`) — адресная книга контактов.
- **`messages`** (`id` PK, `chat_id` -> `chats.id`, `sender_id` -> `users.id`, `receiver_id` -> `users.id`, `text`, `created_at`) — сообщения.
- **`message_attachments`** (`id` PK, `message_id` -> `messages.id`, `file_name`, `file_url`, `mime_type`, `file_size`, `created_at`) — вложения к сообщениям.

---

## Внешнее API (External API)

- **Авторизация:** через HTTP-заголовок `X-API-Key: <CRM_API_KEY>`.
- **Интерактивная документация:** `/docs` (раздел `External API` в Swagger UI).

### Доступные эндпоинты

| Метод и путь | Описание |
| --- | --- |
| `POST /api/v1/external/orders` | Создание нового заказа из внешней системы (возвращает `id`, `order_number`, `status`, `assignee_id`, `total_amount`). |
| `GET /api/v1/external/orders/{order_number}` | Получение актуального статуса заказа, оплат и рассчитанного дедлайна оплаты по номеру заказа. |
| `GET /api/v1/external/managers` | Получение списка активных сотрудников (`id`, `name`, `email`, `role`) для подстановки в `assignee_id`. |

### Пример запроса (`curl`)
```bash
curl -X POST "http://127.0.0.1:8000/api/v1/external/orders" \
  -H "Content-Type: application/json" \
  -H "X-API-Key: change-me-to-a-secure-random-key" \
  -d '{
    "client_name": "ООО Ромашка",
    "warehouse_id": 1,
    "assignee_id": "9a7a4d8d-db92-4def-b77f-88923c654044",
    "payment_type": "postpay",
    "payment_term_days": 14,
    "payment_term_type": "working",
    "payment_trigger_status": "delivered",
    "items": [
      {"name": "Фильтр масляный", "quantity": 10, "unit_price": 1250.0}
    ]
  }'
```

### Пример запроса (`Python`)
```python
import requests

url = "http://127.0.0.1:8000/api/v1/external/orders/ORD-0042"
headers = {"X-API-Key": "change-me-to-a-secure-random-key"}

response = requests.get(url, headers=headers, timeout=10)
response.raise_for_status()
print(response.json())
```

---

## Ролевая модель и логика таймера

### Ролевая модель
- **Руководитель** (значения `users.role` в нижнем регистре: `owner`, `admin`, `director`, `head`, `руководитель`): видит все заказы в системе и может переназначать ответственных. Доступ к админ-панели (`/admin` и `/api/admin/*`) открыт только для роли `owner`.
- **Менеджер** (остальные роли): видит только заказы, где `orders.assignee_id == current_user.id` (или `orders.manager_id == current_user.id`, если `assignee_id` ещё не задан).

### Логика таймера оплаты
- Для заказа задаются срок оплаты (`payment_term_days`), тип дней (`payment_term_type`: `working` — рабочие дни пн–пт, или `calendar` — календарные дни) и триггер запуска отсчёта (`payment_trigger_status`):
  - `shipped` («Отправлен») — отсчёт начинается от даты `shipped_at`;
  - `delivered` («Доставлен», по умолчанию) — отсчёт начинается от даты `delivered_at`.
- Пока заказ не перешёл в статус-триггер или `payment_term_days <= 0`, дедлайн не рассчитывается (`payment_due_date = null`).
- После наступления триггера вычисляются `payment_due_date`, остаток дней `days_left` и флаг просрочки `is_overdue` (`true`, если `days_left < 0` и заказ не оплачен полностью).
