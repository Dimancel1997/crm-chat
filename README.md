# CRM Chat

Корпоративный и межкорпоративный чат реального времени, интегрированный с базой данных `auth_users.sql`.

## Стек
- **Backend:** FastAPI, WebSockets (`ws://` / `wss://`), SQLAlchemy
- **БД:** PostgreSQL 16
- **Frontend:** Jinja2, Tailwind CSS
- **Инфраструктура:** Docker / Docker Compose

## Функционал
- Личные и групповые чаты (включая межкорпоративные), закрепление чатов вверху списка.
- Отображение компании пользователя рядом с именем (по таблицам `organizations` и `organization_grants`).
- Поиск сотрудников своей компании, поиск по другим компаниям и добавление их в контакты (`chat_contacts`).
- Отправка изображений (с превью) и документов (до 10 МБ, `message_attachments`).
- Статус «Онлайн» в реальном времени, поддержка нескольких вкладок, авто-переподключение и локальное время сообщений.

## Подготовка БД
Выполните SQL-скрипты строго в следующем порядке:
1. `auth_users.sql` — основная БД (не изменяется).
2. `chat_migration.sql` — базовая таблица сообщений.
3. `chat_v2_migration.sql` — чаты, участники, контакты и вложения.
4. `seed_test_orgs.sql` — опционально, добавляет тестовые компании и привязки пользователей.

```bash
psql -U <user> -d <database> < auth_users.sql
psql -U <user> -d <database> < chat_migration.sql
psql -U <user> -d <database> < chat_v2_migration.sql
psql -U <user> -d <database> < seed_test_orgs.sql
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
