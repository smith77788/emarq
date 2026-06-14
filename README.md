# 🎧 AudioBook Bot

Production-ready Telegram-бот с платной подпиской и большой библиотекой аудиокниг из открытых источников (LibriVox, Internet Archive, Project Gutenberg).

## Возможности

- 📚 Тысячи аудиокниг на Public Domain и Creative Commons
- 💳 Платная подписка через Telegram Payments (1/3/12 месяцев)
- 🔍 Поиск по названию, автору, жанру, языку, источнику
- ⭐ Избранное и история прослушивания
- ▶️ Прослушивание глав прямо в Telegram или по прямой ссылке
- 🔧 Админ-панель со статистикой и управлением импортом
- 🐳 Docker-запуск

---

## Быстрый старт

### 1. Создать Telegram-бота

1. Откройте [@BotFather](https://t.me/BotFather) в Telegram
2. Отправьте `/newbot` и следуйте инструкциям
3. Скопируйте **BOT_TOKEN**
4. Установите описание: `/setdescription`
5. Установите аватар: `/setuserpic`

### 2. Настроить Telegram Payments

1. Откройте [@BotFather](https://t.me/BotFather)
2. `/mybots` → выберите бота → **Payments**
3. Выберите провайдера (для теста — **Stripe TEST**)
4. Скопируйте **PAYMENT_PROVIDER_TOKEN**

> ⚠️ Для реальных платежей нужен продакшн-токен от провайдера (ЮКасса, Сбер, Stripe и т.д.)

### 3. Настроить переменные окружения

```bash
cp .env.example .env
```

Отредактируйте `.env`:

```env
BOT_TOKEN=1234567890:ABCdefGHIjklMNOpqrSTUvwxYZ
PAYMENT_PROVIDER_TOKEN=284685063:TEST:...
ADMIN_IDS=123456789          # ваш Telegram ID (узнайте у @userinfobot)
CURRENCY=RUB
PRICE_1_MONTH=29900          # 299 руб = 29900 копеек
PRICE_3_MONTHS=69900         # 699 руб
PRICE_12_MONTHS=199900       # 1999 руб
```

### 4. Запуск через Docker

```bash
# Запустить базу данных, Redis и бота
docker compose up -d db redis migrate bot

# Проверить статус
docker compose ps
docker compose logs -f bot
```

---

## Массовый импорт аудиокниг

### Полный импорт LibriVox (14 000+ книг)

```bash
# Запустить полный импорт в Docker
docker compose --profile import up importer

# Или запустить только LibriVox
docker compose run --rm bot python -m scripts.import_librivox --all
```

Импорт занимает **2–6 часов**. Поддерживает resume:

```bash
# Продолжить после сбоя
docker compose run --rm bot python -m scripts.import_librivox --resume

# Начать заново (сброс курсора)
docker compose run --rm bot python -m scripts.import_librivox --reset
```

### Импорт Internet Archive

```bash
docker compose run --rm bot python -m scripts.import_archive --all
```

### Импорт метаданных Project Gutenberg

```bash
docker compose run --rm bot python -m scripts.import_gutenberg_metadata
```

### Полный импорт одной командой

```bash
docker compose --profile import up importer
```

---

## Полезные команды

### Проверить количество импортированных книг

```bash
docker compose exec db psql -U audiobot -d audiobotdb -c "
  SELECT s.display_name, COUNT(DISTINCT b.id) as books, COUNT(c.id) as chapters
  FROM sources s
  LEFT JOIN books b ON b.source_id = s.id AND b.is_visible = true
  LEFT JOIN chapters c ON c.book_id = b.id AND c.is_available = true
  GROUP BY s.display_name;
"
```

### Добавить администратора

```bash
# Узнайте свой Telegram ID у @userinfobot
docker compose run --rm bot python -m scripts.add_admin --telegram-id 123456789 --username myusername

# Или добавьте в .env и перезапустите:
ADMIN_IDS=123456789,987654321
```

### Переиндексация

```bash
docker compose run --rm bot python -m scripts.reindex_search
```

### Очистить недоступные аудиофайлы

```bash
docker compose run --rm bot python -m scripts.cleanup_unavailable_audio --concurrency 10
```

---

## Запуск тестов

```bash
# Локально
pip install -r requirements.txt aiosqlite pytest-asyncio pytest-mock
pytest tests/ -v

# С покрытием
pip install pytest-cov
pytest tests/ -v --cov=app --cov-report=term-missing
```

---

## Перезапуск импорта после сбоя

Каждый импортер сохраняет курсор в таблице `import_cursors`. При падении запустите:

```bash
docker compose run --rm bot python -m scripts.import_librivox --resume
```

---

## Архитектура

```
app/
├── bot/
│   ├── handlers/       # Telegram хендлеры (/start, /catalog, /search, ...)
│   ├── keyboards/      # Inline-клавиатуры
│   ├── middlewares/    # DB, Auth, RateLimit
│   └── main.py         # Точка входа бота
├── db/
│   ├── models.py       # SQLAlchemy модели (15 таблиц)
│   ├── database.py     # Подключение к БД
│   └── repositories/   # Слой доступа к данным
├── importers/
│   ├── librivox.py     # LibriVox API (14 000+ книг)
│   ├── archive.py      # Internet Archive (тысячи записей)
│   └── gutenberg.py    # Project Gutenberg + LibriVox связка
├── services/
│   ├── redis.py        # Кеш и rate limiting
│   └── formatting.py   # Форматирование сообщений
└── config.py

migrations/versions/0001_initial.py   # Начальная миграция
scripts/                               # CLI-команды импорта
tests/                                 # 7 модулей тестов
```

## Команды бота

| Команда | Описание |
|---------|----------|
| `/start` | Главное меню |
| `/catalog` | Каталог аудиокниг |
| `/search` | Поиск книг |
| `/favorites` | Избранное |
| `/history` | История прослушивания |
| `/subscribe` | Управление подпиской |
| `/profile` | Профиль пользователя |
| `/help` | Справка |
| `/admin` | Панель администратора |

## Источники

| Источник | Лицензия | Описание |
|----------|----------|----------|
| [LibriVox](https://librivox.org) | Public Domain | 15 000+ аудиокниг, 30+ языков |
| [Internet Archive](https://archive.org) | Public Domain / CC | Редкие аудиозаписи |
| [Project Gutenberg](https://gutenberg.org) | Public Domain | Метаданные + аудиоссылки |

## Лицензия

Код проекта: MIT  
Аудиокниги: Public Domain / Creative Commons (указано в карточке каждой книги)