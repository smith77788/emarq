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
Next stages: personal retention (engagement only, frequency caps, quiet hours) and channel/chat autoposting.
