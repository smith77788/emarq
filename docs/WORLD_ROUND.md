# MINT World Round (Мировой раунд)

Viral game layer of the MINT bot: everyone in the world calls the same currency pair at the same time.

- **Round.** Every 5 minutes one FX pair from Binodex `pairs/binary` becomes the pair of the round (deterministic, the
  same for every player). A call is UP/DOWN with a 60-second horizon. Entry and exit are real 5s-candle closes;
  equal price = draw, missing quote for 10 minutes = void. Neither counts. No stake, no martingale, no chase.
- **Limits.** 10 calls per player per Kyiv day, one open call at a time (DB unique index).
- **Humanity vs MINT AI.** The first view of a round fixes MINT AI's call (same `indicators.analyse` the engine uses)
  on the same entry. Daily accuracy of all human calls vs the AI is shown on the round screen; a player who wins
  against the AI's opposite call gets a dedicated share button.
- **Round in any chat.** Inline mode: `@bot` in any chat posts a live round card; taps update the crowd split on the card.
  Results go privately, so a player must have started the bot. **Owner action:** enable inline mode in BotFather
  (`/setinline`), otherwise Telegram never delivers inline queries.
- **Weekly league.** Score = correct calls; tie-break accuracy, then earliest last win. Prizes 100/50/25 Mints for places
  1-3 with at least 5 resolved calls. Winners are fixed once per week, and each prize marks itself paid and credits
  `leads.tokens` in one transaction (no double pay on restart or concurrency).
- **Chat battle.** `/league` in a group shows the chat board; “Play for this chat” joins it. Chat score = sum of its best
  5 members. World chat ranking in the bot.
- **Referral.** Invite/share buttons use the existing `?start=ref_<id>` attribution.

Code: `mint/bot/league/` (store, service, handlers, texts), scheduler in `mint/bot/main.py`, `lg:` callbacks pass `RegGate`.
Tests: `tests/test_world_round.py` (real quote resolution, limits, AI, prizes exactly once, chat battle, bot screens).
Not verified against live Binodex quotes or real Telegram inline delivery.
