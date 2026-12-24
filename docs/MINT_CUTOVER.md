# Owner source cutover (2026-11-30)

The owner requested replacing the BinoDex App bot with the uploaded `mint_code.tar.gz`.
The upload is MINT/Binodex, not a newer version of the Bybit trading engine.
`mint/UPSTREAM.json` records the archive hash and original runtime file hashes.
Only runtime code/assets and the voice transcription helper were imported; previous
server notes, admin identities, credentials, bulk-operation scripts and systemd units
are not deployment inputs.

## Launch and rollback

Railway and Procfile start `python start.py`. Default `BINODEX_RUNTIME=mint` runs
`mint/serve.py`: the uploaded aiogram dispatcher and aiohttp OAuth/payment/wheel web
app share one loop and `$PORT`. The legacy bot is never polled alongside it.
`BINODEX_RUNTIME=legacy` immediately restores the existing `run.py` entrypoint.
Neither launch path deletes the other runtime's database.

- The existing `BOT_TOKEN` is reused as `TELEGRAM_BOT_TOKEN`; conflicting tokens are
  rejected. Telegram `getMe` supplies the actual bot URL, replacing the old bot URL.
- `ADMIN_IDS` and `SUPPORT_USERNAME` feed MINT's admin/support settings when the
  new names are unset. No previous operator's manager or channel is a default.
- `WEBAPP_BASE` derives from `WEBAPP_URL` or Railway's public domain.
- `OAUTH_REDIRECT_URI` defaults to `<WEBAPP_BASE>/oauth/callback`; the exact URL must
  be registered with the owner's Binodex OAuth client.
- `/api/health` returns 200 only after dispatcher startup and a readable MINT DB;
  it reports broker configuration separately. Worker failure exits the process.
- The source's custom emoji registry and keyboard icons remain intact. Code blocks
  in training/session messages were replaced with quotes to avoid copy-code controls.
- Banners omitted from the upload fall back to the existing BinoDex App artwork. The
  optional local Whisper/Claude integrations require their own installations; they
  are not configured as hidden remote services.

## Durable data and cutover barrier

On Railway a volume is mandatory. Default MINT storage is
`<RAILWAY_VOLUME_MOUNT_PATH>/mint-runtime/mint.db`; `mint/var` links to that directory
so FSM, media caches, inbox state and flags survive a restart too. `MINT_DATA_DIR`
and `MINT_DATABASE_PATH` may override these paths only within the volume.

A dedicated Fernet key is written once to `oauth.key` with mode 0600, or supplied by
`TOKEN_ENCRYPTION_SECRET`. Existing encrypted MINT tokens require their original
key; a missing key never triggers silent regeneration. Existing MINT databases get
a consistent, integrity-checked pre-migration backup under `backups/`.

MINT must never share `DATABASE_PATH` with the Bybit database. Before switching,
the launcher checks that database read-only and refuses cutover if any Bybit
position or running session remains. Stop sessions and let positions close while
`BINODEX_RUNTIME=legacy` is active, then switch. No migration, forced close or
balance conversion is performed on Bybit accounts.

## Broker activation and verification limits

The archive contains no private `.env`. `BROKER_CLIENT_ID`, `BROKER_CLIENT_SECRET`,
`PARTNER_API_KEY`/affiliate attribution and the OAuth redirect registration must be
configured for the owner's Binodex application. Telegram onboarding can run without
broker credentials; health `broker_configured` then remains false. Bybit API keys
cannot authenticate Binodex accounts. Real trading stays behind the source's
`LIVE_TRADING_ENABLED=false` default; no real-money operation was performed.

The imported engine retains its upstream binary-option sizing/progression and
legacy float/REAL accounting. Existing Bybit financial-invariant and coverage gates
do not certify that engine's profitability or monetary correctness. This is a
source/runtime integration, not a live-money approval or conversion of the Bybit
features to Binodex. Revalidate broker/demo execution before enabling real trading.

Regression checks cover separate ledgers, token identity conflicts, durable keys,
volume-only storage, original-key recovery, pre-migration backups, open-position
barriers and rollback. An end-to-end local fake Telegram API exercises the actual
entrypoint, `/start`, premium payloads, web assets, unauthorized postback rejection
and graceful SIGTERM. It sends nothing to real Telegram users or broker accounts.

## Validation at publication

`python tools/release_gate.py`: OPEN. All seven gates passed (secret/danger/layer/money
guard, deploy config, Ruff, financial invariants, high-confidence security scan,
full tests with coverage, monetary-module coverage floors). These include the
new isolated-runtime and actual-dispatcher smoke tests. Production broker execution
and actual Telegram premium rendering remain unverified until deployment/live access.


## Supervised coexistence correction

Production logs proved that open Bybit positions blocked the initial cutover.
`mint/serve.py` now starts `legacy_monitor.py` in an isolated interpreter before
allowing coexistence. A database-path readiness handshake is required. This worker
runs only the existing Bybit monitor/reconciliation with `TRADING_HALTED=1`; no
Telegram polling, API server, auto-session launcher or copy worker is started.
Existing positions retain their original TP/SL/expiry rules and ledger. MINT and
Bybit remain on separate databases. Failure of the monitor fails the whole service
and its healthcheck, so an open legacy position is never silently abandoned.
The default standalone preparation barrier still rejects unsupervised open positions.
