# Result cards and captions for the channel (Binodex Broker API)

Images and captions of real trading results for the MINT channel (and the bot), in the form of
the owner's reference posts. Code lives in the MINT runtime (`mint/bot/services/`).

## Data path (no generated numbers)

```
Binodex GET /v1/broker/user/trades (is_demo=false, and true for demo posts; per lead token)   ← trade_sync (every few min)
        └─ SQLite `trades` (+ open_price / close_price, added by ALTER on old DBs)
             └─ channel_results.rows(CHANNEL_RESULTS_BUIDS)  → result_model.summarize → Summary
                  ├─ channel_cards.render_series / render_day / render_table   (Pillow PNG, 1179 px)
                  └─ channel_copy.series_caption / stats_caption / table_caption (Telegram HTML)
                       └─ channel_posts (Kyiv schedule, once per slot) → our channel
```

* `result_model` — pure: `Trade`, `Summary`, `trades_from_api` (rejects rows of the other account
  kind with `AccountMismatch`, skips pending trades — a trade past expiry without a result is never a
  loss —, dedupes by id), formatting. Money is `Decimal` everywhere; float is used only for pixels.
* `channel_cards` — three cards in the platform's look: **Trade History** (series cards, each with its
  Trade ID so anyone can find it in the platform history), **Statistics** (profit dynamics chart and
  8 tiles), **trade table** (pair, side, open/close price or time, result, totals). `en` and `ru`.
  Demo data is labelled (account switch, pill, footer). `sample=True` stamps a red banner and
  diagonal SAMPLE/ОБРАЗЕЦ watermarks.
* `channel_copy` — captions and button labels (see below).
* `broker_api.closed_trades / closed_trades_since` — always send `is_demo` explicitly (the API
  returns both kinds when it is omitted).

## Posts and schedule (Kyiv time, off by default: `CHANNEL_POSTS_ENABLED` / admin toggle)

| kind | when | content |
|---|---|---|
| `morning` | 09:00 | text, no figures |
| `daystats` | 10:00 | Statistics card for yesterday + «Статистика бота за …» |
| `weekstats` | Mon 11:00 | Statistics card for last Mon–Sun |
| `promo` | Mon, Thu 13:00 | promo code post, only when configured (community form Mon, official form Thu) |
| `series` | 14:00, 20:00 | latest real series (losses shown), never the same series twice |
| `daytrades` | 17:00 | Table of yesterday's trades + exact total |

One rhythm per channel (`channel_gap`): at least 45 minutes between scheduled posts, counting the
autopilot's digest, Live Hall evening and weekly tables. A post that comes too soon waits inside its
two-hour window and goes out on the next tick after the gap.

No source account or no trades → no post. While the autoposts are on, `channel_alerts` tells the
owners (once, then at most daily while it lasts) when a source account never signed in to the bot,
its sign-in expired, or it has no closed trade of the posted kind (demo or real) for 24 hours. `/postpreview [kind|all]` (owners only) sends the post to
the owner's DM instead of the channel and takes no schedule slot.

## Caption rules (`channel_copy`)

Form taken from the references: bold first line with the result («🔥🔥🔥 +$1 350. 5 сделок. Ни одного
минуса.»), short lines, an empty line, a CTA line with 👇, buttons under the post («🚀 Запустить
АВТОТРЕЙД ДЕМО» red, «💰 Внести депозит» blue, «✉️ Написать нам»), promo code between arrows
(«➡️➡️ MINT50 ⬅️⬅️») or as the official «🎁 New bonus just dropped!» post with a
«Website · iOS app · Android App» links row. Every post ends with a one-line risk note.

Not written, whatever a reference does: that the bot will earn money for the reader or that a deposit
will make money; projected income tables; counters that are not from data («414 человек уже
торгуют…»); a persona; personal gifts; countdown timers. 🔥 only when the result is above zero; the
number of losing trades is always stated; «losses are on the card too» only when the card shows the
whole series.

## Configuration

| variable | meaning |
|---|---|
| `CHANNEL_POSTS_ENABLED`, `CHANNEL_POSTS_LANG` (`en`/`ru`) | autoposts on, caption language |
| `CHANNEL_CARDS_LANG` (`en` default / `ru`) | language of the cards; `en` = the platform's own UI, as on the reference screenshots |
| `CHANNEL_CARDS_STYLE` (`app` default / `desk`) | `app`: the binodex.app mobile screens of the owner's reference screenshots (`channel_cards.py`); `desk`: the Broker Desk trading terminal of binodex/broker-web (`channel_cards_desk.py`). Profit Studio has the same «Вид» switch per card. A value set on the server wins over the default. |
| `CHANNEL_RESULTS_BUIDS` | Binodex user id(s) whose real trades are shown |
| `CHANNEL_RESULTS_DEMO` | `true`: autoposts use the DEMO trades of the same account. The card is the same layout with the platform's own demo mark (the «Demo Account» tab of the stats card, a big mint «Demo Account» badge on the series and trades cards, a «DEMO account: virtual money» line). The caption says nothing about the demo, because the card already shows it big; only the Broker Desk style, which has no big badge, keeps one short «Демо-счёт.» line in the caption. `/postpreview … demo`, `/postnow … demo` and the Profit Studio «Счёт: Демо» switch do the same for one post. |
| `BOT_PUBLIC_URL`, `PLATFORM_DEPOSIT_URL` / `PARTNER_REF_URL`, `MANAGER_USERNAME` | button targets; a missing one hides its button |
| `CHANNEL_PROMO_CODE`, `_PERCENT`, `_TERMS` (+ optional `_UNTIL`, `_MIN_DEPOSIT`, `_MAX_BONUS`) | promo post; all three required, terms in the owner's words; no post after `_UNTIL` |
| `CHANNEL_WEBSITE_URL`, `CHANNEL_IOS_URL`, `CHANNEL_ANDROID_URL` | links row under promo posts |
| `CHANNEL_POSTS_TARGETS` | several chats: `-1001234567890:ru,@our_channel_en:en`; empty = the one autopilot channel |
| `CHANNEL_PREMIUM_EMOJI` (`true` default) | Binodex premium emoji in captions and button icons |
| `BROKER_API_URL`, `BROKER_CLIENT_ID`, `BROKER_CLIENT_SECRET` | Broker API access (lead tokens come from the bot's OAuth / email-OTP sign-in) |

## Delivery

* **Where:** `CHANNEL_POSTS_TARGETS` (each chat with its own caption language), else the autopilot
  channel (`/apchannel` → `CHANNEL_ID` → `/channel` → public `COMMUNITY_URL`). The bot must be an
  admin who can post in a channel, a member who can write in a group. Every target claims its own
  slots, so one failing chat neither blocks nor repeats another; a series goes to each target once.
* **Source freshness:** `trade_sync` pulls trades only for accounts whose sign-in to the bot is
  still valid (it never refreshes tokens in the background, to avoid racing the trading engine).
  `/postpreview` prints, per source account, until when the sign-in is valid and the last synced
  trade, so an expired sign-in is visible before the channel goes quiet.
* **Publish now:** `/postnow kind [ru|en] [@chat|-100…]` (kinds: series, daystats, daytrades,
  weekstats, promo, promo_official, morning). The owner gets the exact post as a preview plus
  «Опубликовать» / «Отмена»; only the confirm sends it, to the named chat or to every autopost target.
  Independent of the schedule and `CHANNEL_POSTS_ENABLED`; a series already in that chat is refused.
* **Editing a post's text (`post_edit.py`):** the /postnow confirm has «✏️ Изменить текст» (one per
  caption language): the owner's next message (formatting, links and premium emoji kept, `/cancel`
  to drop) replaces the caption, a new preview is shown, then the same confirm. After publishing,
  «✏️ Изменить в <chat>» edits the post already in the channel (`editMessageCaption` /
  `editMessageText`, buttons kept). The published-post links live in memory for 7 days and are lost
  on a bot restart; scheduled autoposts have no edit button. A demo post whose card shows the big
  «Демо-счёт» badge needs no demo words in its text; any other demo post whose new text lost the
  word «демо»/«demo» gets a short «Демо-счёт.» line, a sample gets its «SAMPLE» mark; Telegram's
  1024 / 4096 limits are checked before sending. Profit Studio has the same: «Текст поста» under
  any draft (Binodex card, editorial, real/demo selection, AI drafts of the content autopilot) is
  the whole text, freely editable, with the same marks kept (plain-text drafts: «Демо-счёт.» /
  «Условный пример»).
* **Owner preview:** `/postpreview [kind|all] [ru|en] [@chat|-100…]` sends the post to the owner's DM,
  or to a test chat the owner names; no schedule slot is taken.
* **Premium emoji:** captions are built with ordinary emoji; on send, `channel_copy.premium` wraps the
  ones that have a twin in `bot/premium_emoji.py` (the owner's Binodex set; it is the allow-list) in
  `<tg-emoji>` with the glyph as fallback, and button emoji become `icon_custom_emoji_id`. If Telegram
  answers Bad Request, the same post is sent again with ordinary emoji. Whether the custom ones
  render depends on the bot's rights in that chat, so check with `/postpreview … @test_chat`.

## Preview tool

```
cd mint
python -m bot.services.result_preview --sample --posts --lang ru --out previews/   # fixture, stamped SAMPLE
BINODEX_ACCESS_TOKEN=… python -m bot.services.result_preview --api --day 2026-12-16 --posts --out previews/
python -m bot.services.result_preview --db --day 2026-12-16 --posts --out previews/
```

`--posts` also draws whole posts (card + caption + buttons, `result_post_mock`) and writes
`captions-<lang>.html`. The token is read from the environment only and never printed or stored.

## Known gap (not changed here)

`result_shot_mobile.py` / `result_stats_mobile.py` draw **seeded random winning trades** styled as a
Binodex «Real Account». They are not real trades. Two paths send them to leads in DM:
`result_push.py` (env `RESULT_PUSH_ENABLED`, off by default) and the base dispatcher
`push_dispatch` (admin toggle «Диспетчер основы», file flag `push_dispatch.on`), whose default push
kind is `result`. Whether that toggle is on in production is not visible from the code. These
pictures should be switched to this real-data path, or the `result` kind turned off.

## Profit Studio (admin mini app)

Profit Studio opens on «Карточки Binodex · сделки счёта»: the same cards and captions as the channel
posts (series, today / yesterday / last week statistics, trades table), from the CHANNEL_RESULTS_BUIDS
account, real or demo. A demo card keeps the platform's demo mark on the image; the caption carries no demo wording
(Broker Desk style: one short «Демо-счёт.» line, kept on edit). «Образец макета» draws the stamped sample fixture and goes to
the owner's own chat only.

### binodex.app style (`CHANNEL_CARDS_STYLE=app`, default)

`channel_cards.py` reproduces the owner's reference screenshots of binodex.app
(`reference-images/`, two batches), measured on them: 393 pt wide at 3 px/pt (1179 px), colours
sampled from the screenshots, and the layout of each screen:

- series = the trade-history modal: icon tile, title and subtitle, a × close mark (real) or the
  «Demo Account» pill (demo), 158 pt trade cards (pair, OTC, UP/DOWN, Sum, Profit, percent pill,
  shield, share), the open / close / duration footer and «View All Trades»;
- statistics = the account panel: product selector with the Binodex mark, Today / Yesterday /
  date, the account switch, «Profit dynamics» with an hourly cumulative chart (daily for a week;
  every point is an exact Decimal sum, the last is the period net; smoothing is for pixels only),
  the tooltip «16 DEC, 21:00», top and $0 labels, and eight stat tiles;
- table = the trades modal: header row, 53 pt rows with pair, side, open, close, result, share and
  shield, «+N more» and the totals.

Icons and mark come from the platform's own SVG sources in `mint/bot/assets` (the same files
the earlier MINT screenshots used): the `trade-ui-*` icons of `binsprites.json` (clock tile,
arrow, share, opening clock, closing flag, stopwatch, close), the check shield and the Binodex
mark `binui/leaf.svg`, drawn by `svg_icons.py` (a small Pillow rasterizer, no native library).
The pair icon follows the app's 40×28 box: two 24 pt flags, the quote 14 pt to the right in a
2 pt ring of the card colour. Only the look was taken from those renderers; their generated
trades (seeded series, «always in profit» totals) are not used anywhere in these cards.

Font: the platform uses Gilroy (commercial, not shipped). If licensed `Gilroy-{Regular,Medium,
SemiBold,Bold}.ttf` are put in `assets/fonts`, they are used. Otherwise Outfit (OFL,
`assets/fonts/Outfit-Variable.ttf`), the closest free match for digits and Latin, and Onest for
Cyrillic text, since Outfit has none.

### Broker Desk style (`CHANNEL_CARDS_STYLE=desk`)

`channel_cards_desk.py` draws the cards as the public `binodex/broker-web` terminal («Broker Desk»)
looks at phone width (393 CSS px), using its own tokens and components:

- tokens of `src/app/globals.css`: background `#0b0e11`, sidebar `#0e1116`, secondary `#1e2329`,
  border `#2b3139`, text `#eaecef`, muted `#848e9c`, primary `#80f6bc`, up `#0ecb81`, down `#f6465d`,
  radius 2–6 px; font IBM Plex Sans (OFL, `assets/fonts/IBMPlexSans-*.ttf`);
- header of `app-shell.tsx` (the BrandMark path drawn exactly, «Broker Desk», DEMO | REAL switch);
- «History» panel of `history-table.tsx`: Clock3 icon, TerminalJump chips, Closed/Open and
  All/Real/Demo segments, `MobileRow` rows (PairMark, OTC, side, REAL/DEMO badge, amount,
  open → close price, time · `#id`), the Prev / Next bar;
- statistics as `overview-board.tsx`: `Stat` cells, the board's ID / Side / Amount / Result / Time
  table, and the net result as a `price-chart.tsx`-style area series (step line: the value changes
  only at a trade's close).

The terminal has no source column data in our `trades` table, so the Source chip is not drawn.
Demo: the header switch, the History segment and every row badge say DEMO, and the footer reads
«DEMO ACCOUNT · virtual money».

## Profit Studio: generation without «Образец» (17.12)

- With «Образец макета» off, the card is built from the source account's trades in the `trades` table
  (real or demo, as chosen). If the chosen account has no trades in the card's window, the error now
  says so and names how many trades the OTHER account kind has there (usual cause: the «Счёт» switch).
  The reason is shown in red under the settings and in the toast; while it runs the status line says so.
- trade_sync: a Broker API row without `is_demo` is stored as the account kind that was asked for
  (`?is_demo=true/false`), not as real; such rows stored earlier as real are relabelled on the next sync.
- Any unexpected render error is logged and the owner gets a plain message instead of «Ошибка сервера».
- Backend for picking trades (`profit_bx_trades`, `build(..., trade_ids=...)`): the card and caption use
  exactly the ticked trades of the chosen account kind; a subset says «выбранные сделки: N из M за …»
  in the caption. The picker UI follows in the next change.

## One demo mark on the card; choosing where to publish (21.12)

- On top of #178: a demo card no longer has the «ДЕМО-счёт: виртуальные деньги…» footer line (app and
  desk), and the desk style draws no DEMO badge on each trade. The one mark is the card's «Демо-счёт»
  badge / account switch. Samples keep every «ОБРАЗЕЦ» mark and stay owner-only (server-side check).
- Profit Studio «Получатель» lists the autopost chats (CHANNEL_POSTS_TARGETS / autopilot channel).
  /postnow takes «себе»; under the preview it offers «Только в <чат>» per chat and «Только себе в бот».
- Caption variants (`bot/services/caption_variants.py`): Profit Studio gives up to 3 wordings of a Binodex
  card's caption and a «🔄 Другой вариант текста» button; /postnow has the same button under the preview.
  Only the hook on top and the «👇 …» call to try the bot change; every figure, the picked-trades note and
  the risk line stay. Wording comes from the AI (Profit Studio's provider) when it answers within 8 s and
  passes `trade_posts.clean_line` (no digits, links, «гарантия», «без риска», income promises), otherwise
  from fixed pools. A red result never gets a fire hook.
