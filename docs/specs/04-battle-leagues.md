# #4 Battle-режим / копитрейд-лиги

**Этап:** v2 · **Приоритет:** P2 · **Сложность:** L · **Зависит:** копитрейдинг базы, #8, #2

## Что делает

Сезонные соревнования стратегий с лигами и возможностью копировать лидеров.

- Сезон 4 недели. Лиги по риск-классу (Conservative / Balanced / Growth), чтобы осторожные не соревновались с азартными.
- Рейтинг — **риск-скорректированный**: `score = доходность / max(макс. просадка, 2%)` с штрафом за P(разорения) > 5% и минимумом 30 сделок. Чистая доходность не ранжирует — иначе выигрывает самый безрассудный.
- Источник данных — только трек-рекорд #8 (реальные сделки, testnet — отдельный зачёт).
- Battle 1-на-1: две стратегии на одинаковом виртуальном капитале на неделю, в одинаковых сигналах рынка.
- Награды — бейджи и Orbis, не деньги. Копирование лидера проходит через guard пользователя (#2) и его профиль (#6).

## Модель данных

```sql
CREATE TABLE seasons (id INTEGER PRIMARY KEY, name TEXT, starts_at TEXT, ends_at TEXT, status TEXT);
CREATE TABLE league_entries (
  id INTEGER PRIMARY KEY, season_id INTEGER, strategy_id INTEGER, league TEXT,
  trades INTEGER, return_pct REAL, max_dd REAL, p_ruin REAL, score REAL, rank INTEGER, updated_at TEXT
);
CREATE TABLE battles (
  id INTEGER PRIMARY KEY, a_strategy_id INTEGER, b_strategy_id INTEGER,
  starts_at TEXT, ends_at TEXT, a_score REAL, b_score REAL, winner_id INTEGER
);
```

## API

`GET /api/leagues/current`, `GET /api/leagues/{league}/table`, `POST /api/battles`, `GET /api/battles/{id}`.

## UI

Вкладка «Копитрейдинг» → под-вкладка «Лиги»: таблица с колонками «Доход», «Макс. просадка», «Риск», «Рейтинг». Карточка battle с двумя кривыми эквити.
