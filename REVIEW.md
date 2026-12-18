# Review instructions

Failure in this repo means a user's balance, payout or trade result is wrong, a real trade or real message
goes out that nobody asked for (to users, the channel or an exchange), or one user's data reaches another.
That's always Important.

- A claim about behavior needs a file and a line as evidence.
- If a bug is part of a pattern, say so, so every case gets fixed.
- Money: new code uses `Decimal`, not float; settlements and payouts happen once even when called twice
  (`tests/test_idempotency.py`, `tests/test_money_invariants.py`).
- Admin and owner actions are checked on the server for every call, not only by hiding a button.
- Anything that posts to Telegram on a schedule (`mint/bot/autopilot`, `mint/bot/services/channel_posts.py`, `mint/bot/editor`):
  check it's off by default or behind its flag, and that two loops can't post the same thing.
- Any change to `start.py`, `mint/runtime.py` or `mint/serve.py`: check the legacy monitor and the separate
  MINT database still hold (`tests/test_mint_runtime.py`, `tests/test_mint_cutover_smoke.py`).
- A test deleted, skipped or loosened to get green is Important.
- Skip lockfiles, generated code, `mint/UPSTREAM.json` hashes, and anything CI already checks
  (ruff, `tools/guard.py`, bandit, pip-audit).
- Style and naming are a Nit. Report five of those at most.
- On a new round, review only what changed since your last review.
