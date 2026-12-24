# BinoDex App administration

The previous editor was reachable only through /channel, and the upstream
registration flow hid the bottom keyboard from unregistered users. Administration
is now a separate private-chat console, independent of broker registration.

## Visibility

- /admin opens the dashboard for authorized staff, or explains the denied access
  and shows only the caller's Telegram ID.
- /start shows a persistent Administration button to staff even before registration.
- Existing environment admins get scoped Telegram command menus at startup.
- A newly enrolled owner gets both the scoped menu and persistent keyboard immediately.

## Sections

Channel connection; paginated publication queue and previews (including real
photo/video); publication confirmation; cancellation and planning for tomorrow;
text/media draft input; material library; 1–3 daily posting presets and timezone;
actual campaign-start counts; editor pause/resume; owner-only paginated users and
ID search; role grants/revocation; system health/DB checks; and an operations audit.
The console does not modify balances, broker keys or live trading permissions.

## Owner enrollment

ADMIN_SETUP_HASH stores SHA256 of a random, single-use enrollment code;
ADMIN_SETUP_EXPIRES_AT is its expiry Unix timestamp. Only the hash is configured
in Railway; the plaintext is delivered privately to the project owner. Neither
value is included in the repository or any admin screen. `/admin_setup <code>`
atomically records the used digest and grants the caller owner role. Reuse,
expiry and wrong codes grant nothing. Existing environment admins retain access.
Opening /admin, supplying an ID or being first to start the bot never grants a role.

The action logger masks token-shaped command arguments and records only the
command name; the audit records enrollment without storing the code.

Schema v1 creates roles, enrollment claims and audit tables idempotently, with an
integrity-checked backup before the first migration.

Roles are read from the durable MINT DB on every privileged action. Owner can
manage editor roles; editor may manage only content. Owners and environment admins
cannot be removed through the console; editor cannot grant or elevate roles.
Registration middleware exempts only authenticated staff editorial/admin callbacks.
Screens, direct callbacks and FSM inputs all enforce authorization server-side.

Tests cover atomic enrollment, expiry and reuse, scope separation, protected
owners, immediate revocation, forged callbacks, denied-entry explanations, actual
menus before broker registration and command-secret redaction.

## Visual panel (Mini App `/admin-app`)

Source lives in `mint/web/admin_ui/` (`index.html`, `admin.css`, `admin.js`) and is assembled into one
no-store response by `mint/web/admin_app.py`. Navigation is a single header button with the current
section; tapping it opens all sections grouped (Работа с лидами, Контент, Аналитика, Управление), each
with a one-line purpose and a counter of open items.

- «Главное»: the «Требует внимания» queue (`attention` action), today's KPIs and quick actions.
- «Переменные» (`env`, owner only): bot settings grouped. Only explicitly listed boolean flags show their values; URLs and other settings show configuration status only.
- New sections: add an entry to `SECTIONS` in `admin.js`; to feed the attention queue, call
  `bot.services.admin_panel.register(async_source)` returning items `{id, level, text, tab, count?, hint?}`.
