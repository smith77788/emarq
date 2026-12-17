# MINT inline menu

Ported from the Trump Curves inline menu (`smith77788/velvet-house-concierge`, `src/bot/inline.ts`, branch `main`).
Code: `mint/bot/inline_menu/` (router included before the league and registration routers). Tests: `tests/test_inline_menu.py`.

In any chat a user types `@<bot>` and picks a ready card from a readable list (article results: thumbnail, title, one line).

- **Console button** above the results: the user's Mints (registered) or the demo offer. It opens `?start=cats`,
  a category picker whose buttons return to a chosen chat with the inline field filtered. Nothing is sent until a card is tapped.
- **Categories:** `раунд/round` (World Round card), `пары/pairs` (broker pairs with live payout, paged by `next_offset`),
  `посты/posts` (ready posts), `разделы/sections` (my weekly rank, demo, chat league, FAQ, anti-fake).
- **Search:** `топ` (payout ≥ 90 %), `otc`, `валюты`, `крипто`, or any symbol fragment (`eur`, `btc`); words combine.
- **Quick-filter cards:** ready sets whose button keeps browsing inline in the receiver's chat.
- **Referral:** every button carries `?start=ref_<sender>`.
- **Pictures:** `assets/cards/*.jpg` served at `/inline-cards/` from `WEBAPP_BASE` (https only); without it cards are plain text.

Not ported (no MINT equivalent): profile catalogue, gifts, admin saved posts, Mini App `/send` catalogue.
Copy rules: real broker payouts and real league standings only, no profit claims, risk line on every pitch.
Unverified until deployed: live Telegram rendering of previews and the `/inline-cards/` host.

## Upgrades (25)

| # | Upgrade | Where |
|---|---------|-------|
| 1–3 | Live candlestick picture per pair, list thumbnail, timeframe in the query (`eur 5м`, `1ч`) | `menu.chart_jpeg`, `/inline-chart/<id>.jpg` |
| 4 | Price and change in the card title and text (fresh quote when ≤ 8 pairs found) | `menu.pair_text` |
| 5 | `🔄 Обновить` re-draws the card in the chat | `ip:r:*` |
| 6–9 | Live MINT AI call (`ии eur`): one per pair per minute, chat votes 👍/👎, settles itself on the real quote, honest daily accuracy | `live_ai.py` |
| 10–11 | ⭐ favourites (`избранное`), recent pairs (`недавние`), both lead the home list | `store.py` |
| 12 | Plain-word search: евро, доллар, фунт, иена, биткоин, эфир, золото, серебро… | `_ALIASES` |
| 13 | Movers `растут` / `падают` over the last hour | `extras.mover_cards` |
| 14 | Trading sessions (Sydney, Tokyo, London, New York) in Kyiv time | `extras.sessions_card` |
| 15 | World Round in the list with countdown and crowd split | `league.handlers._timer` |
| 16–18 | Top-10 of the week, humans vs MINT AI today, chat leagues | `extras` |
| 19–20 | My stats card, my invitation card with real referral counts | `extras` |
| 21 | Payout calculator `100 92` in Decimal, with the break-even hit rate | `extras.calc` |
| 22–23 | Market digest, help card with query examples | `extras` |
| 24 | Share counters (`chosen_inline_result`) and `/inlinestats` for admins | needs `/setinlinefeedback` in BotFather |
| 25 | Posts and sections ordered by real 7-day sends (`популярное`) | `extras.by_popularity` |

Quotes are cached per pair, interval and minute (`quotes.py`), so a keystroke never multiplies broker calls.

## Trade posts: `@bot сделки` (owner and admins only)

King, 17.12.2026. In any chat or channel the owner types `@<bot> сделки` (also `мои сделки eur`, `trades`) and
sees the newest profitable closed trades (30 days, up to 20) of the channel's source account
(`CHANNEL_RESULTS_BUIDS`, account kind `CHANNEL_RESULTS_DEMO`). Tapping one sends a ready post; typed in a channel,
that is the publication. Anyone else typing `сделки` gets the ordinary sections. Code: `inline_menu/trade_posts.py`,
tests: `tests/test_inline_trade_posts.py`.

- **Picture:** the trade's platform card (same renderer as channel series posts) at
  `/inline-trade/<id>-<lang>-<hmac>.jpg`, shown as a large preview above the text. Names are HMAC-signed with the bot
  token, so the route serves only cards the bot offered, and only profitable trades of the source account.
- **Text:** every number comes from the stored trade (pair, direction, stake, result, return, duration, close time).
  The AI (Profit Studio providers: `PROFIT_STUDIO_OLLAMA_URL` or `PROFIT_STUDIO_OPENAI_KEY` + `PROFIT_STUDIO_MODEL`)
  writes only a hook and a call to try the bot, never sees the numbers, and its lines are rejected on digits, links,
  markup, earning/income/guarantee/deposit words or invented crowds. No AI, a rejected answer or one slower than
  3.5 s → fixed wording; a late answer is cached for the next query.
- **Demo:** the app card style shows the big «Демо-счёт» badge, so the text says nothing about the demo. Without a
  picture (no https `WEBAPP_BASE`) or with the desk card style the text gets one «Демо-счёт.» line.
- **Buttons:** the channel's result buttons (`channel_posts.keyboard("series")`). Risk line on every post.

Unverified until deployed: live preview rendering, inline posting into the channel, the AI provider in production.
