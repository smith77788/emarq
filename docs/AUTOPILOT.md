# MINT Autopilot

`mint/bot/autopilot/` runs the viral layer by itself. Stage 1 (this file): self-management of the running system.

- **Supervisor.** `hall`, `ai_cards`, `round` loops run under a watchdog (every 15 s). A crashed service restarts
  immediately, then after 5/15/60/300 s; a service without a heartbeat for max(90 s, 12 periods) is restarted as hung.
  Three restarts in 30 min alert the admins. A service cancelled at shutdown is not restarted.
- **Load control.** Three Telegram 429s in 5 min: live-hall cap ×0.75 (newest halls paused with Resume), edit pace +0.5
  (max ×3). After 15 quiet minutes: +10 % cap, −0.5 pace, step by step back to the configured values.
- **Quote health.** No Binodex quote for 5 min → one alert; one "recovered" message when quotes return.
- **Housekeeping** 04:00 Kyiv: old hall votes (14 d), gone/draft halls (7 d), AI cards (30 d), share counters (90 d).
  Scores are kept.
- **Morning report** 10:05 Kyiv to `ADMIN_TG_IDS`: halls, players, rounds, week leader, AI accuracy, sends, restarts.
- **Switches** (`autopilot_setting`): `hall`, `ai_cards`, `round`, `charts`, `hall_cap`; applied instantly, kept across
  restarts. Admin panel: `/autopilot` (status, toggles, cap ±50, clean now, report now). Journal: `autopilot_event`.

Alerts and reports go only to `ADMIN_TG_IDS`. Tests: `tests/test_autopilot.py`.

## Stage 2: personal reasons to come back (`retention.py`, switch `retention`)

Every 10 min, players active in the games in the last 14 days get at most one reason built from their own play:
week closing while in the top 10 (`week_end`), 1–3 points from the World Round top 10 (`near_top`), their Live Hall
team on a 3+ win streak while they are away (`streak`), their team playing without them for a day (`hall_live`),
their top favourite pair moving ≥ 0.5 % in an hour (`fav_move`), beating MINT AI yesterday (`rematch`).

Limits: quiet hours 22:00–09:00 Kyiv; 1 message a day, 3 a week, a cooldown per reason; 200 per pass; no message
while any funnel push reached the player in the last 4 h, and every send is written to the shared `push_log`
(`db.note_push`), so the funnel's gap counts it too. Each message has «🔕» (`rt:off`); `/notify` turns them back on;
a blocked bot is an opt-out. **Engagement only**: no deposit prompts, no fake wins; the deposit funnel is untouched.

## Stage 3: channel on autopilot (`channel.py`, switch `channel`, setting `channel_id`)

Default channel `-1002543037021` (change: `/apchannel -100…`; `/channel` is the separate BLACKBOX editor). The bot must be a channel admin with post rights.
Kyiv schedule, each post at most once (`channel_post` claim) and only within 3 h of its time:
12:00 digest (payouts, movers, MINT AI's real accuracy), 19:00 Live Hall invite (week's world table, «launch the hall
in your chat» button), Monday 10:30 last week's results (World Round top 3 with prizes, hall top 3; skipped when
nobody played). A failed post releases its claim, retries in 10 min and alerts the admins. Panel button
«📣 Проверить канал» posts a digest now. Channel posts carry only url buttons (Telegram rejects inline-mode
buttons in channels): `?start=channel`, `?start=cats`, `?startgroup=league` for the hall. Tests: `tests/test_retention_channel.py`.

## Stage 4: personal goal of the week (`challenge.py`, switch `challenge`)

Each active player gets one goal a week built from their own last week, one step above it: mostly Live Hall →
hall votes (+20 %, at least +5); 10+ World Round calls → correct calls (+2); some calls → resolved calls (+3);
nothing → 5 calls. Progress is read live from `league_pred` / `hall_vote`. A reached goal pays 20–30 Mints once
(`challenge.paid_at` and `leads.tokens` in one transaction, like World Round prizes). `/challenge` shows the goal and
progress. Retention adds two reasons: the new goal (Mon–Tue, nothing done yet) and "almost there" (Thu+, 60 %+).

## Stage 5: chat leagues (`chats.py`, switch `chats`)

Monday 11:00–14:00 Kyiv, each chat league with players last week gets its week: top 3, its place among chat leagues,
buttons to play and to start a Live Hall in that chat. Once a week per chat (`chat_autopost`), never an empty post.
A group admin turns it off with `/mint_quiet` and back with `/mint_loud`; a chat that removed the bot is switched off.
Tests: `tests/test_challenge_chats.py`.

## Stage 6: groups, channel comments, traffic sources

- **Group welcome** (`community.py`, switch `welcome`): when the bot is added to a group it introduces itself once
  (again only after 30 days): chat league «join» button, `@bot зал`, `@bot ии eur`, `/mint_quiet`. The chat is
  remembered for chat leagues.
- **Channel comments** (`community.py`, switch `comments`): in the channel's discussion group, a comment under a
  channel post asking a common question (start, demo, deposit, withdrawal, is it safe, Mints) gets a short factual
  answer with a bot link. One answer per person per hour, 5 per post per hour; commands are never taken. The bot
  must be an admin of the discussion group to see comments.
- **Traffic sources** (`sources.py`): new people by first touch (referral / start tag / direct) with how many
  registered and deposited (people, not amounts). In the morning report and `/sources [days]` (owners).
Tests: `tests/test_community_sources.py`.

## Stage 7: real results in the channel and pushes (`results.py`, `results_card.py`, switch `results`)

Owner names the Binodex account(s) whose trades are shown: `/apresults 127696` (real) or `/apresults 127696 demo`;
`/apresults off` stops. Source is the `trades` table filled by `services/trade_sync.py`; nothing is generated.

- **20:00 Kyiv `series`**: the account's latest run on one asset (gaps < 10 min, closed within 24 h), drawn as a
  «Trade History» card. Losses (red, real minus) and refunds stay on the card and in the caption.
- **09:30 Kyiv `daystats`**: yesterday's «Profit dynamics» card: cumulative net curve, trades, win rate,
  plus/minus count, volume, net, best trade.
- Every caption and card carries the account kind (real/demo) and a risk line. No account or no trades → no post.
- **Pushes**: `push_dispatch` «результат» and the legacy `result_push` now send that same real series. The earlier
  seeded-random screenshot (always N of N in profit) and the random «N человек уже торгуют» line are no longer sent;
  with no real series the dispatcher picks another push instead.
Tests: `tests/test_real_results.py`.
