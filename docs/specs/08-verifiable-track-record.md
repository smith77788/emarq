# #8 Публичный проверяемый трек-рекорд

**Этап:** v1 · **Приоритет:** P1 · **Сложность:** M (L с on-chain)

## Что делает

Каждая закрытая сделка записывается в неизменяемый hash-chain лог. Любой может проверить, что история не редактировалась и убыточные сделки не удалены.

- Запись: канонический JSON сделки (пара, направление, вход/выход, размер, комиссия, PnL, время, режим, ID ордера биржи) → `hash = sha256(prev_hash || canonical_json)`.
- Раз в сутки корень Меркла за день публикуется: (MVP) в публичный Telegram-канал и на страницу проверки; (опция) on-chain транзакцией на BSC/TON с корнем в data/memo.
- Для mainnet/testnet хранится ID ордера Bybit, чтобы сделку можно было сверить с биржевой выпиской.
- Статистика страницы считается только из лога: доходность, макс. просадка, винрейт, число сделок, Sharpe, **с убытками**.
- Демо и реальные сделки — разные цепочки.

## Модель данных

```sql
CREATE TABLE ledger_entries (
  seq INTEGER PRIMARY KEY,           -- монотонный в рамках цепочки
  chain_id TEXT,                     -- user:{id}:{mode} или strategy:{id}
  trade_id INTEGER, canonical_json TEXT,
  prev_hash TEXT, hash TEXT, created_at TEXT
);
CREATE TABLE ledger_anchors (
  id INTEGER PRIMARY KEY, chain_id TEXT, day TEXT,
  first_seq INTEGER, last_seq INTEGER, merkle_root TEXT,
  published_to TEXT, tx_id TEXT, published_at TEXT
);
```

Таблица `ledger_entries` только на добавление (триггер SQLite запрещает UPDATE/DELETE).

## API

`GET /api/track/{chain_id}` (статистика), `GET /api/track/{chain_id}/entries`, `GET /api/track/{chain_id}/verify` (пересчёт цепочки), публичная страница `/t/{slug}`.

## UI

Профиль стратегии → «Проверяемая история ✓», кнопка «Проверить самому» (скачивает JSON и показывает скрипт проверки на 20 строк).
