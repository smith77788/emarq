# Art sources

All raster art in `assets/cards/` and `webapp/static/img/` is rendered in Blender 5.3 (Cycles, CPU) from the
scene scripts in `assets/blender/scenes/` — no stock images, no third-party IP, no text baked into the raster.

Re-render one scene (needs `pip install bpy==5.3.0 pillow numpy`, Python 3.13):

    python assets/blender/render.py level3            # final, writes the file listed below
    python assets/blender/render.py level3 --preview  # half size, few samples, *.preview.* name

Scenes: `level1..level5`, `in_market`, `profit`, `loss`, `support`, `splash`, `chart_backdrop`, `avatars`
(all 24), `onb01..onb11`, `mascot_wave|point|cheer`.

| File | Scene | Size |
|---|---|---|
| assets/cards/level-N.jpg | `assets/blender/scenes/level1..5.py` | 2560×1280 |
| assets/cards/in-market.jpg | `assets/blender/scenes/in_market.py` | 2560×1280 |
| assets/cards/profit-hero.jpg / loss-hero.jpg | `assets/blender/scenes/result.py` | 1408×1040 |
| assets/cards/bot-avatar.png | `assets/blender/scenes/splash.py` | 512×512 |
| webapp/static/img/support-hero.webp | `assets/blender/scenes/support.py` | 1152×708 |
| webapp/static/img/splash.webp | `assets/blender/scenes/splash.py` | 1024×1024 |
| webapp/static/img/avatar-NN.webp | `assets/blender/scenes/avatars.py` (24 abstract forms, no gold) | 132×132 |
| webapp/static/img/onboarding-NN.webp | `assets/blender/scenes/onboarding.py` (`onb01..11`) | 1056×594, WebP q82 |
| webapp/static/img/chart-backdrop.webp | `assets/blender/scenes/chart_backdrop.py` (low-poly bull and bear, monochrome, max #4A5060) | 1152×1230 |
| webapp/static/img/mascot-{wave,point,cheer}.png | `assets/blender/scenes/mascot.py` (`mascot_wave/point/cheer`, transparent, shadow catcher) | 360×360 |

Onboarding topics follow our product (`ONB` in `webapp/static/app.js`), not the reference app: welcome,
demo account, Telegram, 5 levels, risk protection, copytrading, your money stays on Bybit, themes,
indicators, transparency, final.

Every raster listed above now comes from `assets/blender/` (shared rig in `common.py`, props in `props.py`,
finishing in `post.py`; `python assets/blender/render.py <scene> [--preview]`, needs `pip install bpy==5.3.0`).
`assets/src/render3d.py` is the superseded first pipeline, kept for reference.

Fonts in `assets/fonts/`: Onest and JetBrains Mono, SIL Open Font License 1.1. The Mini App serves
Latin+Cyrillic WOFF2 subsets of them from `webapp/static/fonts/` (made with `pyftsubset`), no font CDN.
