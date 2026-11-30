# Live Hall (Живой зал)

A message that is an app. `@<bot> зал [name]` (or `hall`) in any chat sends one inline message; the first tap on
"▶️ Start" binds it to that chat (Telegram `chat_instance`) and the message keeps itself alive by edits.

- **One world clock:** every `ROUND_S`=90 s all halls play the same round on the World Round's FX pair:
  30 s voting, 60 s running, settled on the real 5 s Binodex quote (entry = close at the lock, exit = close at the end).
- **The chat is the player:** members vote ⬆️/⬇️ (one vote per person, changeable until the lock); the majority is the
  team's call; a tie sits the round out. MINT AI makes its own call at the lock (same indicator read as the engine).
- **Score:** weekly wins–losses, win streak, rounds that beat the AI, place in the world table of chats (`/halls`).
- **Spread:** "⚔️ Challenge another chat" opens the inline picker with `зал`; every hall carries the creator's referral.
- **Picture:** `/hall-chart/<slot>.jpg` renders the round's candles with the entry line; one image per 10 s serves all halls.
- **Limits:** at most `MAX_LIVE`=200 live halls; edits paced 5/10/15 s by load; three rounds without votes → pause
  with a Resume button; a deleted message drops its hall. Points only, no money, no stake.

Code: `mint/bot/floor/` (store, engine, handlers, texts); renderer `mint/bot/inline_menu/chart.py`.
Tests: `tests/test_live_hall.py`. Unverified until deployed: live edit cadence and previews in real Telegram clients.
