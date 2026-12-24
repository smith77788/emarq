# emarq

The product is called BinoDex App (owner, 23.12). Use only that name in texts, posts, code and PRs; earlier
working names are retired. `BINODEX_RUNTIME` replaced the old runtime variable, which `start.py` still reads as a fallback.

Production runs the MINT bot in `mint/`, started by `start.py`. `run.py` is the older BinoDex App runtime, kept only
for rollback (`BINODEX_RUNTIME=legacy`, see `docs/MINT_CUTOVER.md`); the legacy monitor still watches old Bybit
positions, so don't remove it.

Every push to `railway` deploys to Railway (one replica, SQLite on a volume), so work goes on a `claude/*` branch
and into a PR to `railway`. The owner merges; don't merge or push to `railway` yourself.

You're done when `bash scripts/check.sh` passes and you've followed `.claude/skills/verify/SKILL.md`. Put both
outputs in the PR. The full gate is `python tools/release_gate.py` (about 4 minutes); CI runs it on every PR.
If you couldn't run something (some sandboxes can't reach PyPI), say it's unverified instead of reporting a pass.

This bot has real users and a real Telegram identity. Don't send messages to real chats or call a real exchange
from a dev session: tests use the fake Telegram API (`TG_API_BASE`, see `tests/test_mint_cutover_smoke.py`) and
offline quotes (`ALLOW_OFFLINE_FEED=1`). Live trading stays off unless the owner says otherwise.

New money code uses `Decimal`, because settlements must be exact; `tools/guard.py` counts float usages and fails
when the count grows. `tools/money_float_baseline.json` changes only through `python tools/guard.py --update-baseline`.

`.env`, `data/` and `*.db` hold real tokens and user data; `.env.example` has the variable names.

The repo's hooks (`.claude/hooks/`, `.githooks/`) and `tools/guard.py` enforce the rules above. If one blocks you,
tell the owner what you were trying to do instead of working around it.

Before non-trivial work read `docs/ENGINEERING_STATE.md`, and update it at the end. Layer rules are in
`docs/ARCHITECTURE.md`.
