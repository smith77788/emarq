---
name: verify
description: Check a change by really running the MINT bot from a fresh clone, headless, against a fake Telegram API and test data only. Use after every change, before saying it's done or opening a PR.
---
# Verify a change by running it

Tests passing isn't the same as the bot working. This runs the real entrypoint (`start.py`) with a fake Telegram
API, so you see what the bot would send, and nothing reaches real users, the real bot or an exchange.

## 1. Set up (fresh clone, Ubuntu)
```bash
python3 -m venv .venv && . .venv/bin/activate        # Railway uses Python 3.12 (.python-version)
pip install -r requirements.txt -r requirements-ci.txt
sudo apt-get install -y libcairo2 || true             # card rendering, same as nixpacks.toml
python -m playwright install chromium                 # only for admin Mini App UI changes
bash scripts/check.sh
```
If the package index is unreachable, stop here and report the change as unverified. Don't fake the rest.

## 2. Exercise the part you changed
Use test data only: a temp `MINT_DATA_DIR`, a non-existent `DATABASE_PATH`, `LIVE_TRADING_ENABLED=false`,
a fake `BOT_TOKEN` and `TG_API_BASE` pointing at a local fake Bot API. Never use the values from `.env`.

- **Bot handlers, menus, texts, posts, admin commands:** copy the pattern in `tests/test_mint_cutover_smoke.py`.
  It starts a fake Bot API (aiohttp, `/bot{token}/{method}`), runs `python start.py` as a subprocess with the env
  above, queues an update through `getUpdates` and records every `sendMessage`/`sendPhoto`. Write a throwaway
  script (outside the repo, or a test in `tests/` if it's worth keeping) that sends the update your change
  handles, and print what the bot sent back. Wait for `GET /api/health` before sending.
- **Result cards, Profit Studio, report images:** `python tools/profit_studio_gallery.py /tmp/qa` renders every
  theme with synthetic data. Open the PNGs you touched and look at them.
- **Admin Mini App (`mint/web/admin_ui`):** follow `tests/test_mint_result_preview_ui.py`: Playwright, mobile
  viewport 320 and 390, canned `/api/admin/*` answers. Take a screenshot of the screen you changed.
- **Web routes (`mint/web/oauth_app.py`):** with the bot running as above, call the route with `httpx` on `PORT`.
- **Legacy BinoDex App code (`bot/`, `services/`, `webapp/`):** the tests in `tests/` use the `database` fixture from
  `tests/conftest.py`; run the ones for the module you changed and add one for the new behavior.

For each change also try one thing that should fail (wrong input, a non-admin user, an expired link) and show
that it's refused.

`start.py` links `mint/var` to `MINT_DATA_DIR`. When you're done, stop the process and remove that link with
`rm mint/var` (it's only a symlink; it's in `.gitignore`).

## 3. Report
Put in the PR: the `scripts/check.sh` output, what you ran, what the bot sent back (or the screenshot / PNG),
the failure case, and anything you couldn't check.
