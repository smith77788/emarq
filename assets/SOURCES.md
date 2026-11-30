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
| assets/cards/level-1…4.jpg | `hero3d.py levelN` | 2560×1280 |
| assets/cards/level-5.jpg, in-market.jpg | `assets/blender/` pipeline, see `assets/cards/SOURCES.md` | 2560×1280 |
| assets/cards/profit-hero.jpg / loss-hero.jpg | `hero3d.py profit` / `loss` | 1408×1040 |
| assets/cards/bot-avatar.png | `hero3d.py splash` | 512×512 |
| webapp/static/img/support-hero.webp | `hero3d.py support` | 1152×708 |
| webapp/static/img/splash.webp | `hero3d.py splash` | 1024×1024 |
| webapp/static/img/avatar-NN.webp | `hero3d.py avatarNN` (rendered 396², downscaled) | 132×132 |
| webapp/static/img/chart-backdrop.webp | `hero3d.py backdrop` + `--mono` | 1152×1230 |
| webapp/static/img/onboarding-NN.webp | `render3d.py onbN` (+ onb_post.py) | 1056×594, WebP q82 |
| webapp/static/img/mascot-{wave,point,cheer}.png | `render3d.py mascot_*` (transparent, shadow catcher) | 360×360 |

### Hero set (`assets/src/hero3d.py` + `assets/src/hero_post.py`)

Bot banners, PROFIT/LOSS heroes, support, splash, avatars and the chart backdrop come from `hero3d.py`
(lathe-turned trophy and stopwatch, frosted-glass BLACKBOX mark, glass level columns with glowing cores,
mint bokeh). `hero_post.py` adds a light bloom, dissolves the edges and the text zone into the UI
background and exports. Exact commands per file:

    python assets/src/hero3d.py level3 raw.png 2560 1280 48
    python assets/src/hero_post.py raw.png assets/cards/level-3.jpg 2560 1280 "#0B0E13" --top 0.08 --bottom 0.03 --left 0.30,0.50 --bloom 0.3 --quality 88
    python assets/src/hero3d.py profit raw.png 1408 1040 64      # loss: same, --bloom 0.15
    python assets/src/hero_post.py raw.png assets/cards/profit-hero.jpg 1408 1040 "#0B0E13" --top 0.06 --bloom 0.3 --quality 90
    python assets/src/hero3d.py support raw.png 1152 708 64
    python assets/src/hero_post.py raw.png webapp/static/img/support-hero.webp 1152 708 "#242A3A" --top 0.08 --bottom 0.30 --quality 82
    python assets/src/hero3d.py backdrop raw.png 1152 1230 64
    python assets/src/hero_post.py raw.png webapp/static/img/chart-backdrop.webp 1152 1230 "#242A3A" --mono "#242A3A,#464C5C" --top 0.0976 --bottom 0.065 --bloom 0 --quality 90
    python assets/src/hero3d.py avatar07 raw.png 396 396 64
    python assets/src/hero_post.py raw.png webapp/static/img/avatar-07.webp 132 132 "#2E344A" --bloom 0.2 --quality 82

The chart backdrop is a Blender draft: faceted low-poly bull and bear heads (voxel-remeshed primitives),
mapped to the monochrome ramp `#242A3A → #4A5060` required by DESIGN-SPEC 12.5. It can be swapped for a
generated image later; keep the size, the ramp and the empty centre (x 0.40…0.60).

Onboarding topics follow our product (`ONB` in `webapp/static/app.js`), not the reference app: welcome,
demo account, Telegram, 5 levels, risk protection, copytrading, your money stays on Bybit, themes,
indicators, transparency, final.

Fonts in `assets/fonts/`: Onest and JetBrains Mono, SIL Open Font License 1.1. The Mini App serves
Latin+Cyrillic WOFF2 subsets of them from `webapp/static/fonts/` (made with `pyftsubset`), no font CDN.
