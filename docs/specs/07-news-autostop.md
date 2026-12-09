# #7 Авто-стоп на новостях

**Этап:** v1 · **Приоритет:** P1 · **Сложность:** M · **Зависит:** guard-хук из #2

## Что делает

Перед событиями высокой волатильности бот перестаёт открывать сделки, а по настройке закрывает открытые позиции или затягивает стопы.

- Источники: экономкалендарь (FOMC, CPI, NFP, решения ЦБ), анонсы листингов/делистингов Bybit, разблокировки токенов. Плюс реактивный фильтр: ATR(14) выше 2.5× медианы за 30 дней или движение > 3% за 5 минут.
- Окна: `[t − 30 мин, t + 60 мин]` для high-impact, настраиваемо.
- Действия: `block_new` (дефолт), `tighten_sl`, `flatten` (уйти в кэш).
- Guard из #2 получает решение `HALT(reason="news: CPI US 16:30")`.
- Если календарь недоступен — бот пишет об этом и работает только с реактивным фильтром (не делает вид, что защищён).

## Модель данных

```sql
CREATE TABLE market_events (
  id INTEGER PRIMARY KEY, source TEXT, kind TEXT, title TEXT,
  impact TEXT, symbols TEXT, event_time TEXT,
  window_before_min INTEGER, window_after_min INTEGER, fetched_at TEXT
);
CREATE TABLE news_stop_prefs (
  user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 1,
  action TEXT DEFAULT 'block_new', min_impact TEXT DEFAULT 'high'
);
```

## API

`GET /api/events/upcoming`, `GET/PUT /api/events/prefs`.

## UI

Полоса над графиком «⏸ Пауза до 17:30 — публикация CPI США»; в боте предупреждение за 30 мин; лента ближайших событий в Mini App.
