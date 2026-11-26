# CRM Chat (FastAPI + WebSockets + PostgreSQL)

Внутренний корпоративный чат реального времени, адаптированный под существующую структуру базы данных (`auth_users.sql`).

## Основной функционал
- Мгновенный обмен сообщениями через WebSockets без перезагрузки страницы
- Поддержка нескольких открытых вкладок от одного аккаунта
- Статус «Онлайн» в реальном времени и автоматическое переподключение сокета
- Хранение истории сообщений в PostgreSQL (таблица `public.messages` со связью по UUID `users.id`)
- Отображение времени сообщений по локальному часовому поясу пользователя

## Интеграция в существующую БД
Существующие таблицы из `auth_users.sql` не изменяются. Для создания таблицы сообщений и индекса используется отдельный SQL-скрипт миграции:

```bash
psql -U <user> -d <database> < chat_migration.sql
```

---

## Вариант 1: Запуск через Docker Compose (рекомендуется)

Поднимает контейнер PostgreSQL, автоматически накатывает `auth_users.sql` и `chat_migration.sql`, после чего запускает FastAPI-приложение:

```bash
docker compose up --build
```

Приложение будет доступно по адресу: `http://127.0.0.1:8000`

Полезные команды:
- Остановить контейнеры: `docker compose down`
- Остановить и полностью сбросить базу данных: `docker compose down -v`

---

## Вариант 2: Локальный запуск (без Docker для приложения)

### 1. Подготовка базы данных
Поднимите PostgreSQL (локально или в Docker) и примените дамп вместе со скриптом миграции:

```bash
# Если PostgreSQL запускается через Docker:
docker run --name crm_postgres \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=postgres \
  -e POSTGRES_DB=crm_db \
  -p 5432:5432 \
  -d postgres:16

docker exec -i crm_postgres psql -U postgres -d crm_db < auth_users.sql
docker exec -i crm_postgres psql -U postgres -d crm_db < chat_migration.sql
```

*(Если используется уже установленный локальный PostgreSQL, просто создайте БД `crm_db` и выполните `psql -U <user> -d crm_db < auth_users.sql` и `psql -U <user> -d crm_db < chat_migration.sql`.)*

### 2. Установка зависимостей
```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 3. Переменные окружения (при необходимости)
По умолчанию приложение подключается к `postgresql+psycopg://postgres:postgres@localhost:5432/crm_db`. При других параметрах задайте переменную окружения:

```bash
export DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<database>"
```

### 4. Запуск сервера
```bash
uvicorn main:app --reload
```

Приложение будет доступно по адресу: `http://127.0.0.1:8000`

---

## Тестовые аккаунты
Для пользователей из `auth_users.sql` с заглушкой `password_hash = 'disabled'` на этапе разработки используется пароль **`123`**:

- `admin` / `123` — Администратор
- `test.manager` / `123` — ТЕСТ Менеджер
- `oreshin96@internet.ru` / `123` — Орешин Дмитрий Павлович