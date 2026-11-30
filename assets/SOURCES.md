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
| assets/cards/level-N.jpg | `assets/blender/scenes/level1..5.py` | 2560×1280 |
| assets/cards/in-market.jpg | `assets/blender/scenes/in_market.py` | 2560×1280 |
| assets/cards/profit-hero.jpg / loss-hero.jpg | `assets/blender/scenes/result.py` | 1408×1040 |
| assets/cards/bot-avatar.png | `assets/blender/scenes/splash.py` | 512×512 |
| webapp/static/img/support-hero.webp | `assets/blender/scenes/support.py` | 1152×708 |
| webapp/static/img/splash.webp | `assets/blender/scenes/splash.py` | 1024×1024 |
| webapp/static/img/avatar-NN.webp | `assets/src/hero3d.py avatarNN` (rendered 396², see below) | 132×132 |
| webapp/static/img/onboarding-NN.webp | onbN (+ onb_post.py) | 1056×594, WebP q82 |
| webapp/static/img/chart-backdrop.webp | `assets/blender/scenes/chart_backdrop.py` (low-poly bull and bear, monochrome, max #4A5060) | 1152×1230 |
| webapp/static/img/mascot-{wave,point,cheer}.png | mascot_* (transparent, shadow catcher) | 360×360 |

Onboarding topics follow our product (`ONB` in `webapp/static/app.js`), not the reference app: welcome,
demo account, Telegram, 5 levels, risk protection, copytrading, your money stays on Bybit, themes,
indicators, transparency, final.

Two pipelines coexist while the set is migrated: `assets/blender/` (shared rig in `common.py`, props in
`props.py`, finishing in `post.py`; `python assets/blender/render.py <scene> [--preview]`) now produces the
bot cards, support header, splash, bot avatar and chart backdrop; the rows still pointing at
`render3d.py` come from the older pipeline and will be replaced scene by scene.

Fonts in `assets/fonts/`: Onest and JetBrains Mono, SIL Open Font License 1.1. The Mini App serves
Latin+Cyrillic WOFF2 subsets of them from `webapp/static/fonts/` (made with `pyftsubset`), no font CDN.

### Copytrading avatars (`assets/src/hero3d.py` + `assets/src/hero_post.py`)

24 abstract forms (sphere in a ring, torus, rounded cube, pyramid, capsule, crossed rings, sphere pair,
disc), each in chrome / gold / mint glass / obsidian on `#2E344A`, filling about 70% of the frame:

    python assets/src/hero3d.py avatar07 raw.png 396 396 64
    python assets/src/hero_post.py raw.png webapp/static/img/avatar-07.webp 132 132 "#2E344A" --bloom 0.2 --quality 82
