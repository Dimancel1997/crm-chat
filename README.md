# CRM

Корпоративный и межкорпоративный чат реального времени и система управления заказами на базе `auth_users.sql`.

## Стек
- **Backend:** FastAPI, WebSockets (`ws://` / `wss://`), SQLAlchemy
- **БД:** PostgreSQL 16
- **Frontend:** Jinja2, Tailwind CSS
- **Инфраструктура:** Docker / Docker Compose

## Структура проекта
- `main.py` — точка входа FastAPI, подключение роутеров, статика `/uploads` и инициализация БД
- `database.py`, `models.py` — подключение к PostgreSQL и модели SQLAlchemy
- `chat/` — пакет модуля чатов:
  - `ws.py` — WebSocket-менеджер и обработка подключений
  - `uploads.py` — загрузка и сохранение вложений
  - `router.py` — HTTP и WebSocket-маршруты чатов
- `orders.py` — модуль управления заказами
- `sql/` — SQL-скрипты и миграции (`auth_users.sql`, `chat_migration.sql`, `chat_v2_migration.sql`, `seed_test_orgs.sql`)
- `templates/` — HTML-шаблоны (`login.html`, `chat.html`, `orders.html`)
- `uploads/` — директория загруженных файлов

## Модули

### Чаты
- Обмен сообщениями в реальном времени по WebSocket (поддержка нескольких вкладок, статус «Онлайн», авто-переподключение).
- Личные и групповые чаты (включая межкорпоративные) с управлением правами участников и закреплением чатов.
- Загрузка изображений (с превью) и документов в `/uploads`.
- Адаптивный мобильный интерфейс, поиск сотрудников и контактов, отображение компании пользователя.

### Заказы
- Два режима отображения: **Канбан** и **Список**.
- Изменение статусов перетаскиванием карточек (**Drag & Drop**).
- Архив оплаченных заказов.
- Работа со складами, автоматический расчёт сроков и этапов оплаты.

## Подготовка БД
Выполните SQL-скрипты из папки `sql/` строго в следующем порядке:
1. `sql/auth_users.sql` — основная БД (не изменяется).
2. `sql/chat_migration.sql` — базовая таблица сообщений.
3. `sql/chat_v2_migration.sql` — чаты, участники, контакты и вложения.
4. `sql/seed_test_orgs.sql` — опционально, добавляет тестовые компании и привязки пользователей.

```bash
psql -U <user> -d <database> < sql/auth_users.sql
psql -U <user> -d <database> < sql/chat_migration.sql
psql -U <user> -d <database> < sql/chat_v2_migration.sql
psql -U <user> -d <database> < sql/seed_test_orgs.sql
```

## Запуск

### Docker Compose
```bash
docker compose up --build
```

### Локально
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<database>"
uvicorn main:app --reload
```

Приложение будет доступно по адресу `http://127.0.0.1:8000`.

## Тестовые аккаунты
- `admin` / `123`
- `test.manager` / `123`
