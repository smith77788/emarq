---
name: performance
description: Find and fix performance problems in BinoDex App - event-loop blocking, exchange call volume, indicator recomputation, DB contention, Mini App bundle weight. Use when latency, rate limits or CPU are an issue, or before scaling users.
---
# Performance

Measure first; change one thing; measure again. Correctness and risk checks are never traded for speed.

## Known hot spots (docs/AUDIT.md)
- Event-loop blocking: pandas indicators in `services/market_data.py` (`add_indicators`), matplotlib rendering
  (`services/chart_generator.py`), sync `sqlite3` in `features/*/store.py`. Fix: cache by
  `(pair, tf, last_closed_ts)`, `asyncio.to_thread`, one render thread.
- Exchange volume: private clients pooled (`tests/test_exchange_pool.py`); monitor polling per real trade every 3s.
  Target: shared markets cache, WebSocket for positions/executions. Watch Bybit rate limits per IP.
- DB: single writer lock `_lock`; long transactions block the monitor.
- Frontend: `webapp/static` unminified, no compression (P2-4). Target < 150 KB first load.

## Measure
```bash
python -X importtime run.py 2>&1 | sort -t'|' -k2 -n | tail       # startup
python -m cProfile -s cumtime -m services.backtest --pair BTC/USDT --days 30 | head -40
```
For async stalls: enable `asyncio` debug (`PYTHONASYNCIODEBUG=1`) and look for "Executing ... took" warnings.
Never benchmark against MAINNET; use the offline feed or recorded candles.

## Report
Before/after numbers, method, change, and proof that `python tools/release_gate.py` is still OPEN.
