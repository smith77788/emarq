"""BLACKBOX 3D art renderer (Blender bpy, Cycles CPU).

usage: python render3d.py <scene> <out.png> <width> <height> [samples]
scenes: level1..level5, in_market, profit, loss, support, splash, avatar01..avatar12

Style (DESIGN-SPEC 12.1): photoreal-ish dark reflective floor, near-black background #0B0E13
with a green undertone, one mint key light #7EF3AF from the side + cool rim, no text in raster.
"""
import math
import sys

import bpy
from mathutils import Vector

scene_name, out, W, H = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
SAMPLES = int(sys.argv[5]) if len(sys.argv) > 5 else 96

MINT = (0.494, 0.953, 0.686)  # #7EF3AF
BG = (0.0035, 0.0045, 0.0065)  # ~#0B0E13 in linear


def srgb(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple((x / 12.92) if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


# ------------------------------------------------------------------ reset
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = SAMPLES
sc.cycles.use_denoising = True
sc.cycles.max_bounces = 8
sc.cycles.transmission_bounces = 8
sc.render.resolution_x, sc.render.resolution_y = W, H
sc.render.resolution_percentage = 100
sc.render.film_transparent = False
sc.view_settings.view_transform = "AgX"
sc.view_settings.look = "AgX - Medium High Contrast"
sc.render.image_settings.file_format = "PNG"
sc.render.filepath = out

world = bpy.data.worlds.new("w")
sc.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (*srgb("#0b0e13"), 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 1.0


# ------------------------------------------------------------------ helpers
def mat_principled(name, color, rough=0.3, metal=0.0, transmission=0.0, emission=None, estr=0.0, ior=1.45, coat=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Transmission Weight"].default_value = transmission
    b.inputs["IOR"].default_value = ior
    b.inputs["Coat Weight"].default_value = coat
    if emission:
        b.inputs["Emission Color"].default_value = (*emission, 1)
        b.inputs["Emission Strength"].default_value = estr
    return m


def emit_mat(name, color, strength):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs[0].default_value = (*color, 1)
    e.inputs[1].default_value = strength
    nt.links.new(e.outputs[0], o.inputs[0])
    return m


def rounded_box(name, size, loc, bevel=0.08, segs=6, mat=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(scale=True)
    mod = o.modifiers.new("bv", "BEVEL")
    mod.width = bevel
    mod.segments = segs
    mod.limit_method = "NONE"
    bpy.ops.object.shade_smooth()
    if mat:
        o.data.materials.append(mat)
    return o


def cylinder(name, r, depth, loc, mat=None, verts=96, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=depth, location=loc, vertices=verts, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    bpy.ops.object.shade_smooth()
    if mat:
        o.data.materials.append(mat)
    return o


def torus(name, R, r, loc, mat=None, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=r, location=loc, rotation=rot,
                                     major_segments=160, minor_segments=24)
    o = bpy.context.active_object
    o.name = name
    bpy.ops.object.shade_smooth()
    if mat:
        o.data.materials.append(mat)
    return o


def area_light(name, loc, target, color, power, size=2.0):
    bpy.ops.object.light_add(type="AREA", location=loc)
    lt = bpy.context.active_object
    lt.name = name
    lt.data.color = color
    lt.data.energy = power
    lt.data.size = size
    d = Vector(target) - Vector(loc)
    lt.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return lt


def camera(loc, target, lens=40, shift_x=0.0, shift_y=0.0):
    bpy.ops.object.camera_add(location=loc)
    c = bpy.context.active_object
    d = Vector(target) - Vector(loc)
    c.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    c.data.lens = lens
    c.data.shift_x = shift_x
    c.data.shift_y = shift_y
    sc.camera = c
    return c


def floor(color="#050608", rough=0.18):
    bpy.ops.mesh.primitive_plane_add(size=80, location=(0, 0, 0))
    f = bpy.context.active_object
    f.data.materials.append(mat_principled("floor", srgb(color), rough=rough, coat=0.6))
    return f


def haze(density=0.012, color=(0.7, 0.9, 0.8)):
    density *= 0.25
    """Light volumetric haze inside a big cube (cheap at low density)."""
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 3))
    v = bpy.context.active_object
    v.scale = (40, 40, 6)
    m = bpy.data.materials.new("haze")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    pv = nt.nodes.new("ShaderNodeVolumePrincipled")
    pv.inputs["Density"].default_value = density
    pv.inputs["Color"].default_value = (*color, 1)
    nt.links.new(pv.outputs[0], o.inputs["Volume"])
    v.data.materials.append(m)
    v.visible_shadow = False


def logo_mark(loc, size=1.0, rot_z=0.0, glow=4.0):
    """The BLACKBOX recorder box: mint glass rounded cube, inner glow core, two dark tape bands."""
    s = size
    x, y, z = loc
    parts = []
    glass = mat_principled("logo_glass", srgb("#bff7d9"), rough=0.04, transmission=1.0, ior=1.5, coat=1.0)
    parts.append(rounded_box("logo", (s, s * 0.7, s), loc, bevel=0.2 * s, segs=12, mat=glass))
    core = emit_mat("logo_core", MINT, glow)
    slab = s * 0.72 / 3 - s * 0.03
    for k in (-1, 0, 1):
        parts.append(rounded_box("logo_core", (s * 0.72, s * 0.42, slab), (x, y, z + k * (slab + s * 0.045)),
                                 bevel=0.05 * s, segs=6, mat=core))
    for o in parts:
        o.rotation_euler[2] = rot_z
    return parts[0]


# ------------------------------------------------------------------ scenes
LEVEL_COLORS = ["#3ff29a", "#4f8dff", "#a46bff", "#f1c94b", "#ff5a6a"]


def scene_level(n):
    floor()
    haze(0.01)
    heights = [2.0, 2.7, 3.4, 4.1, 4.8]
    xs = [0.0, 1.05, 2.1, 3.15, 4.2]
    ys = [0.0, 0.5, 1.0, 1.5, 2.0]
    for i in range(5):
        col = srgb(LEVEL_COLORS[i])
        active = (i + 1) == n
        h = heights[i]
        glass = mat_principled(f"g{i}", (0.78, 0.86, 0.84), rough=0.03, transmission=1.0, ior=1.5, coat=1.0)
        rounded_box(f"col{i}", (0.78, 0.78, h), (xs[i], ys[i], h / 2), bevel=0.07, segs=8, mat=glass)
        fill = h * (0.92 if active else 0.55)
        core = emit_mat(f"c{i}", col, 2.0) if active else mat_principled(f"c{i}", tuple(c * 0.18 for c in col), rough=0.3, emission=col, estr=0.06)
        rounded_box(f"core{i}", (0.5, 0.5, fill), (xs[i], ys[i], fill / 2 + 0.05), bevel=0.05, segs=4, mat=core)
        base = mat_principled(f"b{i}", srgb("#0d1014"), rough=0.2, metal=0.8, coat=1.0)
        rounded_box(f"base{i}", (0.9, 0.9, 0.12), (xs[i], ys[i], 0.06), bevel=0.03, segs=3, mat=base)
        if active:
            bpy.ops.object.light_add(type="POINT", location=(xs[i] - 0.2, ys[i] - 1.0, h * 0.5))
            pl = bpy.context.active_object
            pl.data.color = col
            pl.data.energy = 120
            pl.data.shadow_soft_size = 0.8
    area_light("key", (8, -4, 5), (2.1, 1, 2), MINT, 380, 4)
    area_light("rim", (-1, 7, 7), (2.1, 1, 2), (0.55, 0.7, 1.0), 420, 5)
    camera((-4.2, -8.6, 2.1), (2.0, 1.0, 2.1), lens=38, shift_x=-0.24)


def trophy(loc, scale=1.0, lit=True):
    gold = mat_principled("gold", srgb("#d9a93a") if lit else srgb("#5a5446"), rough=0.18 if lit else 0.5, metal=1.0)
    x, y, z = loc
    s = scale
    # base
    rounded_box("tb1", (1.6 * s, 1.6 * s, 0.35 * s), (x, y, z + 0.175 * s), bevel=0.06 * s, mat=mat_principled(
        "dark", srgb("#111417"), rough=0.25, coat=1.0))
    rounded_box("tb2", (1.2 * s, 1.2 * s, 0.3 * s), (x, y, z + 0.5 * s), bevel=0.05 * s, mat=gold)
    cylinder("stem", 0.16 * s, 0.9 * s, (x, y, z + 1.1 * s), gold)
    cylinder("knot", 0.32 * s, 0.18 * s, (x, y, z + 0.75 * s), gold)
    # cup: a lathe-like shape from a UV sphere scaled
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0 * s, location=(x, y, z + 2.25 * s), segments=96, ring_count=48)
    cup = bpy.context.active_object
    cup.scale = (1.0, 1.0, 0.95)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    for v in cup.data.vertices:
        if v.co.z > 0.25:
            v.select = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.delete(type="VERT")
    bpy.ops.object.mode_set(mode="OBJECT")
    sol = cup.modifiers.new("s", "SOLIDIFY")
    sol.thickness = 0.06 * s
    bpy.ops.object.shade_smooth()
    cup.data.materials.append(gold)
    torus("rim", 0.97 * s, 0.05 * s, (x, y, z + 2.25 * s + 0.24 * s), gold)
    for side in (-1, 1):
        torus("handle", 0.42 * s, 0.07 * s, (x + side * 1.05 * s, y, z + 2.1 * s), gold, rot=(math.pi / 2, 0, 0))
    return cup


def coins(center, n, spread, lit=True, seed=1):
    import random
    rnd = random.Random(seed)
    m = mat_principled("coin", srgb("#e2b64a") if lit else srgb("#4a463c"), rough=0.22, metal=1.0)
    for i in range(n):
        a = rnd.random() * math.tau
        r = spread * math.sqrt(rnd.random())
        x, y = center[0] + r * math.cos(a), center[1] + r * math.sin(a)
        cylinder("coin", 0.22, 0.05, (x, y, 0.03 + rnd.random() * 0.06), m, verts=48,
                 rot=(rnd.uniform(-0.25, 0.25), rnd.uniform(-0.25, 0.25), 0))


def scene_profit(lit=True):
    floor()
    haze(0.01)
    trophy((2.6, 0, 0), 1.0, lit)
    coins((2.6, 0), 40, 2.6, lit)
    if lit:
        area_light("key", (7, -4, 5), (2.6, 0, 2), MINT, 500, 3)
        area_light("warm", (0, -5, 7), (2.6, 0, 2), (1.0, 0.85, 0.6), 260, 3)
    else:
        area_light("key", (7, -4, 5), (2.6, 0, 2), (0.6, 0.7, 1.0), 500, 3)
    area_light("rim", (1, 6, 6), (2.6, 0, 2), (0.55, 0.7, 1.0), 500, 4)
    camera((-2.2, -8.4, 2.6), (2.4, 0, 1.6), lens=40, shift_x=-0.22)


def scene_in_market():
    floor()
    haze(0.01)
    # stopwatch: chrome ring + dark face + mint progress arc
    chrome = mat_principled("chrome", (0.9, 0.92, 0.95), rough=0.08, metal=1.0)
    face = mat_principled("face", srgb("#0b0f12"), rough=0.2, coat=1.0)
    cx, cz = 2.8, 2.0
    torus("bezel", 1.55, 0.16, (cx, 0, cz), chrome, rot=(math.pi / 2, 0, 0))
    cylinder("face", 1.5, 0.15, (cx, 0.02, cz), face, rot=(math.pi / 2, 0, 0))
    cylinder("crown", 0.18, 0.4, (cx, 0, cz + 1.95), chrome)
    cylinder("crownstem", 0.08, 0.3, (cx, 0, cz + 1.7), chrome)
    bpy.ops.curve.primitive_bezier_circle_add(radius=1.22, location=(cx, -0.09, cz), rotation=(math.pi / 2, 0, 0))
    arc = bpy.context.active_object
    arc.data.bevel_depth = 0.07
    arc.data.bevel_resolution = 6
    arc.data.bevel_factor_start = 0.0
    arc.data.bevel_factor_end = 0.72
    arc.data.materials.append(emit_mat("arc", MINT, 5))
    hand = mat_principled("handm", (0.95, 0.96, 1.0), rough=0.1, metal=1.0)
    rounded_box("hand", (0.06, 0.06, 1.05), (cx, -0.14, cz + 0.42), bevel=0.02, segs=2, mat=hand)
    cylinder("hub", 0.1, 0.12, (cx, -0.14, cz), hand, rot=(math.pi / 2, 0, 0))
    import random
    rnd = random.Random(5)
    up = mat_principled("up", MINT, rough=0.15, emission=MINT, estr=1.6, coat=1.0)
    dn = mat_principled("dn", srgb("#e57976"), rough=0.15, emission=srgb("#e57976"), estr=0.8, coat=1.0)
    price = 1.0
    for i in range(22):
        x = 4.4 + i * 0.32
        y = 0.8 + i * 0.9
        o = rnd.gauss(0.12, 0.35)
        h = abs(o) + 0.12
        lo = max(0.15, price)
        m = up if o > 0 else dn
        rounded_box("cnd", (0.24, 0.24, h), (x, y, lo + h / 2), bevel=0.03, segs=2, mat=m)
        rounded_box("wick", (0.035, 0.035, h + rnd.uniform(0.2, 0.6)), (x, y, lo + h / 2), bevel=0.01, segs=1, mat=m)
        price += o * 0.6
    area_light("key", (8, -5, 5), (cx, 0, cz), MINT, 400, 3)
    area_light("rim", (0, 6, 7), (cx, 0, cz), (0.55, 0.7, 1.0), 900, 5)
    area_light("fill", (cx - 2, -7, cz + 2), (cx, 0, cz), (0.9, 0.95, 1.0), 160, 4)
    camera((-2.4, -9.4, 2.4), (2.6, 0, 1.9), lens=40, shift_x=-0.22)


def scene_support():
    floor("#0a0d14", 0.1)
    haze(0.02, (0.75, 0.95, 0.85))
    ring = emit_mat("ring", MINT, 2.5)
    ring_dim = emit_mat("ring2", MINT, 0.6)
    plat = mat_principled("plat", srgb("#141a26"), rough=0.2, metal=0.6, coat=1.0)
    cylinder("plat", 2.2, 0.18, (0, 0, 0.09), plat)
    for i, R in enumerate((1.0, 1.5, 2.0, 2.6, 3.3)):
        torus(f"r{i}", R, 0.018 if i else 0.03, (0, 0, 0.2 if R < 2.2 else 0.02), ring if i < 2 else ring_dim)
    logo_mark((0, 0, 2.7), 1.25, rot_z=math.radians(-28), glow=2.2)
    area_light("key", (5, -4, 5), (0, 0, 2.6), MINT, 600, 3)
    area_light("rim", (-4, 5, 6), (0, 0, 2.6), (0.55, 0.7, 1.0), 700, 4)
    area_light("top", (0, 0, 8), (0, 0, 0), (0.8, 1.0, 0.9), 300, 3)
    camera((0, -11.5, 3.2), (0, 0, 1.9), lens=40)
    world.node_tree.nodes["Background"].inputs[0].default_value = (*srgb("#161b29"), 1)


def scene_splash():
    floor("#07090c", 0.08)
    haze(0.012)
    logo_mark((0, 0, 1.25), 1.8, rot_z=math.radians(-28), glow=1.8)
    area_light("key", (5, -4, 5), (0, 0, 1.2), MINT, 600, 3)
    area_light("rim", (-4, 5, 6), (0, 0, 1.2), (0.55, 0.7, 1.0), 800, 4)
    camera((0, -7.5, 2.6), (0, 0, 1.15), lens=50)


def scene_avatar(k):
    import random
    rnd = random.Random(k * 7)
    world.node_tree.nodes["Background"].inputs[0].default_value = (*srgb("#1f2535"), 1)
    palette = ["#a3f0c4", "#7c8cf0", "#e1cc71", "#9ea5b7", "#e57976", "#99a9ca"]
    col = srgb(palette[k % len(palette)])
    kind = k % 4
    m = mat_principled("av", col, rough=rnd.uniform(0.12, 0.35), metal=rnd.choice([0.3, 0.9]), coat=1.0)
    if kind == 0:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=1.0, location=(0, 0, 0), segments=64, ring_count=32)
        o = bpy.context.active_object
        bpy.ops.object.shade_smooth()
        o.data.materials.append(m)
    elif kind == 1:
        torus("t", 0.9, 0.36, (0, 0, 0), m, rot=(rnd.uniform(0.6, 1.2), rnd.uniform(-0.5, 0.5), 0))
    elif kind == 2:
        o = rounded_box("b", (1.3, 1.3, 1.3), (0, 0, 0), bevel=0.3, segs=8, mat=m)
        o.rotation_euler = (rnd.uniform(0.3, 0.8), rnd.uniform(0.2, 0.7), rnd.uniform(0, 1))
    else:
        bpy.ops.mesh.primitive_cone_add(radius1=1.0, depth=1.7, location=(0, 0, -0.1), vertices=96)
        o = bpy.context.active_object
        o.rotation_euler = (rnd.uniform(-0.4, 0.4), rnd.uniform(-0.4, 0.4), 0)
        bpy.ops.object.shade_smooth()
        o.data.materials.append(m)
    area_light("key", (3, -3, 3), (0, 0, 0), (1, 1, 1), 180, 2)
    area_light("rim", (-3, 3, 2), (0, 0, 0), MINT, 260, 2)
    area_light("rim2", (3, 3, -1), (0, 0, 0), (0.5, 0.6, 1.0), 120, 2)
    camera((0, -8.0, 0.8), (0, 0, 0), lens=50)


if scene_name.startswith("level"):
    scene_level(int(scene_name[5:]))
elif scene_name == "profit":
    scene_profit(True)
elif scene_name == "loss":
    scene_profit(False)
elif scene_name == "in_market":
    scene_in_market()
elif scene_name == "support":
    scene_support()
elif scene_name == "splash":
    scene_splash()
elif scene_name.startswith("avatar"):
    scene_avatar(int(scene_name[6:]))
else:
    raise SystemExit(f"unknown scene {scene_name}")

bpy.ops.render.render(write_still=True)
print("rendered", out)
