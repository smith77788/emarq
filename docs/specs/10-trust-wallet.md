# #10 Социальный «кошелёк доверия»

**Этап:** v2 · **Приоритет:** P2 · **Сложность:** L · **Зависит:** #8, #2, копитрейдинг

## Что делает

У каждой публичной стратегии есть рейтинг доверия, растущий от стабильности, а не от разовых удач. Автор получает процент от прибыли копирующих.

- Trust score (0–100) = взвешенная сумма: стаж в днях (лог-шкала), число сделок, стабильность месячных результатов (доля прибыльных месяцев), макс. просадка, P(разорения), соответствие заявленному профилю риска. Резкий рост риска снижает score сразу, рост доходности повышает медленно.
- Revenue share: автор получает 10% от **реализованной** прибыли копирующего по принципу high-water mark (за отыгрыш убытков ничего не платится). Расчёт в Минтах; вывод денег — только после юр. проверки.
- Копировать можно только стратегии с ≥ 60 днями истории и ≥ 50 сделками в #8.
- Автор не видит личных данных копирующих, только агрегаты.

## Модель данных

```sql
CREATE TABLE strategy_trust (
  strategy_id INTEGER PRIMARY KEY, score REAL, components_json TEXT, updated_at TEXT
);
CREATE TABLE copy_relations (
  id INTEGER PRIMARY KEY, follower_id INTEGER, strategy_id INTEGER,
  allocation_usd REAL, high_water_mark REAL, started_at TEXT, stopped_at TEXT
);
CREATE TABLE revenue_share_ledger (
  id INTEGER PRIMARY KEY, copy_relation_id INTEGER, period TEXT,
  follower_profit REAL, fee_mints REAL, created_at TEXT
);
```

## API

`GET /api/strategies/{id}/trust`, `POST /api/copy/{strategy_id}`, `DELETE /api/copy/{strategy_id}`, `GET /api/author/earnings`.

## UI

На карточке трейдера — шкала доверия с расшифровкой компонентов («Стабильность 8/10 месяцев в плюсе»). Кабинет автора: копирующие, AUM, начисления.
