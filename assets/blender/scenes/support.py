"""Support screen header (DESIGN-SPEC 12.2 №2): the recorder-box mark as a hologram.

Mint glass mark floating over a dark pedestal with glowing concentric rings and a soft
beam. Mark centre at x 0.5 / y 0.34, rings at ~0.88. Background is the Mini App --bg
#242A3A; the bottom 30 % dissolves into it (the CSS mask adds the same fade).
"""
import math

import common as C
import post
import props as P

W, H = 1152, 708
BG = "#242A3A"

OUTPUTS = {
    "webapp/static/img/support-hero.webp": lambda im: post.card(im, BG, left=None, top=(0.0, 0.06),
                                                              bottom=(0.0, 0.30), right=None,
                                                              bloom_amount=0.55),
}


def build(preview: bool) -> None:
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
    C.studio_world("#3A4A66", 0.5)
    rng = C.scatter_rng(2)
    fl = C.soft_floor(4.5, "#2A3142", 0.25)
    P.holo_platform(1.15)
    mark = P.brand_mark(0.62, glow=0.8)
    mark.location = (0, 0, 1.25)
    mark.rotation_euler = (math.radians(4), 0, math.radians(-24))
    C.camera((0, -9.5, 2.9), (0, 0, 0.82), 85.0, dof_target=(0, 0, 1.0), fstop=4.0)
    C.light_rig(center=(0, 0, 1.1), key=380, rim=420)
    C.unlink_light(["Rim"], [fl])
    C.area_light("FrontCard", (0.8, -6.0, 3.0), (0, 0, 1.2), "#E8F4FF", 500, 3.0, 1.2)
    C.unlink_light(["FrontCard"], [fl])
    P.glow_backdrop((0, 6.0, 1.6), 12.0, "#1E5A48", strength=0.25, falloff=1.4)
    C.mint_particles(rng, 40, (-2.2, 1.0, 0.4), (2.2, 6.0, 3.2), 4.0)
