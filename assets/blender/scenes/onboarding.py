"""Onboarding cards 1–11 (DESIGN-SPEC 12.2 №4–14), WebP 1056×594.

Topics follow ``ONB`` in webapp/static/app.js. The subject stands in the right 60 %, the
left 40 % stays dark for the overlaid text; no text in the raster. Every card reuses the
series props, so the tour looks like the rest of the product.
``python render.py onb01`` … ``onb11``.
"""
import math

import common as C
import post
import props as P

W, H = 1056, 594
BG = "#0B0E13"


def _finish(im):
    return post.card(im, BG, left=(0.0, 0.45), top=(0.0, 0.05), bottom=(0.0, 0.10), bloom_amount=0.45)


def _stage(preview, hero_h, frac=0.66, base_y=0.86, center_x=0.69, seed=0, glow="#17604A", particles=True):
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 192, transparent=True)
    C.studio_world("#3A4A66", 0.5)
    rng = C.scatter_rng(seed)
    fl = C.floor()
    C.frame_camera(hero_h, frac, base_y, center_x, focus=(0, 0, hero_h / 2), fstop=2.8)
    C.light_rig(center=(0, 0, hero_h / 2), key=420, rim=420)
    C.unlink_light(["Rim"], [fl])
    C.area_light("FrontCard", (0.6, -6.5, hero_h + 1.4), (0, 0, hero_h / 2), "#EAF2FF", 700, 3.5, 1.4)
    C.unlink_light(["FrontCard"], [fl])
    P.glow_backdrop((0.3, 9.0, hero_h * 0.7), 14.0, glow, strength=0.22, falloff=1.4)
    if particles:
        C.mint_particles(rng, 30, (-2.0, 3.0, 0.2), (3.0, 11.0, hero_h + 1.2), 4.0)
    return rng


def _welcome(rng):
    P.holo_platform(0.9)
    m = P.brand_mark(0.55, glow=0.8)
    m.location = (0, 0, 1.05)
    m.rotation_euler = (math.radians(4), 0, math.radians(-24))


def _demo(rng):
    gold = P.coin_material()
    for i, (x, y, n) in enumerate([(-0.55, 0.2, 6), (-0.2, -0.1, 10), (0.18, 0.15, 15), (0.55, -0.05, 21)]):
        P.coin_stack((x, y), n, gold, rng, name=f"S{i}")
    P.coin_pile((0.0, 0.0), 1.0, 10, gold, rng)


def _telegram(rng):
    ph = P.phone()
    ph.rotation_euler = (math.radians(-6), 0, math.radians(-30))


def _levels(rng):
    root, xs, _ = P.level_columns(5, heights=(0.45, 0.62, 0.8, 1.0, 1.22), width=0.24, gap=0.1)
    root.location = (-xs[-1] / 2, 0, 0)
    root.rotation_euler = (0, 0, math.radians(-20))


def _protect(rng):
    gold = P.coin_material()
    P.coin_stack((0.25, 0.45), 12, gold, rng, name="Behind")
    P.coin_stack((-0.2, 0.55), 8, gold, rng, name="Behind2")
    sh = P.shield()
    sh.location = (0, -0.2, 0.62)
    sh.scale = (0.75, 0.75, 0.75)
    sh.rotation_euler = (0, 0, math.radians(-14))


def _copy(rng):
    core = C.emission("AICore", C.MINT_HEX, 3.0)
    import bpy
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.32, location=(0, 0, 0.8))
    c = bpy.context.active_object
    c.data.materials.append(C.mint_glass("AIShell", 0.25))
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.16, location=(0, 0, 0.8))
    bpy.context.active_object.data.materials.append(core)
    chrome = C.principled("NodeSatin", "#E9EEF3", roughness=0.35, coat=0.4)
    link = C.principled("Link", "#2FE08A", emission_hex=C.MINT_HEX, emission=1.2)
    for i in range(7):
        a = math.tau * i / 7 + 0.3
        r = 0.95
        p = (r * math.cos(a), r * math.sin(a) * 0.6, 0.8 + 0.45 * math.sin(a * 2))
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.12, location=p)
        n = bpy.context.active_object
        C.smooth(n)
        n.data.materials.append(chrome)
        C.tube_curve(f"L{i}", [(0, 0, 0.8), p], 0.012, link)


def _custody(rng):
    lk = P.padlock()
    lk.rotation_euler = (0, 0, math.radians(-18))
    gold = P.coin_material()
    P.coin_stack((-0.75, 0.2), 7, gold, rng, name="A")
    P.coin_stack((0.78, 0.25), 10, gold, rng, name="B")


def _themes(rng):
    import bpy
    shades = [("#1E2433", "#2FE08A"), ("#000000", "#2FE08A"), ("#E9EDF2", "#1F9E63")]
    for i, (bg, acc) in enumerate(shades):
        ph = P.phone(C.principled(f"Th{i}", "#1A2030", metallic=0.7, roughness=0.22, coat=0.6), name=f"T{i}")
        scr = [o for o in bpy.data.objects if o.parent == ph and "Screen" in o.data.materials[0].name][0]
        scr.data.materials[0] = C.principled(f"ThS{i}", bg, roughness=0.1, coat=1.0,
                                             emission_hex=bg, emission=0.25 if i == 2 else 0.0)
        ph.location = ((i - 1) * 0.62, i * 0.35, 0)
        ph.rotation_euler = (0, 0, math.radians(-22))
        ph.scale = (0.8, 0.8, 0.8)


def _indicators(rng):
    P.glass_candles(rng, n=12, start=(-1.0, 0.4), end=(1.0, 1.4), base=0.0, height0=0.05, trend=0.03, width=0.12, body=(0.08, 0.22))
    line = C.principled("MA", "#2FE08A", emission_hex=C.MINT_HEX, emission=3.0)
    pts = [(-1.1 + 0.22 * i, 0.35 + 0.1 * i, 0.35 + 0.075 * i + 0.08 * math.sin(i)) for i in range(11)]
    C.tube_curve("MA50", pts, 0.012, line)


def _transparency(rng):
    P.glass_candles(rng, n=7, start=(-0.6, 0.6), end=(0.7, 1.4), base=0.0, height0=0.1, trend=0.03, width=0.14, body=(0.1, 0.26))
    lp = P.magnifier()
    lp.location = (0.05, -0.45, 0.75)
    lp.rotation_euler = (0, 0, math.radians(-10))
    lp.scale = (0.85, 0.85, 0.85)


def _final(rng):
    m = P.mascot("cheer")
    m.rotation_euler = (0, 0, math.radians(-20))


CARDS = {
    1: (_welcome, 2.0), 2: (_demo, 0.95), 3: (_telegram, 1.7), 4: (_levels, 1.3), 5: (_protect, 1.4),
    6: (_copy, 1.6), 7: (_custody, 1.2), 8: (_themes, 1.4), 9: (_indicators, 1.8), 10: (_transparency, 1.75),
    11: (_final, 2.1),
}


def make(n: int):
    fn, hero_h = CARDS[n]
    outputs = {f"webapp/static/img/onboarding-{n:02d}.webp": _finish}

    def build(preview: bool) -> None:
        rng = _stage(preview, hero_h, seed=n)
        fn(rng)

    return outputs, build
