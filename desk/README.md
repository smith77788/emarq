# BLACKBOX · Broker Desk

Vendored copy of Binodex's partner terminal [`binodex/broker-web`](https://github.com/binodex/broker-web)
(commit 21ab256), opened from the BLACKBOX bot as a Telegram Mini App («Платформа»). Binodex's own
site breaks inside the Mini App webview; this terminal runs on our domain, so every screen stays inside.

BLACKBOX changes: self-hosted IBM Plex Sans (no build-time Google fetch, Cyrillic included) and
Telegram single sign-on (`src/app/api/auth/telegram`, `src/components/telegram-sso.tsx`): the bot
hands the desk the lead's live access token, never the refresh token.

Railway: a second service from this repo with **Root Directory `desk`** (config in `desk/railway.json`).
Variables: `BROKER_CLIENT_ID`, `BROKER_CLIENT_SECRET`, `BROKER_WS_URL=https://broker-ws.binodex.app`,
`BOT_API_URL=https://<bot domain>`, `DESK_SHARED_SECRET=<same as on the bot>`.
On the bot service: `PLATFORM_APP_URL=https://<desk domain>` and the same `DESK_SHARED_SECRET`.
In the Binodex cabinet add the desk origin and `https://<desk domain>/auth/callback` to the client.

---

# Broker Desk


Partner trading terminal for [Binodex](https://binodex.app). Quotes, binary trades, deposit, withdraw — same market, your desk.

## Setup

1. Partner cabinet → **Broker API** → create a client. Copy `client_id`, `client_secret`, and the WebSocket URL (`https://broker-ws.binodex.app`).

2. Add the origin you will open and `{origin}/auth/callback`. Local example:

   - origin: `http://127.0.0.1:3040`
   - redirect: `http://127.0.0.1:3040/auth/callback`

3. Configure the app:

```
cp .env.example .env.local
```

Fill these in `.env.local`:

```
BROKER_CLIENT_ID=
BROKER_CLIENT_SECRET=
BROKER_WS_URL=https://broker-ws.binodex.app
```

Do not commit `.env.local`.

4. Run:

```
npm i
npm run dev
```

Open `http://127.0.0.1:3040`. Sign in with a Binodex account or an email code.

Production: whitelist your public origin and `{origin}/auth/callback` on the client, then `npm run build && npm start`.

## Deposit and withdraw

The payment form opens through [`@binopartner/pay-sdk`](packages/pay-sdk), a workspace package that `npm run dev` and `npm run build` compile first. The browser gets only a one-time widget session from `/api/widget-session`; the form itself stays in the Binodex iframe.

Broker Desk v1.00

Next.js 16 · React 19 · TypeScript · Tailwind CSS 4 · Socket.IO · [Lightweight Charts](https://tradingview.github.io/lightweight-charts/)
