# Интеграция #11 (тихий режим) и #6 (риск-профиль) с базой

Эта заметка — для треда базовой платформы. Код фич лежит в `features/quiet_mode/`
и `features/risk_profile/`, зависит только от stdlib и от `features/risk_of_ruin`
(#2). Файлы базы (`run.py`, `config.py`, `database/`, `services/`, `bot/`,
`webapp/`) фичи не трогают — всё подключается тонкими адаптерами.

## Схемы БД

При старте (или в своих миграциях) вызвать один раз:

```python
from features.quiet_mode import store as quiet_store
from features.risk_profile import store as risk_store

quiet_store.init_schema(conn)   # notification_prefs, notification_queue
risk_store.init_schema(conn)    # risk_profiles
```

DDL совпадает со спеками `docs/specs/11-quiet-mode.md` и `06-risk-profile.md`.
Можно вместо этого скопировать `DDL` из обоих модулей в alembic-миграцию.

## #11 Тихий режим

### Хук рассылок `notify(user, event)`
Все сообщения бота пропускать через него:

```python
from features.quiet_mode import Event, service
from features.quiet_mode.router import (
    SESSION_SUMMARY, CYCLE_CARD, TRADE_OPENED, TRADE_CLOSED,
    GUARD_HALT, NEWS_AUTOSTOP, EXCHANGE_API_ERROR, PINNED_STATUS,
)
from features.quiet_mode.prefs import Severity

async def send(user_id: int, text: str, silent: bool) -> None:
    await bot.send_message(user_id, text, disable_notification=silent)

await service.notify(conn, user_id, Event(CYCLE_CARD, Severity.INFO), text, send)
```

`notify()` сам решает: отправить сейчас (со звуком или тихо) или положить в очередь
дайджеста. `GUARD_HALT`, `NEWS_AUTOSTOP`, `EXCHANGE_API_ERROR` всегда критичны
и уходят сразу со звуком, даже если severity не указали.

### Планировщик дайджеста
Раз в минуту для пользователей в режиме `digest`:

```python
inp = DigestInput(day=..., balance_start=..., balance_end=..., trades=[...],
                  daily_returns_history=[...], p_ruin=guard.report.p_ruin,
                  risk_reliable=guard.stats.reliable)
await service.send_digest_if_due(conn, user_id, inp, send)
```

Функция сама проверяет время и дедупликацию (один дайджест в сутки).

### Закреплённое сообщение
Обновлять через `notify(..., Event(PINNED_STATUS), text, send)` — уйдёт молча
в любом режиме. Текст — `pinned_status_text(...)` из `features.quiet_mode`.

### Команда /quiet (aiogram)
```python
from features.quiet_mode import service, store
text, buttons = service.quiet_menu(store.get_prefs(conn, user_id))
# buttons: list[list[(label, callback_data)]] → собрать InlineKeyboardMarkup
# на callback: service.handle_quiet_callback(conn, user_id, callback.data)
```

### API (FastAPI)
- `GET  /api/notifications/prefs`          → `service.api_get_prefs(conn, user_id)`
- `PUT  /api/notifications/prefs`          → `service.api_put_prefs(conn, user_id, body)` (ValueError → 422)
- `GET  /api/notifications/digest/preview` → `service.api_digest_preview(conn, user_id, inp)`

### Анти-тильт «не смотреть на график»
Перед отдачей экрана торговли:
```python
from features.quiet_mode import tilt_lock_until, is_screen_locked
until = tilt_lock_until(prefs, consecutive_losses, last_loss_at)
locked = is_screen_locked(until, now)   # True → показать заглушку, не график
```
Торговлю это не останавливает (это делает guard #2), скрывается только экран.

## #6 Риск-профиль

### Guard #2 должен брать потолки из профиля
В `services/autotrader.py` перед `evaluate(...)`:

```python
from features.risk_profile import service as rp
profile = rp.current_profile(conn, user_id)      # без опроса — conservative
cfg = profile.to_guard_config(user_cfg)          # user_cfg может только ужесточить
result = evaluate(state, order, cfg)
```

### Риск выше потолка профиля
Если пользователь просит риск выше `profile.limits.max_risk_per_trade`:
```python
from features.risk_profile import quote_override, effective_risk
q = quote_override(profile, requested_risk, reward_risk, r_multiples=closed_r)
# q.text — показать во всплывающем окне; при q.needs_confirmation ждать подтверждения
risk = effective_risk(profile, requested_risk, q, confirmed=user_confirmed)
```
Больше 2% на сделку и мартингейл не разрешаются никогда.

### API (FastAPI)
- `GET  /api/risk-profile/questions` → `rp.api_questions()`
- `POST /api/risk-profile`           → `rp.api_submit(conn, user_id, body["answers"])` (ValueError → 422, RetakeTooSoon → 429)
- `GET  /api/risk-profile`           → `rp.api_get(conn, user_id)`

### AI-резюме (опционально, v1)
```python
from features.risk_profile import build_llm_prompt, accept_llm_summary
prompt = build_llm_prompt(profile)          # {"system": ..., "user": ...}
text = await llm.complete(prompt)           # любой провайдер
summary = accept_llm_summary(profile, text) # вернёт детерминированный текст, если LLM соврал
```
Лимиты всегда из скоринга, LLM только переформулирует.

## UI (Mini App) — остаётся за базой
- Настройки → «Уведомления»: три карточки режима (`service.MODE_CARDS`) + выбор
  времени дайджеста.
- Онбординг: слайды опроса после тура интерфейса; итоговая карточка профиля
  (`profile.to_dict()`), кнопка «Пройти заново» (не чаще раза в 7 дней, см. `next_retake_at`).

## #9 Демо-тень (обучение)

### Схема БД
```python
from features.demo_shadow import store as shadow_store
shadow_store.init_schema(conn)   # shadow_trades
```

### Хук сканера
Когда база формирует реальный сигнал, параллельно исполнить его виртуально:
```python
from features.demo_shadow import Candle, ShadowSignal, service as shadow
sig = ShadowSignal(pair, direction, entry, sl, tp, signal_id=signal.id)
candles = [Candle(c.high, c.low, c.close, c.ts) for c in bybit_candles_after_entry]
trade_id, result = shadow.run_shadow(conn, user_id, sig, candles, size_usd,
                                     user_action="taken" if user_entered else "skipped")
```
`size_usd` — номинал позиции (с плечом). Комиссия и проскальзывание включены по
умолчанию (0.055% taker + 0.02% slippage), демо не приукрашено.

### API (FastAPI)
- `GET  /api/shadow/summary?period=7d`   → `shadow.api_summary(conn, user_id, period)`
- `GET  /api/shadow/trades`              → `shadow.api_trades(conn, user_id, period)`
- `POST /api/shadow/trades/{id}/answer`  → `shadow.api_answer(conn, user_id, id, body["answer"])`
  (answer: `would_take` | `would_skip`; ValueError → 422, ok=False → 404)

### Режим «урок»
```python
card = shadow.lesson_card(result, signal, plan, p_ruin)
# card: explanation_html (#3), question, answers, actual_outcome(_text), disclaimer
```

### Важно
Демо-сделки не должны попадать в рейтинги #4/#10 и трек-рекорд #8 — они хранятся
отдельно в `shadow_trades` и помечены как виртуальные.
