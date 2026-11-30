# Art sources

All raster art in `assets/cards/` and `webapp/static/img/` is rendered in Blender 5.3 (Cycles, CPU) from
`assets/src/render3d.py` — no stock images, no third-party IP, no text baked into the raster.

Re-render one scene (needs `pip install bpy`, Python 3.13):

    python assets/src/render3d.py level3 out.png 1280 640 64

Scenes: `level1..level5`, `in_market`, `profit`, `loss`, `support`, `splash`, `avatar01..avatar24`,
`onb1..onb11`, `mascot_wave|point|cheer`.

Onboarding renders are post-processed (text zone and close-button corner dissolved into `#0B0E13`):

    python assets/src/render3d.py onb3 full3.png 1056 594 40   # for k in 1..11
    python assets/src/onb_post.py <dir with full1..11.png> webapp/static/img

| File | Scene | Size |
|---|---|---|
| assets/cards/level-N.jpg | levelN | 1280×640 |
| assets/cards/in-market.jpg | in_market | 1280×640 |
| assets/cards/profit-hero.jpg / loss-hero.jpg | profit / loss | 1408×1040 |
| assets/cards/bot-avatar.png | splash | 512×512 |
| webapp/static/img/support-hero.webp | support | 1152×708 |
| webapp/static/img/splash.webp | splash | 1024×1024 |
| webapp/static/img/avatar-NN.webp | avatarNN | 132×132 |
| webapp/static/img/onboarding-NN.webp | onbN (+ onb_post.py) | 1056×594, WebP q82 |
| webapp/static/img/mascot-{wave,point,cheer}.png | mascot_* (transparent, shadow catcher) | 360×360 |

Onboarding topics follow our product (`ONB` in `webapp/static/app.js`), not the reference app: welcome,
demo account, Telegram, 5 levels, risk protection, copytrading, your money stays on Bybit, themes,
indicators, transparency, final.

Still missing: the bull-and-bear chart backdrop (DESIGN-SPEC 12.5). Two animal heads need sculpting or an
image generator; until then the chart has no backdrop (plain `--bg`), nothing fake stands in for it.
The slot is `webapp/static/img/chart-backdrop.webp` (1152×1230, monochrome, max brightness #4A5060).

Fonts in `assets/fonts/`: Onest and JetBrains Mono, SIL Open Font License 1.1. The Mini App serves
Latin+Cyrillic WOFF2 subsets of them from `webapp/static/fonts/` (made with `pyftsubset`), no font CDN.
