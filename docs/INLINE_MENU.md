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
