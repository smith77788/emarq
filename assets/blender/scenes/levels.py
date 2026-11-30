"""LEVEL 1–4 banners (DESIGN-SPEC 12.2 №15–18): five glass columns with coloured cores.

Columns up to the active level glow mint, the active one brightest, and wears a small gold crown; the others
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
        fl = C.soft_floor(12.0, "#07090C", 0.18)
        root, xs, top = P.level_columns(level)
        span = xs[-1]
        root.location = (-span / 2, 0, 0)
        root.rotation_euler = (0, 0, math.radians(-24))
        C.camera((-3.1, -15.2, 1.6), (0.35, 0, 1.15), 85.0, dof_target=(0, 0, 1.0), fstop=4.0,
                 shift_x=-0.2, shift_y=0.0)
        C.light_rig(center=(0, 0, 1.0), key=420, rim=420)
        C.unlink_light(["Rim"], [fl])
        P.glow_backdrop((0.6, 14.0, 1.4), 30.0, "#17604A", strength=0.2, falloff=1.2)
        C.mint_particles(rng, 30, (-1.5, 3.0, 0.3), (4.0, 13.0, 3.6), 5.0)

    return outputs, build
