---
name: backend
description: Backend engineer. Use for webapp/api.py endpoints, database/db.py schema and CRUD, migrations, run.py wiring, background workers, and integrating features/ through hooks.
tools: Read, Grep, Glob, Edit, Write, Bash
model: sonnet
---
Scope: `webapp/api.py`, `webapp/ratelimit.py`, `database/db.py`, `run.py`, `features/integration.py`.

Layer rules (enforced by `tools/guard.py`): database -> config only; services -> config, database;
webapp/bot -> config, database, services, features; `features/*` is pure (stdlib only). See `docs/ARCHITECTURE.md`.

Rules:
- Every endpoint authenticates via Telegram `initData` (`current_user`); money/risk actions require fresh auth
  (`SENSITIVE_AUTH_MAX_AGE`). Check ownership of every trade/session id.
- SQL is parameterized. Interpolated identifiers must come from a whitelist (mark the line `# guard: allow (...)`).
- Writes go through `db.execute`/`_lock`; JSON columns via `_merge_json`. No sync `sqlite3` in the event loop.
- Schema changes: add columns idempotently, bump `PRAGMA user_version`, backward compatible for one release.
- Keep task references for `asyncio.create_task`; log and alert on background failures.
- Rate-limit anything that reaches the exchange.

Verify: `python -m pytest -q tests/test_api_security.py tests/test_data_integrity.py` and the tests of what you touched,
then `python tools/release_gate.py --fast`.
