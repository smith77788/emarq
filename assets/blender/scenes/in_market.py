"""IN THE MARKET banner (DESIGN-SPEC 12.2 №20): chrome stopwatch with a mint progress arc,
glass candlesticks climbing away behind it.

Hero: case diameter 0.29 of frame width, centre x 0.73 / y 0.45, turned 12° to camera.
Progress arc from 12 to 5 o'clock. 16 mint glass candles on a diagonal from x 0.45 to the
right edge, rising with depth. Text zone x 0…0.45 stays empty.
"""
import math

import common as C
import post
import props as P

W, H = 2560, 1280
SEED = 20
R = 0.62  # props.stopwatch case radius

OUTPUTS = {
    "assets/cards/in-market.jpg": lambda im: post.card(im),
}


def build(preview: bool) -> None:
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
    rng = C.scatter_rng(SEED)

    fl = C.soft_floor(12.0, "#07090C", 0.18)
    diameter = 2 * R * 1.02
    frame_w = diameter / 0.25
    frame_h = frame_w / 2
    cz = R * 1.04
    # base_y: where the watch bottom (z=0) lands; centre must land on y 0.45
    base_y = 0.53 + cz / frame_h
    C.frame_camera(cz * 2, cz * 2 / frame_h, base_y, 0.73, fstop=2.2, focus=(0, -0.1, cz))
    P.stopwatch(loc=(0, 0, cz), rot_z=math.radians(14), tilt=math.radians(6), progress=5 / 12)
    C.light_rig(center=(0, 0, cz), key=420, rim=420)
    # long soft strips so the chrome has something to reflect
    C.area_light("StripTop", (0.4, -2.2, 2.9), (0, 0, cz), "#DCE8F5", 160, 4.0, 0.35)
    C.area_light("StripRight", (2.6, -0.6, 1.2), (0, 0, cz), C.MINT_HEX, 160, 0.3, 3.0)
    P.glow_backdrop((0.6, 11.0, 1.6), 15.0, "#14533F", strength=0.28, falloff=1.4)
    P.glass_candles(rng, n=16, start=(-1.75, 1.6), end=(3.6, 10.5), base=0.0, height0=0.05,
                    trend=0.085, width=0.17)
    C.mint_particles(rng, 40, (-1.5, 3.0, 0.3), (4.0, 13.0, 3.6), 6.0)
    C.unlink_light(["StripTop", "Rim"], [fl])
