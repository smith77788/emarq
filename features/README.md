# features/

Фичи-дифференциаторы MINT AUTOBOT. План и спеки — в [`docs/ROADMAP.md`](../docs/ROADMAP.md).

Пакет использует только стандартную библиотеку и не импортирует базовую платформу,
поэтому его можно сливать независимо. Подключение — через хуки, описанные в роадмапе.

| Модуль | Фича | Статус |
|--------|------|--------|
| `risk_of_ruin/` | #2 Risk-of-ruin движок и guard (ALLOW / REDUCE / HALT) | движок готов, хук в autotrader — после базы |
| `trade_explainer/` | #3 Объяснение сделки (правила + фильтр обещаний прибыли) | готов, вставка в карточку сигнала — после базы |
| `track_record/` | #8 Hash-chain трек-рекорд, Merkle-якоря, честная статистика | готов, запись из trade_closed_listeners — после базы |
| `news_autostop/` | #7 Авто-стоп на новостях + реактивный фильтр волатильности | готов, guard в pre_order_hooks — после базы |
| `trust_wallet/` | #10 Рейтинг доверия (риск+стабильность) + revenue share по HWM | готов, после копитрейдинга базы |
| `support_pool/` | #5 Фонд поддержки на Минтах (бонус-механика, не страховка) | готов, после экономики Минтов |

Адаптер `integration.py` регистрирует все хуки в базовой платформе — вызвать `features.integration.register_all()` из `run.py` при старте. Точки подключения описаны в [`../docs/INTEGRATION.md`](../docs/INTEGRATION.md).

## Пример

```python
from features.risk_of_ruin import AccountState, OrderRisk, evaluate
from features.trade_explainer import OrderPlan, Signal, explain

guard = evaluate(
    AccountState(balance=1000, peak_equity=1050, day_start_balance=1010, r_multiples=closed_trades_r),
    OrderRisk(risk_per_trade=0.02, reward_risk=1.5, fee_r=0.1),
)
# guard.decision: allow | reduce | halt; guard.risk_per_trade — разрешённый риск

text = explain(
    Signal("BTC/USDT", "BUY", price=97000, rsi=28, macd=12, macd_signal=8, ma50=96000, ma200=90000),
    OrderPlan(balance=1000, risk_per_trade=guard.risk_per_trade, sl_pct=0.01, tp_pct=0.015),
    p_ruin=guard.report.p_ruin if guard.report else None,
).to_telegram_html()
```

## Тесты

```bash
python -m pytest features/tests -q
```
