# Content Studio — release contract

## Sources
- Broker API partner README: closed trades, account mode, USD realized profit, millisecond timestamps, asset IDs, paginated history, candle data and copy leader statistics.
- https://github.com/binodex/broker-web : partner terminal, history-table, overview-board, pair-mark, global CSS and official chart-snapshot package. This is not the full platform UI. No repository license was identified; confirm reuse rights before copying source.
- Owner-supplied mint_code archive: result_shot, result_shot_mobile, result_shot_live, result_stats_mobile, session_card, session_chart and SVG assets. Do not reuse synthetic winning outcomes or hardcoded profit curves. Gilroy font files were not identified.
- Partner screenshots: visual references only, not evidence of profits or promotional terms.

## Product
One owner-only Telegram Mini App workflow: verified real/demo trades, private labeled illustrations, original screenshot import, text and button, preview, draft history, explicit approval, delivery and scheduling. Seven visual formats, six palettes where applicable, RU/EN. Automatic content drafts for trade closes, sessions, period reports, educational and verified promotional content. No public publication of fabricated results. No implied guarantees. Preserve demo disclosure.

## Rendering
Use shared UI components for preview/export; render verified immutable data snapshots, preserve loss and zero results, account mode and UTC. Original captures remain unmodified in appearance and private until independently verified. Official chart-snapshot supports forex and futures, requires a separate authorized API key and Chromium; do not assume OTC support or substitute its prices for binary settlement candles. Use Broker API candles for binary trades. Never log keys. Missing data must fail visibly rather than invent a chart.

## Acceptance gates
1. Visual comparison against supplied references at mobile and desktop sizes; inspect all formats, long symbols, large amounts, losses, zero results, empty data and localization.
2. Verify data reconciliation against broker account, complete pagination, deduplication and reconnect recovery.
3. Verify owner authorization, destination permissions, immutable approval revision, restart recovery, scheduling and no duplicate delivery.
4. Verify Chromium dependencies, rendering limits, resource consumption and actual production smoke test.
5. Verify local caption model availability and deterministic fallback; no external paid API requirement.
6. One integrated PR #124 into railway after CI and visual acceptance; verify deployment commit and runtime. Green CI alone is not visual acceptance.

## Known blockers
Exact main-platform UI and font rights not established; official chart key and runtime not verified; automated authenticated full-screen capture not established. Do not claim pixel identity or production readiness until demonstrated. Latest verified CI before this document: run 49928113591, commit 06e99e120c3df282b28ff9acf215b25aa10f0a52, success.
