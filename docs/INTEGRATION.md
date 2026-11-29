# Подключение features/ к базовой платформе

Базовая платформа — PR #6 (ветка `claude/project-thread-azodpe`), ещё не в main.
Точки подключения, согласованные с тредом базы:

## 1. Guard перед ордером (#2 risk-of-ruin, #7 news-autostop)

`services.autotrader.pre_order_hooks` — список async-функций `(state, order) -> dict`:

```python
{"action": "allow" | "reduce" | "halt", "factor": float, "reason": str}
```

- `state`: `user_id, mode, balance, peak, drawdown, risk_mult, killed, daily_pnl, daily_stop, open_trades`
- `order`: `pair, side, entry, sl, tp, qty, notional, leverage, risk_usd, source`

Вызывается перед каждым ордером, после встроенного депозитного guard.

Адаптер (напишем после слияния базы):
- из `state` собрать `features.risk_of_ruin.AccountState` (нужны закрытые сделки в R — см. п.2)
  и вызвать `evaluate(...)`; `REDUCE` → `{"action":"reduce","factor": safe/requested}`.
- вызвать `features.news_autostop.evaluate_autostop(order.pair, events, vol)`;
  `block_new`/`flatten` → `{"action":"halt",...}`.

## 2. Закрытие сделки (#2 обновление статистики, #8 трек-рекорд)

`services.autotrader.trade_closed_listeners` — список async `(trade)`.
`trade` — строка таблицы `trades` (`database/db.py`) как dict, с полями `pnl`, `risk_usd`, `r_multiple`.

Адаптер:
- накопить `r_multiple` для окна risk-of-ruin;
- `features.track_record.append_trade(chain, chain_id, TradeRecord(...))`, маппинг:
  `pnl_usd=trade["pnl"]`, `fee_usd`, цены, `mode`, `exchange_order_id`.

## 3. Карточка сигнала (#3 объяснение)

`bot.handlers.signal_card_extras` — список sync `(signal, plan_info) -> HTML str`.
`signal` — `services.market_data.Signal` (`pair, direction, score, rsi, macd_state, regime, atr, atr_rank, qualified`).

Адаптер: смаппить в `features.trade_explainer.Signal` + `OrderPlan`, вернуть `explain(...).to_telegram_html()`.

> Примечание: у базового `Signal` поля `macd_state`/`regime` вместо числовых `macd`/`ma50`.
> Адаптер переведёт `macd_state` в знак MACD; при отсутствии чисел объяснитель честно пометит
> «недостаточно данных индикаторов».

Регистрация хуков — в `run.py` при старте:

```python
from features.integration import register_all
register_all()
```

Адаптер `features/integration.py` уже реализован:
- `pre_order_guard` — объединяет risk-of-ruin (#2) и готов к news-autostop (#7); fail-open.
- `record_closed_trade` — строит запись трек-рекорда (#8) по закрытой сделке.
- `signal_explanation` — блок «Почему этот вход» (#3) для карточки сигнала.

Хуки берут закрытые сделки из `db.trade_history(user_id, mode)` (поля `pnl`, `risk_usd`),
маппят состояния индикаторов базового `Signal` (`macd_state`, `regime`, `ma50_state`) в
числовые факторы объяснителя. Остаётся добавить миграцию таблицы `ledger_entries` для
постоянного хранения цепочки трек-рекорда.
