# features/

Фичи-дифференциаторы BinoDex App. План и спеки — в [`docs/ROADMAP.md`](../docs/ROADMAP.md).

Пакет использует только стандартную библиотеку и не импортирует базовую платформу,
поэтому его можно сливать независимо. Подключение — через хуки, описанные в роадмапе.

| Модуль | Фича | Статус |
|--------|------|--------|
| `risk_of_ruin/` | #2 Risk-of-ruin движок и guard (ALLOW / REDUCE / HALT) | движок готов, хук в autotrader — после базы |
| `trade_explainer/` | #3 Объяснение сделки (правила + фильтр обещаний прибыли) | готов, вставка в карточку сигнала — после базы |
| `quiet_mode/` | #11 Тихий режим: live / calm / digest, дайджест дня, анти-тильт | готов, хук `notify()` и планировщик — после базы |
| `risk_profile/` | #6 Риск-профиль: 7 вопросов → лимиты для guard #2 | готов, слайды онбординга Mini App — после базы |
| `track_record/` | #8 Hash-chain трек-рекорд, Merkle-якоря, честная статистика | готов, запись из trade_closed_listeners — после базы |
| `news_autostop/` | #7 Авто-стоп на новостях + реактивный фильтр волатильности | готов, guard в pre_order_hooks — после базы |
| `trust_wallet/` | #10 Рейтинг доверия (риск+стабильность) + revenue share по HWM | готов, после копитрейдинга базы |
| `support_pool/` | #5 Фонд поддержки на Orbis (бонус-механика, не страховка) | готов, после экономики Orbis |
| `demo_shadow/` | #9 Демо-тень: виртуальное исполнение реальных сигналов, экран «Получено / Упущено», режим «урок» | готов, хук сканера и вкладка Mini App — после базы |
| `battle_leagues/` | #4 Лиги и battle: риск-скорректированный рейтинг, копирование лидера через #6/#2 | готов, копитрейдинг базы и вкладка Mini App — после базы |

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

### Тихий режим (#11)

```python
from features.quiet_mode import Event, service, store
from features.quiet_mode.router import CYCLE_CARD

store.init_schema(conn)                      # sqlite3.Connection
# все рассылки бота: send(user_id, text, silent) -> bot.send_message(..., disable_notification=silent)
await service.notify(conn, user_id, Event(CYCLE_CARD), text, send)
# планировщик раз в минуту для пользователей в режиме digest
await service.send_digest_if_due(conn, user_id, DigestInput(...), send)
text, buttons = service.quiet_menu(store.get_prefs(conn, user_id))   # команда /quiet
```

HALT от #2, авто-стоп #7 и ошибки API биржи (`guard_halt`, `news_autostop`, `exchange_api_error`)
всегда критичны и приходят сразу со звуком, в любом режиме.

### Риск-профиль (#6)

```python
from features.risk_profile import service, store, quote_override, effective_risk

store.init_schema(conn)
service.api_questions()                                  # GET  /api/risk-profile/questions
service.api_submit(conn, user_id, answers)               # POST /api/risk-profile (429 при RetakeTooSoon)
profile = service.current_profile(conn, user_id)         # без опроса — conservative
guard_cfg = profile.to_guard_config(user_cfg)            # потолки для evaluate() из #2
```

Риск выше потолка профиля — только через `quote_override()` (расчёт вероятности разорения из #2)
и явное подтверждение; больше 2% на сделку и мартингейл не разрешаются никогда.

### Демо-тень (#9)

```python
from features.demo_shadow import Candle, ShadowSignal, service, store

store.init_schema(conn)
sig = ShadowSignal("BTC/USDT", "BUY", entry=..., sl=..., tp=..., signal_id=...)
# на каждый реальный сигнал: исполнить параллельно по реальным свечам Bybit
service.run_shadow(conn, user_id, sig, candles, size_usd)   # комиссия+проскальзывание включены
service.api_summary(conn, user_id, "7d")                    # экран «Получено / Упущено»
service.lesson_card(result, signal, plan)                   # режим «урок»: разбор #3 + вопрос
```

Исход считается честно: комиссия с обеих сторон, проскальзывание против трейдера,
при касании стопа и тейка за одну свечу засчитывается стоп. Демо-сделки помечены
как виртуальные и не попадают в рейтинги и трек-рекорд.

### Лиги и battle (#4)

```python
from features.battle_leagues import StrategyResult, League, rank_league, run_battle, copy_order

# рейтинг лиги по данным трек-рекорда #8 (риск-скорректированный, не по голому доходу)
table = rank_league([StrategyResult(id, League.GROWTH, trades, return_pct, max_dd, p_ruin), ...])
# копирование лидера проходит через профиль (#6) и guard (#2) копирующего
decision = copy_order(leader_order, user_profile, user_account_state)
```

`score = доход / max(просадка, 2%)` со штрафом за P(разорения) > 5% и минимумом 30 сделок:
стратегия на большом плече с глубокой просадкой стоит в таблице ниже прибыльной осторожной.

## Тесты

```bash
python -m pytest features/tests -q
```
