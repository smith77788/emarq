# Art sources

All raster art in `assets/cards/` and `webapp/static/img/` is rendered in Blender 5.3 (Cycles, CPU) from
`assets/src/render3d.py` — no stock images, no third-party IP, no text baked into the raster.

Re-render one scene (needs `pip install bpy`, Python 3.13):

    python assets/src/render3d.py level3 out.png 1280 640 64

Scenes: `level1..level5`, `in_market`, `profit`, `loss`, `support`, `splash`, `avatar01..avatar24`.

| File | Scene | Size |
|---|---|---|
| assets/cards/level-N.jpg | levelN | 1280×640 |
| assets/cards/in-market.jpg | in_market | 1280×640 |
| assets/cards/profit-hero.jpg / loss-hero.jpg | profit / loss | 1408×1040 |
| assets/cards/bot-avatar.png | splash | 512×512 |
| webapp/static/img/support-hero.webp | support | 1152×708 |
| webapp/static/img/splash.webp | splash | 1024×1024 |
| webapp/static/img/avatar-NN.webp | avatarNN | 132×132 |

Still missing (need an artist or an image generator): mascot poses, bull-and-bear chart backdrop,
11 onboarding illustrations (`webapp/static/img/onboarding-01…11.webp`, the app shows a dark
placeholder with the caption until they exist).

Fonts in `assets/fonts/`: Onest and JetBrains Mono, SIL Open Font License 1.1.
