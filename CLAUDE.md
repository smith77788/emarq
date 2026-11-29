# Engineering Constitution

## Mission
Build and continuously improve a world-class financial application with institutional-grade engineering standards.

## Priorities
Security > Financial correctness > Data integrity > Reliability > Functionality > Performance > UX > Cost efficiency.

## Execution
- Inspect existing implementation before modifying it.
- Identify and resolve root causes, not symptoms.
- Delegate independent tasks to specialized agents (`.claude/agents/`) when beneficial.
- Load only relevant domain instructions and source files.
- Preserve working functionality and existing user changes.
- Implement, test, review, integrate and verify. Continue independent work when blocked.

## Non-negotiable rules
- No fabricated functionality, results or test reports.
- No floating-point monetary calculations in new code (ratchet: `tools/guard.py`).
- No unexplained financial discrepancies. No security bypasses. No exposed secrets.
- No destructive actions, production deployments or real-fund operations without authorization.
- Never claim production readiness without evidence.

## Verification
`python tools/release_gate.py` (fast: `--fast`). Fix defects and repeat. Unverified functionality is marked as such.
Hooks enforce rules automatically: never bypass, weaken or `--no-verify` them.

## Context efficiency
- Agents and skills on demand; Haiku for search, Sonnet for implementation, Opus for architecture/finance/critical review.
- Targeted file inspection; no redundant repo scans or full re-reads.
- Concise, evidence-based reports. Persistent state: `docs/ENGINEERING_STATE.md`.

## Project
BLACKBOX: Telegram bot (aiogram 3) + Mini App (FastAPI) auto-trading Bybit USDT perps; DEMO/TESTNET/MAINNET.
Map and layer rules: `docs/ARCHITECTURE.md`. Work: `docs/BACKLOG.md`. Deploy branch: `railway` (Railway, single replica).

## Definition of Done
Working implementation, passing applicable checks, documented decisions, verified integration, disclosed remaining risks.
The objective is verified engineering quality, not code volume or activity.
