# Engineering State

Persistent memory between sessions. Read before non-trivial work; update at the end (keep it under ~80 lines,
replace stale lines instead of appending history).

## Snapshot (2026-11-30, branch `railway`)

- Owner source cutover: uploaded MINT/Binodex runtime in `mint/`, default via `start.py`.
  Rollback: `BLACKBOX_RUNTIME=legacy`; see `docs/MINT_CUTOVER.md`. Separate volume DB/key,
  read-only cutover barrier for open legacy positions/sessions, actual Telegram identity reused.
- MINT local entrypoint smoke: fake Telegram `/start`, premium text/button payloads, web/3D assets,
  fresh initData vs expired/future/duplicate rejection, postback auth and clean SIGTERM.
- Imported financial engine remains upstream float/REAL/progression code. Bybit money gates
  do not certify MINT trading; no broker credentials or real-fund execution were used.
- Published cutover: `fe54904` on railway; all seven local gates passed (532 collected tests).
- Railway deployment `4460d240-92f8-48ed-8fc8-a7630f9dbe71` returned failure. Cause unknown: logs
  require Railway connection; private panel is signed out. GitHub Actions jobs again have no steps.
- Railway connected: crash traced to open legacy positions. Legacy runtime temporarily restored.
- Live: `da24a01` deployed successfully (`a5ba5a7d-d4e4-4d54-8b8d-8668c840f4cd`).
  New MINT dispatcher polls the existing BLACKBOX bot; isolated legacy monitor supervises Bybit.
- OAuth Binodex credentials are absent in Railway (names inspected, no secrets read). Broker activation pending.

- Tests: 450 passing, including 20 BLACKBOX workspace regressions. Release gate: OPEN in this workspace.
- Mobile: Chromium/Playwright at 390×844; chart preferences, copy/TP-SL/close/CSV, conditional entries, AI start/stop and profile checked.
- Release scope and limits: `docs/RELEASE_2026-11-30.md`. No real exchange execution or profitability claim.
- Published code: `f523477` on `railway`. GitHub Actions failed before any job steps ran;
  the connector returned empty step lists and missing job logs. Remote CI/deployment are NOT verified.
- Money: exact Decimal settlement and new controls; legacy REAL trade columns remain. Ratchet: 348 usages / 28 files.
- Layers: clean except reviewed exceptions (`features/integration.py`, `webapp/api.py -> bot`).
- Audit verdict (`docs/AUDIT.md`): not ready for real user money. Open P0: P0-5, P0-10, P0-12.
- Production: Railway, single replica, SQLite on volume. Owner authorized this source replacement and railway push.

## Enforced vs unenforced rules

| Rule | Enforced by | Status |
|---|---|---|
| Risk ceilings / sizing / fees | `tests/test_financial_invariants.py` | enforced (CI) |
| No new float money | `tools/guard.py` ratchet | enforced (CI, hooks) |
| Layer boundaries | `tools/guard.py` | enforced |
| Secrets, dangerous calls | `tools/guard.py`, Claude hooks | enforced |
| Real fills match exchange (P1-9) | — | **unenforced** |
| Stored ledger consistency | `tools/ledger_audit.py` | manual (run on a backup) |
| Ledger reconciles with exchange closed-PnL | — | **unenforced** |
| Demo balance conservation | `demo_ledger`, `services/invariants.py`, `tests/test_money_invariants.py` (all exit paths, randomized) | enforced (CI) |
| Exactly-once crediting (close, tier/referral bonus) | `tests/test_money_invariants.py` (concurrent `gather`) | enforced (CI) |
| Coverage of money-critical modules never drops | `tools/coverage_floor.py` ratchet | enforced (CI, release gate) |
| Branch protection on `railway` | GitHub settings | **unenforced** (owner action) |

## Decisions log (latest first)

- 2026-11-29 (QA): stateful money invariants `tests/test_money_invariants.py`, API money paths
  `tests/test_money_paths_api.py`, coverage ratchet `tools/coverage_floor.py` in the release gate and CI.
- 2026-11-29: trading core money (PR #39, `docs/TRADING_CORE.md`): settlement PnL in Decimal, quantized once to
  `config.MONEY_QUANT` (1e-8) and applied identically to trade and balance; append-only `demo_ledger` (exact TEXT,
  migration v3); pre-order invariant barrier `_gate_plan`; live audit `python -m services.invariants`
  (complements read-only `tools/ledger_audit.py`). Trade columns stay REAL (integer micro-units = backlog).

- 2026-11-29: modular instruction architecture: `CLAUDE.md` constitution, `.claude/agents/*`, `.claude/skills/*`,
  executable guards (`tools/guard.py`, `tools/release_gate.py`, `.githooks/`, `.claude/hooks/`). See ADR-001.

## Open questions for the owner

- Binodex: scope of the withdrawal integration (custody model, networks, limits) before any code.
- Should agents ever push directly to `railway`, or always via PR (current hook allows direct push; CI gates it)?

## Last session

- 2026-11-30: implemented the mobile workspace, fast labelled training, immediate/idempotent demo copying,
  active GRAM contract catalog, persistent conditional entries, TP/SL editing and profile preferences.
- Strategy safeguards: minimum 4h automated horizon for 1h signals, one entry per closed candle,
  losing-performance cooldown, legacy missing-peak drawdown protection and unrealised DEMO equity.
- The owner reported 6% wins / −63% over 2406 trades. The production ledger was unavailable here;
  diagnosis of those exact trades and profitable out-of-sample performance remain UNVERIFIED.


- Channel editor: owner-only /channel picker, durable 14-day queue, 23 curated scenarios,
  photo/video drafts, Kyiv schedule, campaign starts and uncertain-send review.
  No channel target exists yet; user-account channel creation/selection remains.
