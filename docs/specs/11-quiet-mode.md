# #11 Тихий режим / антистресс-UX

**Этап:** MVP · **Приоритет:** P1 · **Сложность:** S

## Что делает

Вместо карточки на каждый цикл пользователь получает один спокойный дайджест в выбранное время. Критичные события (HALT от #2, авто-стоп #7, ошибка API биржи) приходят всегда.

- Уровни: `live` (как сейчас), `calm` (только итоги сессий + критичное), `digest` (раз в день + критичное).
- Дайджест: баланс и изменение за день, число сделок, лучшая/худшая, текущий риск из #2, одна фраза-итог без эмоциональных слов. Пример: «День закрыт с −0.4%. Это в пределах обычных колебаний стратегии (p95 дневного результата −1.8%)».
- Без красных цифр в заголовке пуша, без «🔥🚀». Закреплённое сообщение обновляется молча (`disable_notification`).
- «Не смотреть на график» — опциональная блокировка экрана торговли на N часов после убыточной серии (анти-тильт).

## Модель данных

```sql
CREATE TABLE notification_prefs (
  user_id INTEGER PRIMARY KEY,
  mode TEXT DEFAULT 'live',            -- live | calm | digest
  digest_time TEXT DEFAULT '21:00',
  timezone TEXT DEFAULT 'Europe/Moscow',
  tilt_lock_hours INTEGER DEFAULT 0
);
CREATE TABLE notification_queue (
  id INTEGER PRIMARY KEY, user_id INTEGER, created_at TEXT,
  severity TEXT,                        -- info | important | critical
  kind TEXT, payload_json TEXT, delivered_at TEXT
);
```

## API

`GET/PUT /api/notifications/prefs`, `GET /api/notifications/digest/preview`.

## UI

Настройки → «Уведомления»: три карточки режима с примером сообщения; выбор времени дайджеста. В боте команда `/quiet`.
