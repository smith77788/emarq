"""LEVEL 1–4 banners (DESIGN-SPEC 12.2 №15–18): five glass columns with coloured cores.

The active level's column glows in its colour and wears a small gold crown; the others
are dimmed. The row recedes to the right so the scene has depth; text zone x 0…0.45
stays empty. One module, four outputs: ``python render.py level1`` … ``level4``.
"""
import math

import common as C
import post
import props as P

W, H = 2560, 1280


def make(level: int):
    outputs = {f"assets/cards/level-{level}.jpg": lambda im: post.card(im)}

    def build(preview: bool) -> None:
        s = 2 if preview else 1
        C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
        rng = C.scatter_rng(100 + level)
        fl = C.floor()
        root, xs, top = P.level_columns(level)
        span = xs[-1]
        root.location = (-span / 2, 0, 0)
        root.rotation_euler = (0, 0, math.radians(-24))
        C.camera((-2.8, -13.6, 1.6), (0.35, 0, 1.15), 85.0, dof_target=(0, 0, 1.0), fstop=4.0,
                 shift_x=-0.21, shift_y=0.0)
        C.light_rig(center=(0, 0, 1.0), key=420, rim=420)
        C.unlink_light(["Rim"], [fl])
        col = P.LEVEL_COLORS[level - 1]
        P.glow_backdrop((0.6, 9.0, 1.4), 14.0, P._desat(col, 0.6), strength=0.06, falloff=1.6)
        C.mint_particles(rng, 30, (-1.5, 3.0, 0.3), (4.0, 13.0, 3.6), 5.0)

    return outputs, build
