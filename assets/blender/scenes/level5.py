"""LEVEL 5 banner (DESIGN-SPEC 12.2 №19): golden trophy in a burst of coins and mint gems.

Hero: trophy 0.62 of frame height, axis at x 0.72, base at y 0.80. Coins fly in an
arc right→left over the cup, large defocused coins in the right foreground, a pile
around the plinth. Text zone x 0…0.45 stays empty.
"""
import math

import common as C
import post
import props as P

W, H = 2560, 1280
SEED = 5

OUTPUTS = {
    "assets/cards/level-5.jpg": lambda im: post.card(im),
}


def build(preview: bool) -> None:
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
    rng = C.scatter_rng(SEED)

    fl = C.soft_floor(12.0, "#07090C", 0.18)
    trophy = P.trophy()
    hero_h = 1.585
    C.frame_camera(hero_h, 0.62, 0.80, 0.72, focus=(0, -0.3, 0.8), fstop=2.0)
    C.light_rig(center=(0, 0, 0.8), key=260, rim=300)
    C.unlink_light(["Rim"], [fl])
    C.area_light("Warm", (0, -0.3, 3.2), (0, 0, 1.0), "#FFD27A", 520, 1.8)
    P.glow_backdrop((0.3, 10.0, 1.4), 15.0, "#17604A", strength=0.32, falloff=1.4)
    C.mint_particles(rng, 45, (-2.0, 3.0, 0.3), (3.5, 12.0, 3.4), 6.0)
    # a few soft bokeh discs between camera and hero
    C.mint_particles(rng, 14, (-0.2, -8.0, 0.2), (1.6, -5.0, 1.9), 3.0, size=(0.012, 0.022))

    gold = P.coin_material()
    P.coin_pile((0.05, 0.05), 1.15, 48, gold, rng)
    P.coin_stack((0.78, -0.35), 9, gold, rng, name="StackA")
    P.coin_stack((0.98, -0.05), 5, gold, rng, name="StackB")
    P.coin_stack((-0.75, -0.25), 6, gold, rng, name="StackC")

    gem_m = C.mint_glass("GemMint", 0.25, "#3FE39A")
    # gems on the floor
    for i in range(7):
        a = rng.uniform(0, math.tau)
        d = rng.uniform(0.6, 1.2)
        g = C.gem(f"FloorGem{i}", rng.uniform(0.07, 0.1), gem_m)
        g.location = (d * math.cos(a), d * math.sin(a) - 0.2, 0.05)
        g.rotation_euler = (rng.uniform(0, 3), rng.uniform(0, 3), rng.uniform(0, 3))

    # flying arc of coins right→left, behind and around the cup, never over the bowl
    placed = 0
    while placed < 22:
        t = rng.random()
        x = 1.35 - 2.6 * t + rng.uniform(-0.15, 0.15)
        z = 0.55 + 1.05 * math.sin(math.pi * (0.2 + 0.7 * t)) + rng.uniform(-0.18, 0.18)
        y = rng.uniform(-0.6, 1.6)
        over_bowl = abs(x) < 0.62 and 0.75 < z < 1.55 and y < 0.5
        if over_bowl:
            continue
        c = C.coin(f"FlyCoin{placed}", rng.uniform(0.12, 0.16), 0.024, gold)
        c.location = (x, y, z)
        c.rotation_euler = (rng.uniform(0, math.tau), rng.uniform(0, math.tau), rng.uniform(0, math.tau))
        placed += 1
    for i in range(6):
        g = C.gem(f"FlyGem{i}", rng.uniform(0.05, 0.08), gem_m)
        g.location = (rng.choice([-1, 1]) * rng.uniform(0.65, 1.15), rng.uniform(-0.5, 1.0), rng.uniform(0.6, 1.7))
        g.rotation_euler = (rng.uniform(0, 3), rng.uniform(0, 3), rng.uniform(0, 3))
