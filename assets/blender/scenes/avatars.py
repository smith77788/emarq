"""Copytrading avatars (DESIGN-SPEC 12.2 №25): 24 abstract 3D forms, no faces, WebP 132×132.

Each avatar is one sculptural object from the series vocabulary (glass, chrome, graphite,
a little gold) on the raised surface colour, so a list of traders reads as one family but
every row is distinguishable. ``python render.py avatars`` renders all 24.
"""
import math
import os

import bpy
from PIL import Image

import common as C
import post

S = 396
BG = "#2E344A"
N = 24

SHAPES = ["torus", "gem", "capsule", "rings", "cube", "sphere", "cone", "knot"]
MATS = ["mint_glass", "chrome", "graphite", "smoke", "mint_emit", "white"]


def _mat(kind, i):
    if kind == "mint_glass":
        return C.mint_glass(f"MG{i}", 0.4)
    if kind == "chrome":
        return C.chrome(f"CH{i}", 0.08)
    if kind == "graphite":
        return C.principled(f"GR{i}", "#3A4357", roughness=0.3, coat=0.8)
    if kind == "smoke":  # no gold here: gold is reserved for money
        return C.principled(f"SM{i}", "#7C8AA6", transmission=1.0, roughness=0.08, ior=1.5)
    if kind == "mint_emit":
        return C.principled(f"ME{i}", "#2FE08A", roughness=0.3, emission_hex=C.MINT_HEX, emission=0.6)
    return C.principled(f"WH{i}", "#E9EEF3", roughness=0.35, coat=0.5)


def _shape(kind, mat, rng):
    if kind == "torus":
        bpy.ops.mesh.primitive_torus_add(major_radius=0.55, minor_radius=0.2, major_segments=96, minor_segments=32)
    elif kind == "gem":
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.7)
    elif kind == "capsule":
        bpy.ops.mesh.primitive_cylinder_add(radius=0.42, depth=1.15, vertices=48)
        o = bpy.context.active_object
        C.bevel(o, 0.3, 10)
    elif kind == "rings":
        for k in range(3):
            bpy.ops.mesh.primitive_torus_add(major_radius=0.68 - 0.14 * k, minor_radius=0.06, major_segments=96,
                                             minor_segments=16, rotation=(k * 0.7, k * 0.5, 0))
            o = bpy.context.active_object
            C.smooth(o)
            o.data.materials.append(mat)
            o.rotation_euler = (0.9 + k * 0.5, k * 0.6, k * 0.4)
        return
    elif kind == "cube":
        bpy.ops.mesh.primitive_cube_add(size=1.0)
        o = bpy.context.active_object
        C.bevel(o, 0.18, 8)
    elif kind == "sphere":
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.62, segments=64, ring_count=32)
    elif kind == "cone":
        bpy.ops.mesh.primitive_cone_add(radius1=0.6, radius2=0.0, depth=1.1, vertices=64)
        o = bpy.context.active_object
        C.bevel(o, 0.06, 4)
    else:  # knot-like twisted torus
        bpy.ops.mesh.primitive_torus_add(major_radius=0.5, minor_radius=0.16, major_segments=128, minor_segments=24)
        o = bpy.context.active_object
        tw = o.modifiers.new("Twist", "SIMPLE_DEFORM")
        tw.deform_method = "TWIST"
        tw.angle = math.radians(rng.uniform(120, 240))
    o = bpy.context.active_object
    if kind != "gem":
        C.smooth(o)
    o.data.materials.append(mat)
    o.rotation_euler = (rng.uniform(-0.8, 0.8), rng.uniform(-0.8, 0.8), rng.uniform(0, math.tau))


def _scene(i, preview):
    s = 2 if preview else 1
    C.reset(S // s, S // s, samples=24 if preview else 96, transparent=True)
    C.studio_world("#4A5A78", 0.8)
    rng = C.scatter_rng(1000 + i)
    kind = SHAPES[i % len(SHAPES)]
    mk = MATS[(i * 5 + i // len(SHAPES)) % len(MATS)]
    _shape(kind, _mat(mk, i), rng)
    C.camera((0, -4.3, 0.45), (0, 0, 0), 85.0)
    C.light_rig(center=(0, 0, 0), key=300, rim=380)
    C.area_light("FrontCard", (0.6, -5.0, 2.4), (0, 0, 0), "#EAF2FF", 500, 3.0, 1.2)


def _finish(im):
    out = post.over(im, BG)
    out = post.bloom(out, amount=0.35)
    return out.resize((132, 132), Image.LANCZOS)


# render.py contract: one render per call. This module renders all 24 itself.
OUTPUTS = {}


def build(preview: bool) -> None:
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    raw_dir = os.path.join(here, "..", ".raw")
    os.makedirs(raw_dir, exist_ok=True)
    for i in range(N):
        _scene(i, preview)
        raw = os.path.join(raw_dir, f"avatar{i + 1:02d}.png")
        C.render(raw)
        out = _finish(Image.open(raw))
        name = f"avatar-{i + 1:02d}{'.preview' if preview else ''}.webp"
        out.save(os.path.join(root, "webapp", "static", "img", name), "WEBP", quality=82, method=6)
        print("[write]", name)
    # leave an empty scene so render.py's own final render is cheap
    C.reset(8, 8, samples=1, transparent=True)
    C.camera((0, -1, 0), (0, 0, 0))
