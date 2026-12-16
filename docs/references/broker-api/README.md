# Broker API — partner integration

REST (JSON) + WebSocket (Socket.IO) for embedding Binodex trading into a
partner's own product. (Team-internal notes — implementation map,
client provisioning, env, deploy — live in `internal.md`.)

**There is no email/password anywhere in the Broker API** — not for
users, not for the partner:

- You create and manage integrations yourself, in your partner cabinet:
  mint a `client_id`/`client_secret` pair, register the `redirect_uri`(s)
  for the sign-in button and the browser `origins` your front-end calls
  from, rotate the secret, or log every user of an integration out at
  once. The secret is shown ONCE at creation and after each rotation —
  store it server-side and never ship it to a browser.
- The Broker API is opened for your account by the Binodex team, and
  trading is a second, separate grant. Until the first is given the
  cabinet answers `403`; until the second, `POST /v1/broker/user/trades`
  and the socket `open_trade` events are refused while everything else
  works.
- Browser calls: `/v1/broker/*` and the WS endpoint accept requests from
  the origins you registered — anything else is blocked by CORS. Calls
  with no `Origin` (your backend) are unaffected.
- Users only ever sign in through the **"Sign in with Binodex"** button
  (OAuth authorization-code flow, below). A user who has no Binodex
  account yet registers on the platform inside the same flow, and that
  registration is attributed to YOU — the client it happened in decides,
  so a missing `ref` on your button cannot lose the lead. Add `ref=<your
link code>` when you want the signup credited to a specific campaign
  rather than to your main link; a code belonging to another partner is
  ignored. An account that already existed keeps the attribution it was
  registered with — signing into your app never moves a trader.

Notes on the data model:

- The user is identified by the token; payloads carry the public numeric
  user id once (`id`) and never repeat it.
- Real vs demo is carried by the endpoint / event name alone — there is
  no per-account handle to pass around.

## Start in 1 minute

A ready partner terminal already exists: **Broker Desk**. Three steps
and you have local sign-in, email OTP, and a trading screen on your
clients.

1. In the partner cabinet, open **Broker API** and create a client.
   Copy `client_id` and `client_secret`. Register:
   - redirect URI `http://127.0.0.1:3040/auth/callback`
   - origin `http://127.0.0.1:3040`
2. In `broker-web`, fill in its configuration from the client you just
   created — Broker Desk ships with a sample file listing every key it
   needs. Origin and redirect must match the client exactly, and the
   secret stays on the server.
3. `npm i && npm run dev` — open `http://127.0.0.1:3040`.

![Broker Desk sign-in](sign-in.png)

Broker Desk v1.00 — email, then a one-time code.

The rest of this document is the API itself — OAuth, tokens, widgets,
trading — if you are building your own product on the same contract.

## Basics

- Every response is `application/json`; errors always look like:

```json
{ "error": { "message": "...", "details": {} } }
```

- Naming: **every field is snake_case** — deliberately distinct from the
  main Binodex API (camelCase), and identical in style to the standard
  OAuth 2.0 (RFC 6749) fields (`access_token`, `expires_in`, …), so the
  whole surface is one uniform convention.
- Currency: a user's account is kept in `USD`, `EUR`, `UAH` or `RUB`. On
  a USD account every amount here is USD and nothing below applies. Any
  other account shows `currency` on its balance
  ([GET `/v1/broker/user`](#get-v1brokeruser-bearer--user-access-token)),
  and then:
  - **balances and the money you send are in the account's currency** by
    default — a binary stake (`amount`), futures `collateral`, a
    prediction buy `amount` — so a balance and a stake always agree;
  - **to send dollars instead, add `"currency": "USD"`** to that trading
    action. We convert at our rate, the same one the trade records. Naming
    the account's own currency is the default, checked: if the user has
    switched currency since you last read it, the action is refused with
    `field: "currency"` instead of being read in the new one. Any other
    currency is refused the same way;
  - **binary trades and futures positions report USD** — `amount`,
    `potential_profit`, `profit`, `margin`, PnL, funding — at the rate
    fixed when the trade or position opened, with the account's own
    figures beside them (`currency`, `rate`, `amount_local`,
    `potential_profit_local`, `profit_local`, `margin_local`);
  - **predictions** keep every figure in the account's currency — a
    winning share pays 1 unit of it;
  - **the forex account** reports in the account's currency, with
    `currency` and `usd_rate` beside it;
  - **payments** (`sum`, `total`) are USD.
- Time: every timestamp is a plain **ms epoch** integer, in both
  directions (candles, ticks, trade events, expiry).

- Rate limits: two independent budgets. A **per-IP request budget**
  covers every REST call (`429` with the usual error envelope) — a
  server-to-server integration sends its whole user base from one
  address, so list your egress IPs on the client itself: partner
  cabinet → **Broker API → Настроить → IP без лимитов**, one address
  per line, exact addresses (a range like `10.0.0.0/8` is refused). A
  new address takes effect within a minute, no deploy. The exemption
  covers `/v1/broker/*` and the email-OTP endpoint, nothing else, and
  it removes a request BUDGET only — the client secret and the bearer
  token are still required. The **per-user trade budget** (10 / 5s,
  100 / 60s) is never lifted — it is per end user, shared with the main
  site, and applies on REST and WebSocket alike.
- Authorization: `Authorization: Bearer <token>`, **header only**
  (`?token=` is not accepted).
- Access tokens live 7 days (`expires_in`), refresh tokens 90 days and
  are single-use — see **Token lifecycle** below.

## OAuth — "Sign in with Binodex"

Authorization-code flow without a consent screen. The full contract of
the platform's bridge page is in `oauth-fe-bridge.md`. The partner
receives a `client_id` / `client_secret` and registers exact
`redirect_uri`s in the cabinet — they are matched exactly.

1. The button on the partner's resource links to
   `https://<platform>/oauth/authorize?client_id=..&redirect_uri=..&state=..[&ref=<partner link code>][&response_mode=web_message]`.
   Omit `response_mode` (or set `query`) for the default redirect.
2. With a live user session the platform either redirects to
   `<redirect_uri>?code=<one-time code>&state=<state>`, or — for
   `response_mode=web_message` — posts `{ type: "binodex-oauth:code",
code, state }` to the opener at the origin derived from the
   registered `redirect_uri`. The code lives 120 seconds, is single-use,
   and is bound to both `client_id` and `redirect_uri`.
3. The partner's backend exchanges the code server-to-server:

### POST `/v1/broker/oauth/token`

```json
{
  "grant_type": "authorization_code",
  "code": "...",
  "client_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "client_secret": "...",
  "redirect_uri": "https://partner.example.com/auth/callback"
}
```

→ `200`:

```json
{
  "access_token": "...",
  "refresh_token": "...",
  "token_type": "Bearer",
  "expires_in": 604800,
  "user": {
    "id": 123456,
    "email": "user@example.com",
    "country": "DE",
    "nickname": "Binodex-123456",
    "is_verified": false,
    "is_partner_client": true,
    "level": { "code": "diamond", "rank": 5 },
    "restrictions": {
      "is_islamic_account": false,
      "can_trade": true,
      "assets_disabled": { "otc": false, "market": false, "list": [] }
    }
  },
  "avatar": null
}
```

`level` is the account tier: `code` is the tier the user sees on the
platform — `demo` `member` `standard` `pro` `expert` `diamond` — and
`rank` is its position in that ladder (0…5), so tiers can be compared
without hard-coding the order.

`is_partner_client = true` when the user is attributed to the partner
owning this OAuth client. Errors: `401` — invalid client credentials
(the code is NOT burned); `400` — invalid/expired/replayed code or
`redirect_uri` mismatch (the code IS burned), `Unsupported grant_type`.

## Deposit / withdraw widget

Do not put `user_id`, sessions, or tokens in the iframe URL. Your
backend mints a 60-second one-time bootstrap session with the user's
Broker access token, then the parent page hands it to the iframe
through `postMessage`.

If the user has turned on "withdrawals only with 2FA", the withdraw widget
asks for a 6-digit authenticator code before submitting. Custom clients calling
`POST /v1/withdrawal` directly must send it as `code`; see
[withdrawal-2fa.md](../withdrawal-2fa.md) for the field and the `2FA*` error
reasons.

### POST `/v1/broker/widget-sessions`

```json
{
  "origin": "https://partner.example.com",
  "mode": "deposit",
  "user_ip": "203.0.113.7"
}
```

`Authorization: Bearer <broker_user access token>`. `origin` must be
registered on that client. `user_ip` is optional: the end user's current IP
as your backend sees it. Anything that is not an IP address is a 400.

```json
{
  "session": "wss_...",
  "expires_in": 60,
  "widget_url": "https://binodex.app/embed/pay?mode=deposit&client_id=bci_...",
  "widget_origin": "https://binodex.app",
  "region": "global",
  "geo": "global",
  "widget_origins": ["https://binodex.app", "https://app.binodex.org"],
  "api_base": "https://api.binodex.app/v1",
  "api_bases": ["https://api.binodex.app/v1", "https://api.binodex.org/v1"],
  "pay_api": true
}
```

`widget_url` is the platform domain for the user's region: `user_ip` when
given, otherwise the IP of the user's last sign-in. Pass the END USER's IP,
never your server's. A user in Russia gets the RU domain, everyone else the
global one. Put it in the iframe `src` as is (append `lang` / `theme` if
needed) and check `event.origin` against `widget_origin`. If the lookup
cannot decide within 1.5 s the global domain is returned and `geo` is
`unknown`. The host fields are absent only when no platform domain is
configured; fall back to your fixed URL then.

`region` is the region of the host returned (`ru` or `global`, as before);
`geo` is what the lookup concluded about the user: `ru`, `global`, or
`unknown` when the country could not be resolved — the SDK then probes both
hosts. `widget_origins` and `api_bases` list every regional host, preferred first and
in the same order; `widget_origin` / `api_base` are their first entries. Both
API hosts accept the same widget token. `pay_api` says whether the frameless
Pay API (`/v1/broker/pay/*`) is available. Relay the whole response to your
page unchanged.

Recommended order: mint the session first, then create the iframe from
`widget_url`, and answer the iframe's `ready` with the session you already
hold. The session lives 60 s; if `ready` comes later, mint a new one.

Embed with a fixed domain (legacy, still supported):

```
https://<platform>/embed/pay?mode=deposit&client_id=bci_...
```

Handshake: iframe posts `{ type: "binodex-embed:ready" }`; parent posts
`{ type: "binodex-embed:init", session }` to `iframe.contentWindow` with
the platform origin. Verify `event.origin` and
`event.source === iframe.contentWindow`. On
`binodex-embed:reauth-required`, mint a new session and send `init`
again. Never trust credited amounts from events — refresh balances via
API.

The iframe redeems the session for a 15-minute payment-only token. That
token cannot trade, cannot refresh, and cannot be used on the other
mode's routes. `POST /v1/broker/widget-sessions/redeem` answers
`{ access_token, token_type, expires_in }`; called from the session's own
origin (the frameless SDK) it adds `expires_at`, `pay_api` and the same host
fields as the session. Called from a browser, its `Origin` must be a platform
origin or the session's own origin, otherwise it is the usual 401.
The iframe reads the user's trading balance through
`GET /v1/payments/balance` → `{ available, held, total, currency }` —
the same ledger figures `GET /v1/broker/user` reports under `real`.

Appearance (logo, accent, light/dark, backdrop) is configured once in
the partner cabinet and served to the iframe by
`GET /v1/broker/widget-config`. `background_color` is either a hex
colour or `transparent`; `transparent` drops the widget's own backdrop
so your page shows through the iframe — set `background: transparent`
and `allowtransparency` on the `<iframe>` for it to be visible.

The same response carries `origins` — your own origin echoed back when
you registered it on the client, and an empty array otherwise. From a
browser nothing extra is needed: the `Origin` header the browser sends
is what we match on. A server-side caller has no such header and must
pass `?origin=<https://your.site>` explicitly. Only the asking origin is
ever echoed — the endpoint is public, so it never lists what else a
client has registered.

## Headless email-OTP auth (alternative to the button)

For flows where the user types their email ON YOUR resource instead of
being redirected: your backend relays the email with your client
credentials, Binodex emails a one-time code, and a correct
code signs the user in — or registers them, attributed to your partner
account — returning the same token pair + `user` object as the OAuth
code exchange. Server-to-server only: your `client_secret` must never
reach a browser, so both calls go through your backend.

### POST `/v1/broker/user-auth/email/send-code`

```json
{
  "client_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "client_secret": "...",
  "email": "user@example.com",
  "ip": "203.0.113.7"
}
```

`ip` is optional, on both calls: the END USER's IP as your backend sees it,
never your server's. A user who did not exist yet is registered at `login`
with that IP, and their country is taken from it; without it both come from
your server's address. Anything that is not an IP address is a `400`.

→ `200 { "status": true }`. Repeated sends within 30s are collapsed (the
previous code is still valid). `400` — `ip` is not an IP address;
`401` — invalid client credentials;
`429` — `{ "field": "rate_limit" }`: too many requests from your
address, or too many codes requested for this one mailbox within the
hour — back off and retry later; `502` — upstream mail delivery failed.

### POST `/v1/broker/user-auth/email/login`

```json
{
  "client_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "client_secret": "...",
  "email": "user@example.com",
  "code": "123456",
  "partner_code": "my-campaign",
  "ip": "203.0.113.7"
}
```

`partner_code` is optional: one of YOUR OWN link codes (a campaign or
your main/mobile trader link) to pin a NEW user's attribution to a
specific campaign. Codes belonging to another partner are rejected
(`400`). Omitted → the client's default campaign, else your main link.
Ignored for users who already have an account.

→ `200` — exactly the `/oauth/token` response shape (`access_token`,
`refresh_token`, `token_type`, `expires_in`, `user`, `avatar`). A user
who didn't exist yet is created on the spot and `is_partner_client` will
be `true`. Errors: `400` — invalid/expired code, foreign
`partner_code` or an `ip` that is not an IP address (these two leave the
code unspent); `401` — invalid client credentials; `403` — the account
exists but is blocked.

### POST `/v1/broker/user-auth/refresh`

```json
{ "refresh_token": "..." }
```

→ `200` — a fresh pair, same shape as a login minus the `user` object:
`{ access_token, refresh_token, token_type, expires_in }`.
`401` — the refresh token is invalid, expired, already used, or the user
/ client is no longer allowed (see below).

## Token lifecycle

**Access token — 7 days, stateless.** Signed (HS512) and checked by
signature alone; it is not stored anywhere and cannot be revoked
individually. It is deliberately long because this is a server-to-server
API — the token never reaches a browser — so hourly refreshes would be
pure churn. What bounds a compromised one is that every request re-reads
the live state: a banned or frozen user, a deactivated client and a
revoked trading grant are refused within ~30s regardless of a valid
signature. Treat the token as a secret of the same weight as your
`client_secret`: keep it server-side, never log it.

**Refresh token — 90 days, single-use, rotating.** Only its SHA-256 is
stored, so a database dump does not yield usable tokens. Each call:

1. the presented token is verified, then **atomically consumed** —
   from that moment it is dead;
2. a brand-new pair is issued: a fresh 7-day access token and a fresh
   refresh token with a **new 90-day window**;
3. the user is re-loaded (deleted / banned / frozen ⇒ `401`) and the
   client is re-checked (`isActive` ⇒ `401`).

So a client that refreshes at least once every 90 days stays signed in
indefinitely; one that goes quiet for 90 days has to send the user
through the sign-in flow again. There is no separate absolute cap.

**Reuse is treated as theft.** Tokens issued from one login form a
_family_. Presenting a refresh token that was already rotated — which
happens if someone replayed a stolen copy, or if two of your processes
refresh the same token concurrently — revokes **the entire family**:
the attacker's token and yours both stop working, and the user must
sign in again. Practical consequence: refresh from ONE place, and
persist the new refresh token before using it.

Recommended handling: keep the pair server-side, refresh lazily on the
first `401` (or proactively a few hours before `expires_in` elapses),
and treat a `401` from the refresh endpoint as "session over — start the
sign-in flow again", never as something to retry.

## Market data (public — no token required)

### GET `/v1/broker/pairs/binary`

Binary-tradable pairs — same rows as the WS `common.assets_list`:

```json
[
  {
    "id": 66,
    "symbol": "EURUSD",
    "is_otc": true,
    "type": "currency",
    "digits": 5,
    "payout": 92,
    "max_payout": 92,
    "min_timeframe": 15,
    "max_timeframe": 3600,
    "scheduled_until": 0
  }
]
```

### GET `/v1/broker/pairs/futures`

Futures-tradable pairs (leverage trading; OTC assets are never futures).

> **WE DO NOT DISTRIBUTE FUTURES QUOTES THROUGH THIS API.** `GET /chart`
> and the realtime price stream both REFUSE a futures `asset_id` (`400` /
> dropped from the subscribe ack) — that is unchanged and deliberate. Our
> prices reach you only as the `entry_price`, `exit_price` and
> `liquidation_price` on the positions themselves.
>
> **Take the chart and the live quotes from Bybit, category `linear`** —
> the USDT perpetuals. That is not a suggestion of a comparable venue: it
> is the SAME feed our futures engine prices on, so your ticket, your
> chart and our fills, funding and liquidations all move off one book.
> Any other source will disagree with us at exactly the moments that
> matter. See the mapping note below.
>
> Futures TRADING is available — over the WebSocket only, and behind the
> same opt-in grant as binary. See [Futures](#futures) below.

```json
[
  {
    "id": 91,
    "symbol": "BTC",
    "type": "cryptocurrency",
    "digits": 2,
    "tick_size": "0.01",
    "max_leverage": 125
  }
]
```

Futures assets trade 24/7, so this list carries no `scheduled_until`.

**Mapping our `symbol` to a Bybit linear symbol.** Ours is the BARE
TICKER (`BTC`, `ETH`, `SOL`); Bybit's is that ticker plus the quote
currency:

```
BTC   →  BTCUSDT       // https://api.bybit.com/v5/market/tickers?category=linear
ETH   →  ETHUSDT       // wss://stream.bybit.com/v5/public/linear
```

One exception, and it is the only one: pairs quoted on a MULTIPLIER carry
the factor as a PREFIX for us and as a SUFFIX on Bybit —

```
1000SHIB   →  SHIB1000USDT
1000PEPE   →  PEPE1000USDT
```

So the rule is `<symbol>USDT`, and when that 404s on Bybit, move a leading
`1000` / `10000` / `100000` / `1000000` to the end of the ticker and retry.
Resolve it ONCE at startup and cache it — do not derive it per tick.

Remember that `symbol` is display-only here: identity is the numeric `id`,
and every request and event references assets by `asset_id`.

### GET `/v1/broker/chart`

Candles for an asset from `GET /pairs/binary` or an instrument from
`GET /pairs/forex` (metals, indices, oil and gas included). A futures asset
id is refused with `400` even though it appears in `GET /pairs/futures` —
see the note there.
Query params:

| Param        | Required | Meaning                                                     |
| ------------ | -------- | ----------------------------------------------------------- |
| `asset_id`   | yes      | numeric asset `id` from the pair lists                      |
| `interval`   | yes      | `1s 5s 15s 30s 1m 5m 15m 30m 1h 4h 1d 1w 1M` (also `250ms`) |
| `start_time` | yes      | window start, ms epoch                                      |
| `limit`      | no       | bars to return, default 500, max 5000                       |

→ `200` — an array of compact candle tuples in the FIXED order
`[time, open, high, low, close]`, where `time` is the bucket start in ms
epoch:

```json
[
  [1753448100000, 1.14561, 1.14602, 1.14544, 1.14577],
  [1753448160000, 1.14577, 1.14631, 1.1457, 1.14612]
]
```

These are the exact candles the platform chart draws, and the chart price
is also the settlement price — what you plot is what trades settle on.

**The last tuple is the bucket IN PROGRESS**, like an exchange `/klines`:
re-request and you get the same `time` back with updated high / low /
close until the bucket closes and a new one appears. So treat the final
element as mutable — replace by `time`, don't append — and expect it to
be absent when the bucket has no ticks yet. `1w` and `1M` are the two
exceptions: those return closed candles only. Between polls, the
`price.update` WebSocket stream is the finer source for that same right
edge.

## User methods

### GET `/v1/broker/user` (Bearer = user access token)

The account snapshot — identity, tier, trade bound, both balances:

```json
{
  "id": 123456,
  "level": { "code": "diamond", "rank": 5 },
  "min_trade_amount": 1,
  "real": { "available": 100.0, "held": 5.0, "total": 105.0 },
  "demo": { "available": 10000, "held": 0, "total": 10000 }
}
```

Each side (`real`, `demo`):

- `available` — free to spend on new trades;
- `held` — locked in open trades (released on settle);
- `total` — `available + held`.

The three are in the account's currency — USD on a USD account, which
carries nothing more. An account in another currency also carries:

```json
"real": {
  "available": 9125.0,
  "held": 456.25,
  "total": 9581.25,
  "currency": "RUB",
  "rate": 91.25,
  "usd": { "available": 100.0, "held": 5.0, "total": 105.0 }
}
```

- `currency` — the account's currency: `EUR`, `UAH` or `RUB`;
- `rate` — our rate, units of `currency` per 1 USD;
- `usd` — the same three figures in USD: the account's ÷ `rate`.

The rate values a balance, so the `usd` figures move with it even while the
balance does not. It is not the rate a deposit or a withdrawal converts at.
In the rare case that we hold no rate for the currency at all, `rate` and
`usd` are `null`.

- `min_trade_amount` — the only per-trade bound, in USD; the upper limit
  is the balance itself. A stake in another currency must be worth at
  least this much at our rate.

This is byte-identical to the WS `user.data` push, so REST-only and
socket clients render the same screen.

### POST `/v1/broker/user/demo/topup` (Bearer = user access token)

Tops up the user's demo account so he can keep practising without leaving
your product. The same two buttons as on Binodex itself, on the same rules:
**refill** (no body) and **top up by an amount** (`{"amount": …}`).

#### Refill — no body

- allowed only while the demo `total` (`available + held`) is **≤ 10 USD**;
- the demo `available` is brought up to **exactly 10 000 USD** — the
  difference is credited, nothing is added on top;
- at most once every **10 minutes** per user (shared with the Binodex
  site — a refill there counts here too).

Both bounds are USD. On a non-USD demo account they are converted at our
rate, and `credited` — like the balance — is in the account's currency.

```bash
curl -X POST https://<api-host>/v1/broker/user/demo/topup \
  -H "Authorization: Bearer $USER_ACCESS_TOKEN"
```

#### Top up by an amount — `{"amount": 5000}`

- `amount` — a JSON number in the demo account's **currency**, at most
  2 decimals, between `min_amount` and `max_amount` from
  [`GET /v1/broker/user/demo/limits`](#get-v1brokeruserdemolimits-bearer--user-access-token);
- exactly `amount` is credited, whatever the balance is — no 10 USD
  threshold here;
- `available + held` after it must not exceed `max_balance`;
- at most once every **10 seconds** per user (shared with the site's own
  "top up by amount"; it is separate from the refill's 10 minutes).

```bash
curl -X POST https://<api-host>/v1/broker/user/demo/topup \
  -H "Authorization: Bearer $USER_ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"amount": 5000}'
```

#### Response (both)

→ `200`

```json
{
  "credited": 9996.5,
  "demo": { "available": 10000, "held": 0, "total": 10000 }
}
```

`demo` has the same shape as in `GET /v1/broker/user`. A connected socket
also receives `user.demo.update_balance` with the new figures.

Errors (`details.code` is stable — branch on it, not on `message`):

| Status | `details`                                                                                                     | Meaning                                                   |
| ------ | ------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| `400`  | `{ "code": "DEMO_BALANCE_LIMIT_EXCEEDED", "threshold": 10 }`                                                  | refill: demo `total` is above 10 USD                      |
| `400`  | `{ "code": "DEMO_TOPUP_AMOUNT_OUT_OF_RANGE", "min_amount": 10, "max_amount": 100000, "currency": "USD" }`     | amount: outside the limits                                |
| `400`  | `{ "code": "DEMO_BALANCE_MAX_EXCEEDED", "max_balance": 100000, "available_to_add": 4200, "currency": "USD" }` | amount: `total` would pass `max_balance`; what still fits |
| `400`  | `{ "field": "amount" }`                                                                                       | amount: not a positive number, or more than 2 decimals    |
| `429`  | `{ "code": "DEMO_TOPUP_COOLDOWN", "retry_after": 412 }`                                                       | too soon (10 min refill / 10 s amount); seconds to wait   |
| `404`  | `{ "code": "DEMO_TOPUP_DISABLED" }`                                                                           | demo top-up is switched off — hide the buttons            |
| `401`  | —                                                                                                             | missing / expired / revoked token                         |

An API host that predates this endpoint answers `404` as well, without
`details.code` and not necessarily with a JSON body — treat every `404`
here as "not available". An API host that predates the `amount` mode
ignores the body and runs a refill — check `GET /v1/broker/user/demo/limits`
first: a `404` there without `details.code` means "refill only".

Typical client: show the "Refill demo" button only when
`demo.total <= 10` (from `GET /v1/broker/user` or the socket), call this
endpoint, on `429` disable the button for `retry_after` seconds and on
`404` hide it:

```ts
async function topUpDemo(accessToken: string, amount?: number) {
  const res = await fetch(`${API}/v1/broker/user/demo/topup`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${accessToken}`,
      'Content-Type': 'application/json',
    },
    body: amount === undefined ? undefined : JSON.stringify({ amount }),
  })
  if (res.status === 404) return { ok: false, unavailable: true }
  const body = await res.json()
  if (res.ok) return { ok: true, demo: body.demo }
  const { code, retry_after } = body.error.details ?? {}
  if (code === 'DEMO_TOPUP_COOLDOWN') return { ok: false, retryIn: retry_after }
  if (code === 'DEMO_BALANCE_LIMIT_EXCEEDED') return { ok: false, notYet: true }
  throw new Error(body.error.message)
}
```

### GET `/v1/broker/user/demo/limits` (Bearer = user access token)

The bounds of "top up by an amount" for this user's demo account — the
same figures the site's top-up window shows, in the account's currency
(the USD values converted at our rate and rounded to whole units):

```json
{
  "currency": "USD",
  "min_amount": 10,
  "max_amount": 100000,
  "max_balance": 100000,
  "presets": [1000, 5000, 10000, 50000]
}
```

`presets` are the quick-pick buttons the site shows. `404 DEMO_TOPUP_DISABLED`
while demo top-up is switched off.

### GET `/v1/broker/user/payments/summary` (Bearer = user access token)

Lifetime funding totals — everything the user has ever deposited and
withdrawn, in USD — and his most recent deposit:

```json
{
  "deposits": { "count": 8, "total": 1250.5 },
  "withdrawals": { "count": 2, "total": 400.0 },
  "last_deposit": { "sum": 200.0, "timestamp": 1756296000000 }
}
```

Use this, not the balance, for status / tier mechanics: a user who
deposited $5 000 and lost it reads a `$0` balance, which is
indistinguishable from a user who never funded at all.

- `last_deposit.timestamp` is a ms epoch, like every other one here;
  `sum` is that one deposit's amount;
- `last_deposit` is `null` — present, not omitted — when the user has
  never deposited;
- real-money only — the demo account has no payments;
- completed transactions only, so a pending deposit appears once it
  actually credits;
- the row set is exactly the history the user sees in his own account,
  so the numbers reconcile against what he can check himself.

There is no separate "count of deposits" endpoint — `count` here is it.

### GET `/v1/broker/user/payments` (Bearer = user access token)

The rows behind those totals — the **newest 20 deposits and the newest 20
withdrawals**, each list newest first:

```json
{
  "deposits": [{ "id": 84021, "sum": 200.0, "timestamp": 1756296000000 }],
  "withdrawals": [{ "id": 83550, "sum": 50.0, "timestamp": 1756036800000 }]
}
```

- `id` is `payment_id` — the same id the deposit / withdrawal postbacks
  carry, so a row here and a postback about it are the same object;
- `sum` is USD, `timestamp` a ms epoch, like everywhere else here;
- the cap is **per side**: 25 withdrawals never push the deposits out of
  the response;
- same row set as the summary above (completed, real money, exactly the
  history the user sees in his own account), so the lists always add up to
  the totals beside them;
- no paging — this is a "what has he been doing lately" endpoint, not an
  archive. Ask if you need one.

### GET `/v1/broker/user/payments/:payment_id` (Bearer = user access token)

One payment of the user by its `payment_id`, in any status — the server-side
check behind a client-side "credited" hint or a postback:

```json
{
  "id": 84021,
  "type": "deposit",
  "status": "completed",
  "sum": 200.0,
  "timestamp": 1756296000000
}
```

- `type` is `deposit` or `withdrawal`; `status` is one of `pending`,
  `processing`, `completed`, `failed`, `cancelled`, `refund_pending`,
  `refunded`;
- a payment of another user, one hidden from the user's own history, or an
  unknown id is `404`;
- grant nothing on a browser event alone — read the payment here first.

### GET `/v1/broker/user/trades` (Bearer = user access token)

Open positions and settled history. The socket only tells you what
happened while it was connected — this is how you rebuild state after a
reconnect, and how you render a history screen.

| Param     | Default  | Meaning                                   |
| --------- | -------- | ----------------------------------------- |
| `status`  | `closed` | `open` (live positions) or `closed`       |
| `is_demo` | both     | `true` / `false` to narrow to one account |
| `limit`   | 50       | 1…200                                     |
| `offset`  | 0        | for paging, newest first — see below      |

"Newest" means newest **settled** for `status=closed` and newest
**opened** for `status=open`. For history that is the order you want
after a reconnect: a long trade opened before a burst of short ones
settles last, and it is on the first page.

```json
{
  "trades": [
    {
      "id": 4521907,
      "asset_id": 66,
      "action": "up",
      "amount": 200,
      "payout": 92,
      "profit": 184,
      "open_price": 1.14561,
      "open_timestamp": 1753448177737,
      "close_price": 1.14577,
      "close_timestamp": 1753448182255,
      "is_demo": false
    }
  ]
}
```

Rows are the SAME objects the socket delivers — `status=open` returns
the `open_trade.success` shape (with `potential_profit`, no
`close_price`), `status=closed` the `close_trade.success` one (with the
realized `profit`). The one addition is `is_demo`, because this list can
mix both accounts while a WS event carries the account in its name.

### POST `/v1/broker/user/trades` (Bearer = user access token)

Open a binary trade over REST. Same stake and expiry rules as the
socket `user.<mode>.open_trade` events. Use this when you do not have a
Socket.IO connection — the broker socket is a separate endpoint and is
not exposed on every API host.

`is_demo` is required on the body. REST has one URL for both accounts;
the socket picks the account by event name instead.

| Field             | Required | Meaning                                                                                           |
| ----------------- | -------- | ------------------------------------------------------------------------------------------------- |
| `asset_id`        | yes      | numeric id from the pair lists                                                                    |
| `amount`          | yes      | stake, in the account's currency unless `currency` says otherwise; worth ≥ `min_trade_amount` USD |
| `currency`        | no       | `USD` to send the stake in dollars; the account's own currency to assert it                       |
| `action`          | yes      | `up` or `down`                                                                                    |
| `duration`        | one of   | seconds from now                                                                                  |
| `close_timestamp` | one of   | exact expiry, ms epoch                                                                            |
| `is_demo`         | yes      | `true` / `false`                                                                                  |

Exactly one of `duration` or `close_timestamp`. Sending both or neither
is `400`.

```json
{
  "asset_id": 66,
  "amount": 200,
  "action": "up",
  "duration": 15,
  "is_demo": true
}
```

→ `200` — the same object as `open_trade.success`, plus `is_demo`:

```json
{
  "id": 4521907,
  "asset_id": 66,
  "action": "up",
  "amount": 200,
  "payout": 92,
  "potential_profit": 184,
  "open_price": 1.14585,
  "open_timestamp": 1753448136045,
  "close_timestamp": 1753448151045,
  "is_demo": true
}
```

Errors use the usual `{ "error": { "message": "...", "details": { "field": "..." } } }` envelope:

- `400` — `field` ∈ `is_demo | asset_id | amount | currency | action | duration | close_timestamp`
- `403` — `{ "field": "trading" }` — trading is not granted for this
  partner and `client_id` (see the opt-in note under **Trading**)
- `404` — this API host does not have the open-trade route yet. `GET`
  on the same path is older and can still return history. Ask for an
  exchange deploy that includes `POST /v1/broker/user/trades`.
- `429` — `{ "field": "rate_limit" }` — same per-user budget as the
  platform (10 / 5s, 100 / 60s)

### GET `/v1/broker/user/futures/positions` (Bearer = user access token)

The live futures book: OPEN positions plus every still-pending order
(standalone limit opens and resting limit-closes). The same rows the
socket pushes as `user.<mode>.futures.positions` right after `user.auth`.

| Param     | Default | Meaning                                   |
| --------- | ------- | ----------------------------------------- |
| `is_demo` | both    | `true` / `false` to narrow to one account |

```json
{
  "positions": [
    {
      "id": 56287,
      "asset_id": 91,
      "side": "long",
      "status": "open",
      "margin_type": "isolated",
      "amount": 5,
      "margin": 50,
      "leverage": 10,
      "entry_price": 100,
      "exit_price": 0,
      "liquidation_price": 90.5,
      "tp": 120,
      "sl": 95,
      "tp_percent": 100,
      "sl_percent": 100,
      "funding_paid": 0.12,
      "realized_pnl": 0,
      "open_timestamp": 1753448136045,
      "update_timestamp": 1753448200000,
      "is_demo": false,
      "orders": []
    }
  ],
  "orders": []
}
```

- `amount` is position SIZE in base units — the unit `futures.close` takes.
- `entry_price` is the SIZE-WEIGHTED average, not the first fill: add to a
  position and it moves. PnL is computed against this number.
- `liquidation_price` is `null` when there is none to show (a CROSS
  position before its first account-wide recompute).
- `tp` / `sl` are the live trigger prices; `tp_percent` / `sl_percent` are
  how much of the position each one closes (`100` = all of it).
- `realized_pnl` is what partial closes have already booked. The rest is
  still open risk.
- `orders` on a position are its still-pending children (TP / SL /
  limit-close). The TOP-LEVEL `orders` array is the other kind: pending
  limit OPENS, which have no position yet and carry `position_id: null`.

### GET `/v1/broker/user/futures/orders` (Bearer = user access token)

Settled futures history — one row per CLOSING leg, newest first. A
partially-closed position produces several legs and each is its own row.

| Param     | Default | Meaning                                   |
| --------- | ------- | ----------------------------------------- |
| `is_demo` | both    | `true` / `false` to narrow to one account |
| `limit`   | 50      | 1…200                                     |
| `offset`  | 0       | for paging, newest first                  |

```json
{
  "orders": [
    {
      "id": 53970,
      "position_id": 56287,
      "asset_id": 91,
      "side": "long",
      "type": "market",
      "status": "filled",
      "margin_type": "isolated",
      "amount": 5,
      "price": 101.4,
      "limit_price": null,
      "leverage": 10,
      "margin": 50,
      "commission": 0.05,
      "profit": 6.9,
      "is_closing": true,
      "trigger": "tp",
      "timestamp": 1753448300000,
      "is_demo": false
    }
  ]
}
```

- `profit` is the REALIZED result of that leg.
- `trigger` says what ended it: `tp | sl | liquidation | limit_close`, or
  `null` when the trader closed it himself.

### Prediction markets — catalog (public — no token required)

Events and markets mirrored from Polymarket (everything except crypto-price
markets). An **event** holds **markets**; every market is a binary question
with two outcomes, indexed `0` / `1` — their labels are in `outcomes`
(`["Yes","No"]`, `["Over","Under"]`, team names…). Prices are
**probabilities 0..1**; a share of the winning outcome pays **1** at
resolution.

`neg_risk: true` = a mutually exclusive group (exactly one market resolves
to outcome 0 — a nominee, or a match where «Draw» is a market of its own).
Otherwise the markets are independent (a date or threshold ladder), and
their probabilities do not add up to 100%.

**Language — `lang`.** Both catalog endpoints take `?lang=` (`ru`, `de`,
`es`, `fr`, `hi`, `tr`, `it`; a region suffix is ignored — `ru-RU` = `ru`)
and then answer the event `title` and each market's `question` / `title` —
children's included — in Polymarket's own translation.

Outcome labels: `outcomes` stays English (the same two labels as without
`lang`), and every market gains `outcomes_localized` — the same two labels,
same order (index `0` / `1`), in the requested language. The fixed words
(`Yes` / `No`, `Over` / `Under`, `Up` / `Down`, `Draw`, `Tie`, `Higher` /
`Lower`, `Odd` / `Even`) come from a built-in dictionary; names (teams,
players, candidates) in Polymarket's own translation, English while there is
none. `outcomes_localized` is present only with a supported `lang`. Orders
still name the outcome by its index, never by a label.

```json
{
  "id": 559653,
  "question": "Выиграет ли Александрия Окасио-Кортес…?",
  "title": "Александрия Окасио-Кортес",
  "outcomes": ["Yes", "No"],
  "outcomes_localized": ["Да", "Нет"]
}
```
What is NOT translated: `description` (the rules; Polymarket does not
translate them), `tags` (slugs, not labels), and a sports game's lines
(`sports_market_type` not `null`) keep their English `question` / `title`.
Without `lang`, or in a language not listed (`en`, `uk`, …), everything is
English and `outcomes_localized` is absent, as before.

A text with no current translation is answered in English and fetched in
the background — an outcome name included; such a response carries
`"i18n_pending": true` (absent otherwise) — read it again in a few seconds. With `lang`, the `q` search
also matches words of the translation (`q=ФРС&lang=ru`).

#### GET `/v1/broker/predict/events`

Query: `tag` (e.g. `sports`, `politics`), `q` (search: every word must
appear somewhere in the event — its title, a tag, a market, the league or a
team), `view` (`all` | `live` | `new` — listed in the last 3 days |
`ending` — ends within 24 hours), `sort` (`volume24h` | `volume` |
`liquidity` | `endDate` — events past their end after the rest | `newest` —
by listing date), `limit` (≤ 60), `offset`, `lang` (see above). `new` and `ending` leave out
games that are over, and sort by listing date / deadline whatever `sort`
says.

```json
{
  "total": 1834,
  "events": [
    {
      "id": 30829,
      "slug": "democratic-presidential-nominee-2028",
      "title": "Democratic Presidential Nominee 2028",
      "neg_risk": true,
      "tags": ["politics", "elections"],
      "status": "active",
      "live": false,
      "ended": false,
      "end_date": 1857098340000,
      "volume_24h": 104171.63,
      "markets_count": 53,
      "markets": [
        {
          "id": 559653,
          "question": "Will Alexandria Ocasio-Cortez win…?",
          "title": "Alexandria Ocasio-Cortez",
          "outcomes": ["Yes", "No"],
          "best_bid": 0.185,
          "best_ask": 0.189
        }
      ]
    }
  ]
}
```

A card carries its front-runners (up to 4); `markets_count` is the full
count. `best_bid` / `best_ask` are **outcome 0**'s book from a ~30 s
snapshot — outcome 1 is its mirror (`bid₁ = 1 − ask₀`, `ask₁ = 1 − bid₀`).
Draw prices from the odds socket, never from these: an order always fills
at the LIVE quote.

#### GET `/v1/broker/predict/events/:id`

One event with every market (query: `lang`, see above; adds `status`,
`min_order_size` — shares, `tick_size`, `accepting_orders`, `resolution_status`, `payouts`,
`end_date`, `game_start_time`) and `children` — for a sports match, the
"More Markets" event (spreads, totals, both teams to score). Markets that
resolved are listed too, `resolved` with their `payouts` (a ladder's
settled rungs, a finished game's result); only `active` ones take orders.
`404` for an unknown or withdrawn event.

#### Live odds and charts

Served by the prediction-markets odds service (public, no token):

- **`wss://<api-host>/predict`** — plain WebSocket, JSON text frames.
  `→ {"op":"sub","events":[30829]}` (numeric event `id`s, up to 200 per
  socket) answers one `snap` per event, then
  `{"t":"q","e":30829,"q":[[market_id, bid, ask, ts], …]}` on every move of
  outcome 0's book (≤ 4 frames/s per event). Frames use the same numeric ids
  you subscribed with. `bid` / `ask` are decimal strings, `null` for an empty
  side; `{"op":"unsub","events":[…]}` stops them.
- **`GET https://<api-host>/predict/history?market=<id>&interval=1h|6h|1d|1w|1m|max`**
  — `{ market, interval, points: [[unix_sec, price], …], stale }`,
  outcome 0. `?event=<id>` returns its front-runners, one line each. `<id>`
  is the numeric `id` above. Draw the chart from `history`, extend its
  live edge from the socket.

### GET `/v1/broker/user/predict/positions` (Bearer = user access token)

The live book: open positions and resting limit orders. `?is_demo=true|false`
(absent = both).

```json
{
  "positions": [
    {
      "id": 1042,
      "market_id": 559653,
      "event_id": 30829,
      "outcome": 0,
      "status": "open",
      "shares": 40,
      "reserved_shares": 0,
      "cost_basis": 10,
      "avg_price": 0.25,
      "realized_pnl": 0,
      "opened_at": 1790573713000,
      "closed_at": null,
      "is_demo": false
    }
  ],
  "orders": []
}
```

`reserved_shares` are promised to your resting sell limits and cannot be
sold again. `cost_basis` is what the held shares cost — it sits on hold in
the balance until they are sold or the market resolves.

### GET `/v1/broker/user/predict/orders` (Bearer = user access token)

History, newest first — every fill, cancel, expiry and resolution payout.
`?is_demo`, `limit` (≤ 200), `offset`.

```json
{
  "orders": [
    {
      "id": 88213,
      "position_id": 1042,
      "market_id": 559653,
      "event_id": 30829,
      "outcome": 0,
      "side": "sell",
      "type": "resolution",
      "status": "filled",
      "amount": 40,
      "shares": 40,
      "price": 1,
      "limit_price": null,
      "profit": 30,
      "timestamp": 1790580000000,
      "filled_at": 1790580000000,
      "is_demo": false
    }
  ]
}
```

`type` is `market` | `limit` | `resolution`; `amount` is the stake on a buy
and the proceeds on a sell / resolution; `profit` is set on sells and
resolutions only. Money figures here and on positions (`cost_basis`,
`realized_pnl`) are in the account's currency.

### Copy trading (Bearer = user access token)

The user picks a leader and his account copies that leader's trades. It is
the same copy trading the platform runs — the same leaders, the same rules,
the same subscription — so a copy started here shows on the site and the
other way round.

- **Real account only.** A copy always trades the real balance; there is no
  demo copy and no `is_demo` on these endpoints. Leader statistics are built
  from real trading only.
- **The leaders the user may copy.** The same list the platform shows him:
  a user who came through a partner link sees that partner's leaders plus the
  platform's own; another partner's leader reads as `404`, never `403`.
- **The products his link allows.** A leader is listed only if he trades at
  least one product (`binary`, `futures`) the user is allowed to copy, and
  `products` on the leader says which ones.
- **Starting a copy needs the trading grant** (`403`, `field: "trading"`),
  like any trade. Reading and stopping never do.
- Leaders are named by their string `id` (`leader_id` everywhere).

#### GET `/v1/broker/user/copy/leaders`

| Param    | Default | Meaning                                         |
| -------- | ------- | ----------------------------------------------- |
| `period` | `30d`   | which ranking to order by: `7d`, `30d` or `90d` |
| `limit`  | 50      | 1…200                                           |
| `offset` | 0       | for paging                                      |

```json
{
  "leaders": [
    {
      "id": "6f1c2f0e-3b7a-4a55-9d0e-2c1f7f0b9a11",
      "display_name": "Alex",
      "avatar_url": "https://cdn.example.com/a.png",
      "country_flag": "DE",
      "level": "pro",
      "active": true,
      "rank": 1,
      "followers": 120,
      "likes": 48,
      "products": { "binary": true, "futures": true },
      "copy_terms": {
        "min_balance": 200,
        "min_proportion_percent": 10,
        "max_proportion_percent": 500,
        "allow_multiplier": true,
        "allow_balance_percent": false,
        "min_balance_percent": 1,
        "max_balance_percent": 100
      },
      "stats": {
        "7d": {
          "roi": 12.4,
          "profit": 310.5,
          "volume": 2504,
          "trades": 96,
          "win_rate": 61.5,
          "max_win": 190,
          "win_streak": 7,
          "max_drawdown": 84.2,
          "binary": {
            "trades": 80,
            "volume": 2100,
            "profit": 260,
            "win_rate": 62.5
          },
          "futures": {
            "trades": 16,
            "volume": 404,
            "profit": 50.5,
            "win_rate": 56.2
          }
        },
        "30d": { "...": "same fields" },
        "90d": { "...": "same fields" }
      },
      "created_at": 1753448136250
    }
  ]
}
```

- `stats.<period>` is the leader's card on the platform for that window:
  `roi` is the result in percent of the traded volume, `profit`, `volume`,
  `max_win` are USD, `win_rate` is percent.
- `max_drawdown` (USD) is the deepest fall of the leader's realized result
  over the window — real binary and futures closes, in time order, measured
  from the highest point reached before it.
- `binary` / `futures` are present only for the products the leader trades.
- `copy_terms.min_balance` is USD: the balance the user needs to start
  copying him (checked in the account's currency at our rate).
  `allow_multiplier` / `allow_balance_percent` and the two ranges say which
  `sizing_mode` and values he accepts.
- `active: false` — the leader stopped copying; he stays visible to the users
  still following him and cannot be subscribed to.

#### GET `/v1/broker/user/copy/leaders/:leader_id`

One leader, same object, plus `subscription` — this user's copy of him
(the [subscription object](#get-v1brokerusercopysubscriptions)) or `null`.
A leader the user follows but who is no longer on the board comes back with
`stats: null`. Unknown or not visible → `404`, `field: "leader_id"`.

#### POST `/v1/broker/user/copy/subscriptions`

Start copying a leader, or change the terms of an existing copy (the same
call: it re-activates a stopped copy with the terms you send).

| Field                | Type   | Meaning                                                                     |
| -------------------- | ------ | --------------------------------------------------------------------------- |
| `leader_id`          | string | required                                                                    |
| `sizing_mode`        | string | `proportion` (default), `fixed` or `balance_percent`                        |
| `proportion_percent` | number | `proportion`: the leader's stake × this / 100, within the leader's range    |
| `fixed_amount`       | number | `fixed`: the stake of every copy, account currency                          |
| `balance_percent`    | number | `balance_percent`: share of the balance per copy, within the leader's range |
| `stop_balance`       | number | stop copying when the balance falls to this, account currency; 0 = off      |
| `min_trade_amount`   | number | skip copies below this stake, account currency; 0 = off                     |
| `max_trade_amount`   | number | cap every copy at this stake, account currency; 0 = no cap                  |
| `copy_binary`        | bool   | copy the leader's binary trades (default: when allowed)                     |
| `copy_futures`       | bool   | copy the leader's futures positions (default: when allowed)                 |

Numbers must be JSON numbers and booleans JSON booleans. Answers the
subscription object. Refusals (`error.details.field`):

| `field`              | When                                                           | Extra details      |
| -------------------- | -------------------------------------------------------------- | ------------------ |
| `trading`            | the trading grant is off (`403`)                               |                    |
| `leader_id`          | unknown / not visible leader (`404`), or the user is a leader  |                    |
| `balance`            | the balance is below the leader's entry                        | `min_balance`      |
| `terms`              | the user has not accepted the trading terms on Binodex (`403`) |                    |
| `proportion_percent` | outside the leader's range                                     | `min`, `max`       |
| `balance_percent`    | outside the leader's range                                     | `min`, `max`       |
| `sizing_mode`        | the leader does not accept this mode                           |                    |
| `stop_balance`       | above the allowed maximum, or switched off for this user       | `max_stop_balance` |
| `min_trade_amount`   | above `max_trade_amount`                                       |                    |
| `products`           | nothing left to copy (both products off or not allowed)        |                    |

#### GET `/v1/broker/user/copy/subscriptions`

The user's copies (stopped ones included, until removed on the platform):

```json
{
  "subscriptions": [
    {
      "leader_id": "6f1c2f0e-3b7a-4a55-9d0e-2c1f7f0b9a11",
      "status": "active",
      "leader_paused": false,
      "sizing_mode": "proportion",
      "proportion_percent": 50,
      "fixed_amount": 0,
      "balance_percent": null,
      "stop_balance": 0,
      "min_trade_amount": 0,
      "max_trade_amount": 0,
      "copy_binary": true,
      "copy_futures": true,
      "copied_trades": 14,
      "created_at": 1753448136250,
      "updated_at": 1753448136250,
      "leader": {
        "id": "6f1c2f0e-3b7a-4a55-9d0e-2c1f7f0b9a11",
        "display_name": "Alex",
        "avatar_url": null,
        "country_flag": "DE",
        "level": "pro",
        "active": true
      },
      "profit": 42.1,
      "turnover": 380,
      "binary": {
        "trades": 12,
        "open_trades": 1,
        "turnover": 300,
        "profit": 30.1
      },
      "futures": {
        "positions": 2,
        "open_positions": 1,
        "pending_orders": 0,
        "turnover": 80,
        "profit": 12
      }
    }
  ]
}
```

- `status`: `active`, `paused` (paused on the platform) or `stopped`.
  `leader_paused: true` — the leader himself paused; nothing is copied until
  he resumes.
- The terms are in the account's currency; `profit`, `turnover` and the
  `binary` / `futures` totals are USD.

#### GET `/v1/broker/user/copy/subscriptions/:leader_id`

One subscription, same object. None → `404`, `field: "leader_id"`.

#### DELETE `/v1/broker/user/copy/subscriptions/:leader_id`

Stop copying. Nothing new is copied and resting copied futures orders are
cancelled; copies already open are not closed — a binary copy settles at its
expiry, a futures copy still closes together with the leader's position. Answers the subscription with
`status: "stopped"`; it stays in the list and a new `POST` starts it again.

#### GET `/v1/broker/user/copy/trades`

The user's copied binary trades — the same rows as
[`GET /user/trades`](#get-v1brokerusertrades-bearer--user-access-token), real
account only, each with `leader_id`.

| Param       | Default  | Meaning                    |
| ----------- | -------- | -------------------------- |
| `status`    | `closed` | `open` or `closed`         |
| `leader_id` | all      | only copies of this leader |
| `limit`     | 50       | 1…200                      |
| `offset`    | 0        | for paging                 |

#### GET `/v1/broker/user/copy/futures/positions`

The user's copied futures positions — the same position object as
[`GET /user/futures/positions`](#get-v1brokeruserfuturespositions-bearer--user-access-token),
each with `leader_id`. Same params as above; `status=open` is the live book,
`status=closed` the history, newest first.

## WebSocket (Socket.IO)

A dedicated Socket.IO endpoint on its own host (URL provided with your
credentials) — the whole host is the socket:

```js
const socket = io('wss://broker-ws.binodex.app', { path: '/' })
```

`path: '/'` is a convenience, not a requirement: socket.io-client's
default `/socket.io/` reaches the same endpoint. Prefer the default
`websocket` + `polling` transports — both work — but note that
`polling`-only clients are pinned to one backend by source IP, so a
client behind a rotating egress-IP pool should use
`transports: ['websocket']`.

Every server payload carrying data is a **Buffer** (UTF-8 string with
JSON inside — the client decodes it). `user.auth.success` carries `null`.

### Authentication

```js
socket.emit('user.auth', { id: 123456, token: 'BROKER_USER_ACCESS_JWT' })
```

- `user.auth.success` — `null`; immediately followed by
  `user.data`, `common.assets_list` and the two
  `user.<mode>.close_trade.recent` snapshots.
- `user.auth.error` — `{ "message": "Invalid token" }`.
- `user.disconnect_token_expired` — the token expired; the server drops
  the connection, the client should refresh via `/user-auth/refresh` and
  reconnect.
- An unauthenticated socket is disconnected after 30s.

### `user.data`

Pushed right after a successful `user.auth` — the same object
`GET /v1/broker/user` returns:

```json
{
  "id": 123456,
  "level": { "code": "diamond", "rank": 5 },
  "min_trade_amount": 1,
  "real": { "available": 2852.92, "held": 120.0, "total": 2972.92 },
  "demo": { "available": 53607.13, "held": 0, "total": 53607.13 }
}
```

### `common.assets_list`

An array of rows shaped like:

```json
{
  "id": 66,
  "symbol": "EURUSD",
  "is_otc": true,
  "type": "currency",
  "digits": 5,
  "payout": 92,
  "max_payout": 92,
  "min_timeframe": 15,
  "max_timeframe": 3600,
  "scheduled_until": 0
}
```

- Identity: the numeric `id` is THE asset identifier — every request and
  event references assets by `asset_id`. It is stable across restarts.
- `symbol` is display-only (the market's name, e.g. `EURUSD`); an OTC
  and a real-feed flavor of the same market may share it. OTC assets
  carry `"is_otc": true`; the field is OMITTED otherwise (absent = not
  OTC) — never derive OTC-ness from the name.
- `type`: `cryptocurrency | currency | stock | index | commodity`.
- `min_timeframe` / `max_timeframe`: trade duration bounds in SECONDS
  (15s for OTC, 60s for real feeds; 3600s ceiling) — these are durations,
  not instants.
- `scheduled_until`: when the market next opens, ms epoch; `0` = open
  right now.

### `common.assets_update` (listen)

The list above is a snapshot; payouts drift and markets open and close
while a session is live. This event carries the CHANGED assets only —
apply it onto your cached list:

```json
[{ "asset_id": 66, "payout": 87, "scheduled_until": 1753448160000 }]
```

Sent to every authenticated socket, roughly once a second when
something actually changed (never as a heartbeat).

### Trading

> **Opt-in.** Placing trades is a separate grant from the rest of the
> API and is **disabled by default**. Auth, market data, the price
> stream and balances work out of the box; ask the Binodex team to
> enable trading for your partner account. Until then
> `POST /v1/broker/user/trades` answers `403` with
> `{ "field": "trading" }`, and a socket `open_trade` answers
> `[{ "message": "Trading is not enabled for this integration", "field": "trading" }]`.
> Revoking the grant takes effect on live sessions too.
>
> ONE grant covers BOTH products — binary and futures. There is no
> separate futures switch, so enabling trading enables leverage too.

REST-only clients should open via `POST /v1/broker/user/trades` (same
payload as below, plus `is_demo`). The socket events stay available
where the broker Socket.IO endpoint is exposed.

```js
socket.emit('user.demo.open_trade', {
  asset_id: 66,
  amount: 200,
  action: 'up',
  duration: 15, // seconds from now
})
socket.emit('user.real.open_trade', {
  asset_id: 66,
  amount: 2,
  action: 'down',
  close_timestamp: 1753448160000, // …or an exact expiry, ms epoch
})
```

`action`: `up` (price will rise) | `down` (price will fall). Expiry is
set EITHER by `duration` (seconds from now) OR by `close_timestamp` (an
exact instant, ms epoch) — exactly one of the two; sending both is
refused. The shortest OTC window is 15 seconds (`min_timeframe` in the
asset list); a shorter one is refused. Demo and
real take the same payload — the event name is what picks the account.

- `user.<mode>.open_trade.success` — the trade IS open (the stake is
  already held):

```json
{
  "id": 4521907,
  "asset_id": 66,
  "action": "up",
  "amount": 200,
  "payout": 92,
  "potential_profit": 184,
  "open_price": 1.14585,
  "open_timestamp": 1753448136045,
  "close_timestamp": 1753448141045
}
```

`id` is the public numeric trade id — the same trade arrives with the
same `id` in `close_trade.success`; no internal UUIDs are ever exposed.
`close_timestamp` is when the trade EXPIRES. `potential_profit` is what
a win pays (`amount × payout / 100`) — the realized number is `profit`
on the close event.

`amount`, `potential_profit` and `profit` here and in every trade event
are USD. On a non-USD account the trade also carries the account's own
figures, at the rate fixed when it opened:

```json
{
  "id": 4521907,
  "amount": 10,
  "payout": 92,
  "potential_profit": 9.2,
  "currency": "RUB",
  "rate": 100,
  "amount_local": 1000,
  "potential_profit_local": 920
}
```

`amount_local` is what the account holds for the trade — the stake you
sent when you sent it in the account's currency. A settled trade carries
`profit_local` in place of `potential_profit_local`: what the account
gained or lost. A USD trade carries none of these.

- `user.<mode>.open_trade.fail` — an array of
  `[{ "message": "...", "field": "..." }]`;
  `field` ∈ `asset_id | amount | currency | action | duration |
close_timestamp | rate_limit`.
  The rate limit is the SAME per-user budget as the platform itself
  (10 trades / 5s, 100 / 60s, shared with the main site).

- `user.<mode>.close_trade.success` — pushed when the trade settles at
  expiry (and again as a balance event, below). Mirrors the open ack and
  adds the close half:

```json
{
  "trades": [
    {
      "id": 4521907,
      "asset_id": 66,
      "action": "up",
      "amount": 200,
      "payout": 92,
      "profit": 184,
      "open_price": 1.14561,
      "open_timestamp": 1753448177737,
      "close_price": 1.14577,
      "close_timestamp": 1753448182255
    }
  ]
}
```

`profit` is the REALIZED result: positive on a win, negative on a loss,
`0` on a refund. The array allows several trades to settle together.

- `user.<mode>.close_trade.recent` — **the replay**. Pushed once per
  mode right after `user.auth`, always (an account with nothing settled
  gets `{"trades": []}`), carrying the **newest 20 settled trades of
  that mode**, newest first. Rows are byte-identical to
  `close_trade.success` — same mapper, no extra keys — so feed them into
  the very same handler.

  **Read this before writing reconnect logic.** Live close events are
  fire-and-forget: they go only to sockets connected at the instant the
  trade settles. There is no buffer and no retry, so a settle that lands
  while your socket is down is lost from the live channel forever. And
  socket.io's automatic reconnect restores the TRANSPORT only — the
  server-side session does not survive it, so after every reconnect you
  must re-send `user.auth` (and `price.subscribe`, whose subscriptions
  die with the socket). This snapshot is what makes that reconnect
  self-healing.

  **You do not need a timeout or a watchdog of your own.** The one case
  socket.io cannot see — a socket that stays connected while our side
  stops delivering — is handled here: the server detects the silence,
  rebuilds its feeds and DROPS the affected sockets, so your automatic
  reconnect fires and the snapshot closes the gap. Rely on socket.io's
  reconnect; just re-`user.auth` and re-`price.subscribe` on it.

  Two rules that follow:
  - **A trade past its `close_timestamp` with no result yet is PENDING,
    never a loss.** The expiry is your clock; the result is ours, and it
    reaches you either on the live event or on this snapshot after the
    next `user.auth`. An unresolved trade rendered as `−amount` is a
    fiction; a martingale that doubles on it doubles on nothing.
  - **Deduplicate by `id`.** Every reconnect replays up to 20 trades you
    have probably already processed. `id` is the stable public trade id,
    the same value the live event carries.

  For anything older or deeper than the last 20, use
  `GET /v1/broker/user/trades?status=closed` — same rows, with paging.

  **Acknowledge it.** This event is sent with a socket.io acknowledgement
  request: your listener receives an ack function as its LAST argument.
  Call it once you have processed the snapshot — it takes no arguments:

  ```js
  socket.on('user.real.close_trade.recent', (payload, ack) => {
    const { trades } = JSON.parse(new TextDecoder().decode(payload))
    trades.forEach(applyClose) // your own close handler, deduped by id
    if (typeof ack === 'function') ack()
  })
  ```

  We record, per snapshot and per mode, whether it was acknowledged and
  which trade ids it carried. That record is how a question like "we
  never received the close of trade N" gets a definite answer. A snapshot
  you do not acknowledge within 10 seconds is recorded as not delivered;
  nothing is re-sent and nothing else changes — the event and its payload
  are exactly the same either way.

- Balances: `user.demo.update_balance` and `user.real.update_balance`,
  both `{ available, held, total }` plus, on a non-USD account,
  `currency`, `rate` and `usd` (the same per-side shape as `user.data`) —
  pushed on every balance change (open, settle, deposit, …). Only a
  balance change pushes one: when only the rate moves, nothing is
  pushed, so the `usd` figures of the last push go stale. Re-read
  `GET /v1/broker/user` for fresh ones.

### Futures

> **Socket only.** There is no REST endpoint that opens, closes or
> modifies a futures position, and there will not be one. A futures
> position OUTLIVES the request that created it and is then moved by
> take-profit, stop-loss, funding, a limit fill or a liquidation — none of
> which has an HTTP reply to arrive in. The two `GET`s above are the read
> half; everything that writes is an event here.
>
> Same opt-in **trading** grant as binary — one switch covers both
> products. Without it every action answers
> `[{ "message": "Trading is not enabled for this integration", "field": "trading" }]`.
>
> **We do not stream futures prices.** Take the chart and the live quotes
> from **Bybit, category `linear`** — the same feed our futures engine
> prices on, so your ticket and our fills / funding / liquidations move
> off one book. Our `symbol` is the bare ticker, Bybit's is
> `<symbol>USDT`; the mapping and its one exception are under
> [`GET /pairs/futures`](#get-v1brokerpairsfutures).

Every action is mirrored per mode, and the mode in the EVENT NAME is
checked against the row you name:

```js
socket.emit('user.real.futures.<action>', { ... })
socket.emit('user.demo.futures.<action>', { ... })
```

A `demo` event naming a real position answers
`[{ "message": "Position not found", "field": "position_id" }]` rather
than touching the real account. That is a feature — it is the same
cross-check `user.auth` runs on the user id.

Each action answers exactly one of `<event>.success` (an object) or
`<event>.fail` (an array of `{ message, field }`). Send an optional
`request_id` (any string ≤128 chars) and it comes back on the success
payload as `request_id` — use it to match acks when several actions are
in flight on one socket.

| Action                 | Payload                                                                                                                | Success carries       |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------- | --------------------- |
| `futures.open`         | `asset_id`, `side`, `collateral`, `currency?`, `leverage`, `order_type?`, `limit_price?`, `margin_type?`, `tp?`, `sl?` | `{ position, order }` |
| `futures.close`        | `position_id`, `amount?`                                                                                               | `{ position, order }` |
| `futures.close_limit`  | `position_id`, `limit_price`, `amount?`                                                                                | `{ position, order }` |
| `futures.set_tpsl`     | `position_id`, `tp?`, `sl?`, `tp_percent?`, `sl_percent?`                                                              | `{ position }`        |
| `futures.modify_order` | `order_id`, `limit_price`, `amount?`, `leverage?`                                                                      | `{ order }`           |
| `futures.cancel_order` | `order_id`                                                                                                             | `{ order }`           |
| `futures.close_all`    | —                                                                                                                      | `{ closed_count }`    |

```js
socket.emit('user.real.futures.open', {
  asset_id: 91,
  side: 'long', // 'long' | 'short'
  collateral: 50, // margin you are risking, in the account's currency
  leverage: 10,
  margin_type: 'isolated', // omit to use the account's own default
  request_id: 'my-ticket-1',
})
```

- **`collateral` is required**, even though the platform's own UI reads an
  omitted one as "use the whole wallet". On an API, a dropped field
  spending the entire balance is not a default anybody chose.
- `collateral` is in the account's currency; add `currency: 'USD'` to send
  dollars — they become the margin exactly. The position — `margin`, PnL,
  funding — is reported in USD at the rate fixed when it opened; a
  non-USD one also carries `currency`, `rate` and `margin_local` (what the
  account holds for it). An add to an open position converts at THAT
  position's rate, so one position has one rate.
- `order_type` defaults to `market`. For `limit`, `limit_price` is
  required; a limit submitted on the wrong side of the market is PROMOTED
  to a market fill rather than rejected (the outcome you would have got by
  pressing market yourself).
- `tp` / `sl` at open are only accepted on a `limit` order, where they
  ride as pending children until it fills. On a market open they are
  REFUSED (`field: "tp"`) rather than silently dropped — use
  `futures.set_tpsl` on the position the open returns.
- Opens consume the same per-user rate budget as binary (10 / 5s,
  100 / 60s) and answer `{ "field": "rate_limit" }` at `429`. **Closes are
  never rate-limited** — no budget is worth trapping a user in a position.

```js
// half out; omit `amount` to close the whole position
socket.emit('user.real.futures.close', { position_id: 56287, amount: 2.5 })

// clear a stop-loss: null CLEARS, an absent key LEAVES IT ALONE
socket.emit('user.real.futures.set_tpsl', { position_id: 56287, sl: null })
```

`amount` on `close` / `close_limit` is position SIZE in base units — the
same unit `position.amount` reports, not USDT.

**Pushed events.** These are how you learn about a close you did NOT ask
for — a take-profit, a stop-loss, a liquidation, a limit that filled:

| Event                                      | When                                                | Payload               |
| ------------------------------------------ | --------------------------------------------------- | --------------------- |
| `user.<mode>.futures.position_opened`      | a position was created (market open or limit fill)  | `{ position, order }` |
| `user.<mode>.futures.position_update`      | size / margin / TP / SL / liquidation price changed | `{ position }`        |
| `user.<mode>.futures.position_closed`      | fully closed — manual, TP, SL or liquidation        | `{ order }`           |
| `user.<mode>.futures.position_closed_part` | partially closed                                    | `{ position, order }` |
| `user.<mode>.futures.order_update`         | a pending order was placed, re-priced or cancelled  | `{ order }`           |

`position_closed` describes the position through the closing `order`:
`order.position_id` is the position, `order.profit` the realized result
and `order.trigger` what ended it. Rows are the same objects the two
`GET`s return — one mapper, three transports.

**Post-auth snapshot**, pushed once per mode right after `user.auth`,
always (an empty account gets empty arrays):

- `user.<mode>.futures.positions` — `{ positions, orders }`, the live
  book. **Read this on every reconnect.** A futures position outlives your
  socket, and its size, TP/SL and liquidation price may all have moved
  while you were away.
- `user.<mode>.futures.closed.recent` — `{ orders }`, the newest 20
  closing legs of that mode. Byte-identical to what
  `GET /user/futures/orders` returns, so feed it through the same handler,
  and **deduplicate by `id`** — a reconnect replays rows you have seen.

The same two rules as binary apply, and they matter more here: a missing
`position_closed` means PENDING, never a loss; and after every socket.io
reconnect you must re-send `user.auth` (and `price.subscribe`).

### Forex

> **Socket only**, for the futures reason: a forex position outlives the
> request and is then moved by a stop-loss, a take-profit, a stop-out or a
> pending order filling — none of which has an HTTP reply to arrive in. The
> `GET`s below are the read half. Same **trading** grant as the other
> products. Forex may be switched off on our side — as a whole (demo too) or
> on the REAL account only: an order then fails with `field: "trading"`.
> Closing, SL / TP changes and cancelling keep working either way.

Classic forex CFDs: **lots**, an **account leverage** (1:1 … 1:5000), market,
limit and stop orders, SL / TP, margin level and stop-out, overnight swaps.
Real-feed forex pairs only (no OTC). Every fill is its own position
(**hedging** — a sell beside a buy on the same pair is a second position,
never a reduction of the first). Results are symmetric: one pip is worth
`volume × contract_size × pip_size` in the quote currency, either way.

**Instruments** — `GET /v1/broker/pairs/forex` (public):

```json
[
  {
    "id": 66,
    "symbol": "EUR/USD",
    "base": "EUR",
    "quote": "USD",
    "digits": 5,
    "pip_size": 0.0001,
    "contract_size": 100000,
    "min_volume": 0.01,
    "max_volume": 50,
    "volume_step": 0.01,
    "max_leverage": 5000,
    "stops_level": 0,
    "swap_long": -7.2,
    "swap_short": 2.1,
    "swap_triple_day": 3,
    "commission_per_lot": 0,
    "quote_to_usd": null,
    "trade_mode": "full",
    "is_open": true,
    "next_close_at": 1761339600000,
    "next_open_at": null
  }
]
```

- `id` is the same `asset_id` the binary asset list gives that pair.
- `volume` is always in **lots** of `contract_size` units of the base
  currency; it must be a multiple of `volume_step` within
  `[min_volume, max_volume]` (`max_volume` is per order).
- `swap_long` / `swap_short` are **USD per lot per night**, signed (−
  charged, + paid), triple on `swap_triple_day` (0 = Sunday).
  `commission_per_lot` is USD per lot per SIDE.
- `quote_to_usd` — for a pair NOT quoted in USD, which pair converts one
  unit of its quote currency into USD: `{ asset_id, op }`, `op` = `mul` or
  `div` by that pair's mid. The quote stream below already carries the
  resulting rate as `usd_rate`, so you only need this to understand it.
- `trade_mode`: `full`, `close_only` (closing, SL/TP changes and cancels
  only) or `disabled`. `is_open` / `next_*_at` — the market's session
  (forex closes for the weekend and briefly at the daily rollover).

**Quotes** — subscribe by `asset_id`. These are OUR bid / ask, the prices
forex orders fill at (the binary `price.*` stream carries the mid only and
is not enough to trade forex on):

```js
socket.emit('forex.subscribe', { assets: [66] })
// ← 'forex.subscribed'   { "assets": [66] }   (non-forex ids dropped)
// ← 'forex.quotes'       { "quotes": [{ "asset_id": 66, "bid": 1.08465, "ask": 1.08477, "ts": 1761213600250, "usd_rate": 1, "live": true }] }

socket.emit('forex.unsubscribe', { assets: [66] })
// ← 'forex.unsubscribed' { "assets": [] }
```

A `forex.quotes` frame carries only the assets whose bid, ask or `live`
changed, at most every 250 ms; right after a subscribe it carries every
subscribed asset once, to that socket. `live: false` is the last known price
of a quiet feed (weekend, outage): good for valuing open positions, not for
trading — an order then is refused. Buys fill at the `ask` and close at the
`bid`; sells the other way round. `usd_rate` is one unit of the pair's quote
currency in USD.
The chart is the binary one (`GET /chart` and `price.update` for the same
`asset_id`) and shows the MID, so an SL / TP line can touch a candle half
a spread before it triggers.

**Order book** — the book the platform's forex terminal shows, per
`asset_id`. It is **indicative**: a forex CFD has no exchange book behind it.
Any volume between `min_volume` and `max_volume` fills in one piece at the
quote's `ask` / `bid`. The levels step outward from the quote, and the sizes
are generated by us, not by the market. Do not read them as liquidity or
slippage, or as real buyers and sellers. Every frame says so: `indicative: true`.

```js
socket.emit('forex.book.subscribe', { asset_id: 66, precision: 0 })
// ← 'forex.book.subscribed'   { "books": [{ "asset_id": 66, "precision": 0 }] }
// ← 'forex.book'              { "books": [{
//      "asset_id": 66, "precision": 0, "step": 0.00001, "ts": 1761213600250,
//      "live": true, "indicative": true,
//      "asks": [{ "price": 1.08477, "lots": 0.34, "total": 0.34 },
//               { "price": 1.08481, "lots": 0.49, "total": 0.83 }, …],
//      "bids": [{ "price": 1.08465, "lots": 0.4, "total": 0.4 }, …],
//      "buy_share": 54, "sell_share": 46 }] }

socket.emit('forex.book.unsubscribe', { asset_id: 66 })
// ← 'forex.book.unsubscribed' { "books": [] }
```

- `precision` — price grouping: `0` = one tick of the pair (`10^-digits`),
  `1` = 10 ticks, `2` = 100 ticks; anything else is `0`. `step` is that
  grouping in price units. Subscribing to the same asset again switches its
  precision. At most 10 assets per socket; a non-forex id is dropped. Each
  ack carries the socket's CURRENT list.
- 24 levels a side, best first: `asks` upward from the `ask`, `bids`
  downward from the `bid`. `asks[0].price` is the quote's `ask` and
  `bids[0].price` its `bid` (at precision 1 / 2, rounded outward to the
  step). `lots` is in lots, and `total` is the running sum from the best level.
- `buy_share` / `sell_share` — the shown bid / ask volume as whole percents
  (they sum to 100). They are part of the same picture and say nothing about
  real positioning.
- A frame comes at most every 250 ms, and only when the book changed: the quote
  moved, the sizes were re-drawn (every 2.1 s) or `live` flipped. Right after
  a subscribe it comes at once. `live: false` (market closed, quiet feed) is
  ONE frame with empty `asks` / `bids` and `null` shares, then silence until
  the price trades again.
- Re-send `forex.book.subscribe` after every reconnect.

**Actions** — mirrored per mode, the mode in the event name checked against
the row you name (a `demo` event naming a real position answers
`Position not found`):

| Action               | Payload                                                                                                                             | Success carries       |
| -------------------- | ----------------------------------------------------------------------------------------------------------------------------------- | --------------------- |
| `forex.place_order`  | `asset_id`, `side` (`buy`/`sell`), `volume`, `type?` (`market`/`limit`/`stop`), `price?`, `deviation?`, `sl?`, `tp?`, `expires_at?` | `{ position, order }` |
| `forex.close`        | `position_id`, `volume?`, `price?`, `deviation?`                                                                                    | `{ deal, position }`  |
| `forex.set_sltp`     | `position_id`, `sl?`, `tp?`                                                                                                         | `{ position }`        |
| `forex.modify_order` | `order_id`, `price?`, `sl?`, `tp?`, `expires_at?`                                                                                   | `{ order }`           |
| `forex.cancel_order` | `order_id`                                                                                                                          | `{ order }`           |
| `forex.close_all`    | `asset_id?`, `side?`                                                                                                                | `{ closed, failed }`  |
| `forex.set_leverage` | `leverage` (1, 10, 50, 100, 500, 1000, 2000, 5000)                                                                                  | `{ account }`         |

```js
// 0.1 lot at the market, refusing a fill more than 2 pips (20 ticks) worse
socket.emit('user.real.forex.place_order', {
  asset_id: 66,
  side: 'buy',
  volume: 0.1,
  price: 1.08477, // the ask you saw
  deviation: 20,
  sl: 1.08277,
  request_id: 'fx-1',
})

// a buy limit that rests until the ask comes down to it
socket.emit('user.real.forex.place_order', {
  asset_id: 66,
  side: 'buy',
  type: 'limit',
  volume: 0.1,
  price: 1.08222,
})

// half out; omit `volume` to close it all
socket.emit('user.real.forex.close', { position_id: 104233, volume: 0.05 })

// clear the stop-loss: null CLEARS, an absent key LEAVES IT ALONE
socket.emit('user.real.forex.set_sltp', { position_id: 104233, sl: null })
```

- A **market** order fills at the ask (buy) / bid (sell) of the moment it
  is processed. With `price` + `deviation` (ticks), a fill worse than that
  is refused (`field: "price"`) instead of filled — a requote.
- A **limit** buy must sit below the ask, a sell above the bid; a **stop**
  buy above the ask, a sell below the bid. A limit fills at its price or
  better, a stop at the market once reached. **No margin is reserved for a
  pending order**: it is checked when it fills, and an order the account
  cannot carry by then is cancelled (`cancel_reason: "notEnoughMoney"`).
- `sl` / `tp` must be on the losing / winning side of the price (the bid
  for a buy, the ask for a sell; a pending order's own price) and at least
  `stops_level` pips away.
- Margin: `volume × contract_size × price × usd_rate ÷ leverage`, where the
  leverage is the account's (`set_leverage`) capped by the pair's
  `max_leverage`. It is fixed when the position opens — changing the
  account leverage affects NEW positions only.
- Opens consume the per-user rate budget (10 / 5s, 100 / 60s); closes,
  SL / TP changes and cancels are never rate-limited.
- Refusals by field: `asset_id` (market closed, pair not tradable, no live
  price), `volume` (size, not enough free margin, too many open positions),
  `price` (a pending price on the wrong side, a requote), `sl` / `tp`,
  `leverage`, `position_id` / `order_id`, `trading`, `rate_limit`.

**Stop-out.** Positions are backed by the WHOLE account. When the margin
level (`equity ÷ margin × 100`) falls to the stop-out level, the most
unprofitable position is closed at the market, repeatedly, until the level
is back above it. A loss can never take the balance below zero.

**Pushed events**:

| Event                                    | When                                                            | Payload                               |
| ---------------------------------------- | --------------------------------------------------------------- | ------------------------------------- |
| `user.<mode>.forex.position_opened`      | a position was created (market order or a pending fill)         | `{ position, order_id? }`             |
| `user.<mode>.forex.position_update`      | SL / TP changed, a swap was charged                             | `{ position }`                        |
| `user.<mode>.forex.position_closed`      | fully closed — by you, SL, TP or stop-out (`deal.reason`)       | `{ deal, position: null }`            |
| `user.<mode>.forex.position_closed_part` | partially closed                                                | `{ deal, position }`                  |
| `user.<mode>.forex.order_update`         | a pending order placed, re-priced or cancelled (`order.status`) | `{ order, reason? }`                  |
| `user.<mode>.forex.margin_call`          | the margin level fell to the margin-call level (a warning only) | `{ margin_level, margin_call_level }` |
| `user.<mode>.forex.account`              | after every change of balance, margin or leverage               | `{ account }`                         |

`order_id` on `position_opened` names the pending order that filled.
`deal.profit` is the close's result (swap and commission included);
`deal.balance_change` is what actually moved on the balance — the same
figure, unless the negative-balance floor cut it short.

**Reads** (Bearer = user access token):

- `GET /v1/broker/user/forex/account?is_demo=false` — `{ is_demo, currency,
usd_rate, leverage, leverage_options, balance, margin, reserved,
floating_pnl, equity, free_margin, margin_level, margin_call_level,
stop_out_level, server_time }`. `balance` = cash + forex margin;
  `free_margin` = `equity − margin − reserved`; `margin_level` is `null`
  with nothing open.
- `GET /v1/broker/user/forex/positions?is_demo=` — `{ positions, orders }`,
  the live book.
- `GET /v1/broker/user/forex/deals?is_demo=&limit=&offset=` — `{ deals }`,
  newest first.

**Post-auth snapshot**, per mode, always: `user.<mode>.forex.account`,
`user.<mode>.forex.positions` (`{ positions, orders }`) and
`user.<mode>.forex.deals.recent` (`{ deals }`, the newest 50 — a stop-loss
or a stop-out that closed while you were away is here). Deduplicate by
`id`, and re-send `forex.subscribe` after every reconnect.

### Prediction markets

> **Socket only**, for the futures reason: a position outlives the request
> and is then moved by a limit fill or the market's resolution, neither of
> which has an HTTP reply to arrive in. The two `GET`s above are the read
> half. Same **trading** grant as the other products.

We are the counterparty at **Polymarket's own prices** — a buy fills at the
ask, a sell at the bid, nothing added — and positions settle on
Polymarket's FINAL result (a proposed result that can still be disputed
pays nothing yet).

| Action                 | Payload                                                                                                                                          | Success carries       |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------- |
| `predict.place_order`  | `market_id`, `outcome` (0/1), `side` (`buy`/`sell`), `type?` (`market`/`limit`), `amount` + `currency?` (buy) or `shares` (sell), `limit_price?` | `{ order, position }` |
| `predict.cancel_order` | `order_id`                                                                                                                                       | `{ order }`           |

```js
// buy 10 (in the account's currency) of "Yes"
socket.emit('user.real.predict.place_order', {
  market_id: 559653,
  outcome: 0,
  side: 'buy',
  amount: 10,
  request_id: 'ticket-7',
})

// cash out 15 of those shares at the market
socket.emit('user.real.predict.place_order', {
  market_id: 559653,
  outcome: 0,
  side: 'sell',
  shares: 15,
})

// a resting limit: buy "Yes" if it gets to 0.15
socket.emit('user.real.predict.place_order', {
  market_id: 559653,
  outcome: 0,
  side: 'buy',
  type: 'limit',
  amount: 10,
  limit_price: 0.15,
})
```

- **Money is the account's currency**, both ways: a buy `amount` is spent
  in it, and every money figure on the order and the position is in it.
  Add `currency: 'USD'` to a buy to spend that many dollars' worth at our
  rate; the position still holds the account currency.
- **Minimum size** is Polymarket's `min_order_size` (in shares) — except a
  sell of your WHOLE remaining position, which is always allowed.
- A **limit** fills at ITS OWN price once the market reaches it; one that is
  already marketable when you send it fills at once, at the market. Resting
  limits hold their stake (buy) or reserve their shares (sell), and expire
  — returning both — if the market stops trading.
- **Buys** consume the per-user rate budget (10 / 5s, 100 / 60s,
  `field: "rate_limit"` at `429`). **Sells are never rate-limited.**
- Refusals: `market_id` (unknown, closed, result being decided, no live
  price, nobody on the other side), `outcome`, `amount` (balance, minimum),
  `shares` (more than you hold), `limit_price` (off the tick or outside
  (0, 1)), `order_id`, `trading`.

**Pushed events** — how you learn about what you did not ask for:

| Event                                   | When                                                | Payload               |
| --------------------------------------- | --------------------------------------------------- | --------------------- |
| `user.<mode>.predict.order_filled`      | an order filled — yours now, or a resting limit     | `{ order, position }` |
| `user.<mode>.predict.order_update`      | a limit was placed, cancelled or expired (`status`) | `{ order, position }` |
| `user.<mode>.predict.position_resolved` | the market resolved; the payout is `order`          | `{ order, position }` |

**Post-auth snapshot**, per mode, always: `user.<mode>.predict.positions`
(`{ positions, orders }` — the live book) and
`user.<mode>.predict.orders.recent` (`{ orders }`, the newest 50 — a
resolution that paid while you were away is here). Deduplicate by `id`.

### Copy trading

Pushed after `user.auth`, real account only. The copied trades themselves
also arrive on the usual channels (`user.real.close_trade.success`,
`user.real.futures.*`); these events are the copy view of the same moments.

| Event                                | When                                              | Payload                                                                       |
| ------------------------------------ | ------------------------------------------------- | ----------------------------------------------------------------------------- |
| `user.real.copy.subscription_update` | a copy started, changed, paused, resumed, stopped | `{ event, actor, subscription }`                                              |
| `user.real.copy.trade_opened`        | a copy of a leader's trade opened                 | `{ product, leader_id, trade }` or `{ product, leader_id, position, order? }` |
| `user.real.copy.trade_closed`        | a copied trade / position closed                  | same as `trade_opened`                                                        |

- `subscription` is the subscription object of
  `GET /user/copy/subscriptions` without the totals and the `leader`
  summary.
- `event`: `subscribed`, `settings_changed`, `paused`, `resumed`, `stopped`,
  `removed`, `stop_balance_hit` (the stop balance was reached), `drained`
  (the balance ran out). `actor`: `copier`, `leader`, `admin` or `system`.
- `product: "binary"` carries `trade` in the `open_trade.success` /
  `close_trade.success` shape; `product: "futures"` carries `position` (and
  the closing `order`) in the `futures.*` shape.

```json
{
  "event": "stopped",
  "actor": "copier",
  "subscription": {
    "leader_id": "6f1c2f0e-3b7a-4a55-9d0e-2c1f7f0b9a11",
    "status": "stopped",
    "leader_paused": false,
    "sizing_mode": "proportion",
    "proportion_percent": 50,
    "fixed_amount": 0,
    "balance_percent": null,
    "stop_balance": 0,
    "min_trade_amount": 0,
    "max_trade_amount": 0,
    "copy_binary": true,
    "copy_futures": true,
    "copied_trades": 14,
    "created_at": 1753448136250,
    "updated_at": 1753448236250
  }
}
```

The socket is fire-and-forget like every other push: after a reconnect
re-read `GET /user/copy/subscriptions` and the two copy lists.

**Server-to-server (postbacks).** The same moments reach your server without
a socket, through the postbacks you configure in the partner cabinet for your
referral links (same URL builder, retries and `id` for dedup as every other
postback):

- `COPY_SUBSCRIPTION` — a copy subscription changed. `copy_event` names the
  change in upper case (`SUBSCRIBED`, `SETTINGS_CHANGED`,
  `PAUSED`, `RESUMED`, `STOPPED`, `REMOVED`, `STOP_BALANCE_HIT`,
  `LEADER_DISABLED`, `DRAINED`), `copy_actor` the `actor`, `copy_status` the
  subscription's status after it. Also `leader_id`, `sizing_mode`,
  `proportion_percent`, `fixed_amount` and `stop_balance` (USD),
  `balance_percent` (only with `BALANCE_PERCENT`), `free_balance`.
- Copied trades are the usual `ORDER_OPEN` / `CLOSE_ORDER` postbacks; a copy
  carries `leader_id`, a trade of the user's own does not.

A change made by our staff or in the partner cabinet (a leader switched off
by the platform, a copy profile disabled by its owner) is not sent yet; read
`GET /user/copy/subscriptions`.

### Realtime prices

Available after `user.auth`. Subscribe by `asset_id` — assets from
`GET /pairs/binary` and instruments from `GET /pairs/forex` (a futures id is
dropped like an unknown one):

```js
socket.emit('price.subscribe', { assets: [66, 67] })
// ← 'price.subscribed'  { "assets": [66, 67] }  (current list; unknown and futures assets dropped)

socket.emit('price.unsubscribe', { assets: [67] })
// ← 'price.unsubscribed' { "assets": [66] }
```

Server pushes `price.update` (Buffer, like every data event) as a
compact tuple in the FIXED order `[asset_id, price, timestamp]`:

```json
[66, 1.14577, 1753448136250]
```

Binary assets and forex instruments can be subscribed; a futures
`asset_id` is silently dropped from the `price.subscribed` ack, exactly like
an unknown one. For a forex instrument `price` is the chart price (the mid
the candles are built from); the tradeable bid / ask comes from
`forex.subscribe`. Ticks are coalesced to at most one update per asset per 250 ms
(latest wins). The streamed price is the chart/settlement price — it
matches both `GET /chart` and trade resolution. Subscriptions die with
the socket; re-subscribe after reconnecting.

## Getting started checklist

1. Ask the Binodex team to enable the Broker API for your partner
   account (and trading, if your product needs it).
2. In your cabinet, create an integration — you get the `client_id` and
   the `client_secret` (shown once). Register:
   - `redirect_uri`(s) — where the sign-in button sends the user back;
     scheme + host + path, matched literally;
   - `origins` — scheme + host only, for every domain your front-end
     calls the API from. Leave empty for a backend-only integration.
     For Broker Desk locally that is
     `http://127.0.0.1:3040/auth/callback` and `http://127.0.0.1:3040`.
3. You will also receive the base REST URL, the Socket.IO endpoint, and
   a test user with real and demo accounts on staging.
4. Fastest path: run Broker Desk (`broker-web`) against that client.
   For a custom product, mint widget sessions from your backend and
   complete the `ready` → `init` handshake. Do not put user or session
   values in the iframe URL.

If you want new users attributed to a specific campaign, pass one of
your own link codes as `ref` in the button URL (or as `partner_code` in
the email-OTP login).
