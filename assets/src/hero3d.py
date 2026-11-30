"""BLACKBOX hero 3D set (Blender bpy 5.x, Cycles CPU) — DESIGN-SPEC §12.3–12.6, §12.9.

usage: python hero3d.py <scene> <out.png> <width> <height> [samples]

scenes: level1..level5, in_market, profit, loss, support, splash, avatar01..avatar24, backdrop

Post-processing (fades into the UI background, WebP/JPEG export) is done by hero_post.py.
Style: dark glossy floor, near-black #0B0E13 frame with a green undertone, mint key light #7EF3AF
from one side, cool rim #9DB7FF, soft mint bokeh behind the hero. No text in the raster.
"""
import math
import random
import sys

import bpy
from mathutils import Euler, Vector

scene_name, OUT, W, H = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
SAMPLES = int(sys.argv[5]) if len(sys.argv) > 5 else 128


def srgb(h):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple((x / 12.92) if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)


MINT = srgb("#7EF3AF")
MINT_SOFT = srgb("#A3F0C4")
RIM = srgb("#9DB7FF")
WARM = srgb("#FFD27A")

# ------------------------------------------------------------------ scene setup
bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = SAMPLES
sc.cycles.use_adaptive_sampling = True
sc.cycles.adaptive_threshold = 0.02
sc.cycles.use_denoising = True
sc.cycles.max_bounces = 10
sc.cycles.glossy_bounces = 6
sc.cycles.transmission_bounces = 12
sc.cycles.transparent_max_bounces = 12
sc.cycles.caustics_reflective = False
sc.cycles.caustics_refractive = False
sc.cycles.blur_glossy = 1.0
sc.render.resolution_x, sc.render.resolution_y = W, H
sc.render.resolution_percentage = 100
sc.view_settings.view_transform = "AgX"
sc.view_settings.look = "AgX - Medium High Contrast"
sc.render.image_settings.file_format = "PNG"
sc.render.image_settings.color_depth = "16"
sc.render.filepath = OUT

world = bpy.data.worlds.new("w")
sc.world = world
world.use_nodes = True
WBG = world.node_tree.nodes["Background"]
WBG.inputs[0].default_value = (*srgb("#0b0e13"), 1)
WBG.inputs[1].default_value = 1.0


def world_color(hexc, strength=1.0):
    WBG.inputs[0].default_value = (*srgb(hexc), 1)
    WBG.inputs[1].default_value = strength


# ------------------------------------------------------------------ materials
def principled(name, color, rough=0.3, metal=0.0, trans=0.0, ior=1.45, coat=0.0, emit=None, estr=0.0,
               aniso=0.0, spec_tint=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metal
    b.inputs["Transmission Weight"].default_value = trans
    b.inputs["IOR"].default_value = ior
    b.inputs["Coat Weight"].default_value = coat
    b.inputs["Coat Roughness"].default_value = 0.03
    b.inputs["Anisotropic"].default_value = aniso
    if spec_tint:
        b.inputs["Specular Tint"].default_value = (*spec_tint, 1)
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = estr
    return m


def emission(name, color, strength):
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


def M_chrome():
    return principled("chrome", srgb("#C8CCD2"), rough=0.1, metal=1.0)


def M_gold(lit=True):
    if lit:
        return principled("gold", srgb("#E1B95A"), rough=0.2, metal=1.0, coat=0.3)
    return principled("obsidian_gold", srgb("#1a2026"), rough=0.22, metal=0.6, coat=0.8)


def M_obsidian():
    return principled("obsidian", srgb("#0E1418"), rough=0.28, metal=0.2, coat=0.8)


def M_glass(tint="#FFFFFF", rough=0.03):
    return principled("glass", srgb(tint), rough=rough, trans=1.0, ior=1.45)


def M_plastic(hexc="#14191F"):
    return principled("plastic", srgb(hexc), rough=0.45, coat=0.2)


# ------------------------------------------------------------------ geometry helpers
def _finish(o, mat=None, smooth=True):
    if smooth:
        for p in o.data.polygons:
            p.use_smooth = True
    if mat:
        o.data.materials.append(mat)
    return o


def rbox(name, size, loc, bevel=0.08, segs=6, mat=None, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(scale=True)
    md = o.modifiers.new("bv", "BEVEL")
    md.width = bevel
    md.segments = segs
    md.limit_method = "NONE"
    md.harden_normals = False
    return _finish(o, mat)


def cyl(name, r, depth, loc, mat=None, verts=128, rot=(0, 0, 0), bevel=0.0):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=depth, location=loc, vertices=verts, rotation=rot)
    o = bpy.context.active_object
    o.name = name
    if bevel:
        md = o.modifiers.new("bv", "BEVEL")
        md.width = bevel
        md.segments = 4
        md.limit_method = "ANGLE"
    return _finish(o, mat)


def sphere(name, r, loc, mat=None, segs=64):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=segs, ring_count=segs // 2)
    o = bpy.context.active_object
    o.name = name
    return _finish(o, mat)


def torus(name, R, r, loc, mat=None, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_torus_add(major_radius=R, minor_radius=r, location=loc, rotation=rot,
                                     major_segments=192, minor_segments=32)
    o = bpy.context.active_object
    o.name = name
    return _finish(o, mat)


def lathe(name, prof, loc=(0, 0, 0), mat=None, steps=160, sub=2, rot=(0, 0, 0)):
    """Revolve a (radius, z) profile around local Z (Screw modifier) + subdivision."""
    me = bpy.data.meshes.new(name)
    vs = [(r, 0.0, z) for r, z in prof]
    es = [(i, i + 1) for i in range(len(vs) - 1)]
    me.from_pydata(vs, es, [])
    o = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = rot
    s = o.modifiers.new("screw", "SCREW")
    s.axis = "Z"
    s.steps = steps
    s.render_steps = steps
    s.use_merge_vertices = True
    s.merge_threshold = 1e-4
    s.use_normal_calculate = True
    s.use_smooth_shade = True
    if sub:
        ss = o.modifiers.new("sub", "SUBSURF")
        ss.levels = sub
        ss.render_levels = sub
    if mat:
        me.materials.append(mat)
    return o


def tube(name, pts, radius, mat=None, smooth=True, closed=False):
    """A beveled curve through 3D points (NURBS when smooth)."""
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = radius
    cu.bevel_resolution = 8
    cu.use_fill_caps = True
    sp = cu.splines.new("NURBS" if smooth else "POLY")
    sp.points.add(len(pts) - 1)
    for p, c in zip(sp.points, pts):
        p.co = (*c, 1)
    if smooth:
        sp.order_u = min(4, len(pts))
        sp.use_endpoint_u = not closed
    sp.use_cyclic_u = closed
    sp.resolution_u = 24
    o = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(o)
    if mat:
        cu.materials.append(mat)
    return o


def arc(name, R, r, start_deg, end_deg, loc, mat, rot=(0, 0, 0), n=96):
    """Arc of a torus (clockwise from 12 o'clock), lying in local XZ plane facing -Y."""
    pts = []
    for i in range(n + 1):
        a = math.radians(start_deg + (end_deg - start_deg) * i / n)
        pts.append((R * math.sin(a), 0, R * math.cos(a)))
    o = tube(name, pts, r, mat, smooth=False)
    o.data.use_fill_caps = True
    o.location = loc
    o.rotation_euler = rot
    return o


def group(objs, loc=(0, 0, 0), rot=(0, 0, 0), scale=1.0):
    e = bpy.data.objects.new("grp", None)
    bpy.context.collection.objects.link(e)
    for o in objs:
        o.parent = e
    e.location = loc
    e.rotation_euler = rot
    e.scale = (scale, scale, scale)
    return e


def light(name, loc, target, color, power, size=2.0, size_y=None, kind="AREA", spread=55):
    bpy.ops.object.light_add(type=kind, location=loc)
    lt = bpy.context.active_object
    lt.name = name
    lt.data.color = color
    lt.data.energy = power
    if kind == "AREA":
        if size_y:
            lt.data.shape = "RECTANGLE"
            lt.data.size, lt.data.size_y = size, size_y
        else:
            lt.data.size = size
        lt.data.spread = math.radians(spread)
    else:
        lt.data.shadow_soft_size = size
    d = Vector(target) - Vector(loc)
    lt.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return lt


def camera(loc, target, lens=85, shift_x=0.0, shift_y=0.0, fstop=None, focus=None):
    bpy.ops.object.camera_add(location=loc)
    c = bpy.context.active_object
    d = Vector(target) - Vector(loc)
    c.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    c.data.lens = lens
    c.data.sensor_width = 36
    c.data.shift_x = shift_x
    c.data.shift_y = shift_y
    if fstop:
        c.data.dof.use_dof = True
        c.data.dof.aperture_fstop = fstop
        c.data.dof.focus_distance = focus if focus else d.length
    sc.camera = c
    return c


def floor(color="#07090C", rough=0.16, size=200):
    """Glossy dark floor whose reflections blur out with distance (roughness ramps on |xy|)."""
    bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 0, 0))
    f = bpy.context.active_object
    m = principled("floor", srgb(color), rough=rough, coat=0.0)
    nt = m.node_tree
    b = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ln = nt.nodes.new("ShaderNodeVectorMath")
    ln.operation = "LENGTH"
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.inputs[1].default_value = 4.0
    mr.inputs[2].default_value = 30.0
    mr.inputs[3].default_value = rough
    mr.inputs[4].default_value = 0.55
    nt.links.new(tc.outputs["Object"], ln.inputs[0])
    nt.links.new(ln.outputs["Value"], mr.inputs[0])
    nt.links.new(mr.outputs[0], b.inputs["Roughness"])
    f.data.materials.append(m)
    return f


def glow_card(loc, size, color=MINT, strength=0.6, rot=(math.pi / 2, 0, 0)):
    """A far-away plane with a soft radial emission blob: the faint mint halo behind the hero."""
    bpy.ops.mesh.primitive_plane_add(size=size, location=loc, rotation=rot)
    p = bpy.context.active_object
    m = bpy.data.materials.new("glowcard")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    g = nt.nodes.new("ShaderNodeTexGradient")
    g.gradient_type = "SPHERICAL"
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Location"].default_value = (0, 0, 0)
    mp.inputs["Scale"].default_value = (2.0, 2.0, 2.0)
    pw = nt.nodes.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 2.2
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs[0].default_value = (*color, 1)
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = strength
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeAddShader")
    nt.links.new(tc.outputs["Object"], mp.inputs[0])
    nt.links.new(mp.outputs[0], g.inputs[0])
    nt.links.new(g.outputs["Fac"], pw.inputs[0])
    nt.links.new(pw.outputs[0], mul.inputs[0])
    nt.links.new(mul.outputs[0], e.inputs[1])
    nt.links.new(e.outputs[0], mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(mix.outputs[0], o.inputs[0])
    p.data.materials.append(m)
    p.visible_shadow = False
    p.visible_glossy = False
    p.visible_diffuse = False
    return p


def bokeh(center, spread, n, seed=3, color=MINT, strength=1.6, rmin=0.025, rmax=0.08):
    """Soft mint specks: spheres whose emission fades toward the silhouette (fake DOF bokeh)."""
    rnd = random.Random(seed)
    m = bpy.data.materials.new("bokeh")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    lw = nt.nodes.new("ShaderNodeLayerWeight")
    lw.inputs[0].default_value = 0.5
    inv = nt.nodes.new("ShaderNodeMath")
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    pw = nt.nodes.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 2.5
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs[0].default_value = (*color, 1)
    e.inputs[1].default_value = strength
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(lw.outputs["Facing"], inv.inputs[1])
    nt.links.new(inv.outputs[0], pw.inputs[0])
    nt.links.new(pw.outputs[0], mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(e.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], o.inputs[0])
    for i in range(n):
        x = center[0] + rnd.uniform(-spread[0], spread[0])
        y = center[1] + rnd.uniform(-spread[1], spread[1])
        z = center[2] + rnd.uniform(-spread[2], spread[2])
        r = rnd.uniform(rmin, rmax) * (1.0 if rnd.random() < 0.8 else 2.2)
        s = sphere("bk", r, (x, y, max(0.15, z)), m, segs=16)
        s.visible_shadow = False
        s.visible_glossy = False
        s.visible_diffuse = False


# ------------------------------------------------------------------ props
def mark(loc=(0, 0, 0), size=1.0, rot=(0, 0, 0), core_strength=5.0, glass_tint="#CFFBE3", frost=0.12):
    """BLACKBOX mark: three stacked rounded slabs of frosted mint glass, each with a glowing core."""
    s = size
    parts = []
    glass = principled("mark_glass", srgb(glass_tint), rough=frost, trans=1.0, ior=1.45, coat=1.0)
    core = emission("mark_core", MINT, core_strength)
    slab_h, gap = 0.29 * s, 0.065 * s
    total = 3 * slab_h + 2 * gap
    for k in range(3):
        z = -total / 2 + slab_h / 2 + k * (slab_h + gap)
        parts.append(rbox("slab", (s, 0.62 * s, slab_h), (0, 0, z), bevel=0.11 * s, segs=10, mat=glass))
        c = rbox("core", (s * 0.74, 0.36 * s, slab_h * 0.42), (0, 0, z), bevel=0.05 * s, segs=6, mat=core)
        c.visible_shadow = False
        parts.append(c)
    return group(parts, loc, rot)


def trophy(loc=(0, 0, 0), scale=1.0, lit=True):
    """Lathe-turned cup on a two-step plinth with NURBS handles. Height ≈ 3.15 * scale."""
    gold = M_gold(lit)
    prof_cup = [
        (0.0, 1.32), (0.12, 1.32), (0.13, 1.36), (0.24, 1.42), (0.45, 1.5), (0.68, 1.66), (0.86, 1.92),
        (0.97, 2.25), (1.03, 2.6), (1.06, 2.86), (1.1, 2.92), (1.12, 2.96), (1.08, 2.98), (1.03, 2.95),
        (1.0, 2.86), (0.96, 2.55), (0.88, 2.2), (0.72, 1.9), (0.45, 1.66), (0.0, 1.56),
    ]
    prof_stem = [
        (0.0, 0.5), (0.34, 0.5), (0.36, 0.54), (0.2, 0.62), (0.13, 0.75), (0.11, 0.9), (0.2, 0.97),
        (0.26, 1.02), (0.2, 1.08), (0.12, 1.14), (0.11, 1.25), (0.14, 1.34), (0.0, 1.34),
    ]
    parts = [lathe("cup", prof_cup, mat=gold, sub=2), lathe("stem", prof_stem, mat=gold, sub=2)]
    plinth = M_obsidian() if lit else principled("plinth_l", srgb("#0b0f13"), rough=0.3, coat=0.6)
    parts.append(rbox("plinth", (1.35, 1.35, 0.36), (0, 0, 0.18), bevel=0.05, segs=4, mat=plinth))
    parts.append(rbox("band", (1.12, 1.12, 0.14), (0, 0, 0.43), bevel=0.04, segs=4, mat=gold))
    for side in (-1, 1):
        pts = [(side * 0.98, 0, 2.62), (side * 1.42, 0, 2.66), (side * 1.62, 0, 2.38),
               (side * 1.5, 0, 2.0), (side * 1.12, 0, 1.86), (side * 0.86, 0, 1.92)]
        parts.append(tube("handle", pts, 0.075, gold))
    return group(parts, loc, (0, 0, 0), scale)


def coin_mesh(lit=True):
    m = M_gold(lit)
    prof = [(0.0, 0.0), (0.4, 0.0), (0.43, 0.012), (0.44, 0.04), (0.43, 0.068), (0.4, 0.08), (0.37, 0.08),
            (0.355, 0.066), (0.0, 0.066)]
    o = lathe("coin", prof, mat=m, steps=96, sub=1)
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    me = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    bpy.data.objects.remove(o)
    for p in me.polygons:
        p.use_smooth = True
    return me


def coin(me, loc, rot, scale=1.0):
    o = bpy.data.objects.new("coin", me)
    bpy.context.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = rot
    o.scale = (scale, scale, scale)
    return o


def coin_pile(me, center, n, radius, seed=1, scale=1.0):
    rnd = random.Random(seed)
    for i in range(n):
        a = rnd.random() * math.tau
        r = radius * (0.35 + 0.65 * math.sqrt(rnd.random()))
        x, y = center[0] + r * math.cos(a), center[1] + r * math.sin(a)
        tilt = rnd.uniform(0, 0.35) if rnd.random() < 0.7 else rnd.uniform(0.8, 1.4)
        z = 0.0 if tilt < 0.5 else 0.42 * math.sin(tilt) * scale
        coin(me, (x, y, z), (tilt, 0, rnd.uniform(0, math.tau)), scale)


def coin_stack(me, loc, n, seed=2, scale=1.0):
    rnd = random.Random(seed)
    for i in range(n):
        coin(me, (loc[0] + rnd.uniform(-0.02, 0.02), loc[1] + rnd.uniform(-0.02, 0.02), loc[2] + i * 0.081 * scale),
             (0, 0, rnd.uniform(0, math.tau)), scale)


def crown(loc, scale=1.0):
    g = M_gold(True)
    parts = [torus("cr_ring", 0.42, 0.06, (0, 0, 0.06), g)]
    parts.append(lathe("cr_band", [(0.4, 0.0), (0.44, 0.0), (0.45, 0.16), (0.41, 0.17), (0.4, 0.17)], mat=g, sub=1))
    for i in range(5):
        a = i * math.tau / 5 + 0.3
        x, y = 0.43 * math.cos(a), 0.43 * math.sin(a)
        bpy.ops.mesh.primitive_cone_add(radius1=0.13, radius2=0.0, depth=0.42, location=(x, y, 0.36), vertices=32)
        c = _finish(bpy.context.active_object, g)
        c.rotation_euler = (0, 0, a)
        parts.append(c)
        parts.append(sphere("cr_ball", 0.055, (x, y, 0.6), g, 24))
    return group(parts, loc, (0, 0, 0), scale)


def stopwatch(loc, scale=1.0, rot=(0, 0, 0), progress_deg=150, hand_deg=150, lit=True):
    """Chrome stopwatch facing -Y in its local frame. Case radius 1.5."""
    chrome = M_chrome()
    face = principled("face", srgb("#0A0F12"), rough=0.35, coat=0.6)
    mint = emission("sw_mint", MINT, 7.0)
    tick = emission("sw_tick", srgb("#DDE6EE"), 1.4)
    tick_dim = emission("sw_tick2", srgb("#8090A0"), 0.6)
    X = (math.pi / 2, 0, 0)  # lathe Z -> -Y (facing camera)
    parts = []
    case = [(0.0, -0.22), (1.25, -0.22), (1.42, -0.17), (1.52, -0.06), (1.54, 0.06), (1.5, 0.16), (1.42, 0.22),
            (1.32, 0.24), (1.27, 0.2), (1.25, 0.1)]
    parts.append(lathe("case", case, mat=chrome, rot=X))
    parts.append(cyl("dial", 1.26, 0.04, (0, -0.1, 0), face, rot=X))
    # minute track: 60 ticks, 12 majors
    for i in range(60):
        a = math.radians(i * 6)
        major = i % 5 == 0
        L = 0.16 if major else 0.07
        r = 1.1 - L / 2
        o = rbox("tick", (0.035 if major else 0.016, 0.02, L), (r * math.sin(a), -0.13, r * math.cos(a)),
                 bevel=0.005, segs=1, mat=tick if major else tick_dim)
        o.rotation_euler = (0, a, 0)
        parts.append(o)
    # progress arc
    parts.append(arc("prog", 0.84, 0.045, 0, progress_deg, (0, -0.13, 0), mint))
    parts.append(arc("prog_bg", 0.84, 0.03, progress_deg + 4, 356, (0, -0.125, 0),
                     principled("prog_bg", srgb("#1b2a26"), rough=0.4)))
    # hand
    a = math.radians(hand_deg)
    hand = rbox("hand", (0.05, 0.03, 1.15), (0.36 * math.sin(a), -0.19, 0.36 * math.cos(a)), bevel=0.012, segs=2,
                mat=chrome)
    hand.rotation_euler = (0, a, 0)
    parts.append(hand)
    tip = rbox("tip", (0.055, 0.032, 0.26), (0.84 * math.sin(a), -0.2, 0.84 * math.cos(a)), bevel=0.012, segs=2,
               mat=mint)
    tip.rotation_euler = (0, a, 0)
    parts.append(tip)
    parts.append(cyl("hub", 0.09, 0.1, (0, -0.2, 0), chrome, rot=X, bevel=0.02))
    parts.append(cyl("hub2", 0.035, 0.12, (0, -0.23, 0), mint, rot=X))
    # sub-dial at 6
    parts.append(torus("sub", 0.26, 0.012, (0, -0.125, -0.5), tick_dim, rot=X))
    # crystal
    crystal = [(0.0, 0.29), (0.6, 0.28), (1.0, 0.25), (1.27, 0.2)]
    cr = lathe("crystal", crystal, mat=M_glass("#FFFFFF", 0.0), rot=X, sub=1)
    cr.modifiers.new("sol", "SOLIDIFY").thickness = 0.02
    cr.visible_shadow = False
    parts.append(cr)
    # crown + bow + pushers
    parts.append(cyl("stem", 0.1, 0.25, (0, 0, 1.62), chrome))
    kn = cyl("crown", 0.24, 0.22, (0, 0, 1.82), chrome, verts=48, bevel=0.03)
    parts.append(kn)
    parts.append(torus("bow", 0.42, 0.06, (0, 0, 2.28), chrome, rot=(0, 0, 0)))
    parts[-1].rotation_euler = (0, math.pi / 2, 0)
    for side in (-1, 1):
        aa = math.radians(side * 42)
        r = 1.6
        p = cyl("pusher", 0.12, 0.3, (r * math.sin(aa), 0, r * math.cos(aa)), chrome, verts=48, bevel=0.025)
        p.rotation_euler = (0, aa, 0)
        parts.append(p)
    return group(parts, loc, rot, scale)


def candle(loc, h, w=0.22, wick=0.3, mat=None):
    x, y, z = loc
    parts = [rbox("cnd", (w, w, h), (x, y, z + h / 2), bevel=0.025, segs=3, mat=mat),
             rbox("wick", (0.03, 0.03, h + wick), (x, y, z + h / 2), bevel=0.01, segs=1, mat=mat)]
    return parts


# ------------------------------------------------------------------ scenes
LEVEL_COLORS = ["#2FE08A", "#3D8BFF", "#9B5CFF", "#F2B84B", "#FF4D4D"]


def desat(c, k):
    lum = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    return tuple(lum + (x - lum) * k for x in c)


def base_lights(target, key=900, rim=900, fill=60, key_color=MINT):
    t = Vector(target)
    light("key", t + Vector((-3.6, -3.2, 2.6)), t, key_color, key, 2.4)
    light("rim", t + Vector((3.0, 4.6, 4.2)), t, RIM, rim, 1.2, 3.4)
    light("fill", t + Vector((3.8, -3.6, 0.8)), t, (1, 1, 1), fill, 3.0)


def scene_level(n):
    """Five glass columns rising left→right; column n lit, crown above it."""
    floor()
    heights = [1.55, 2.05, 2.6, 3.2, 3.85]
    xs = [-2.2, -1.1, 0.0, 1.1, 2.2]
    parts = []
    for i in range(5):
        col = srgb(LEVEL_COLORS[i])
        active = (i + 1) == n
        h = heights[i]
        glass = principled(f"g{i}", (0.92, 0.96, 0.95), rough=0.04, trans=1.0, ior=1.22, coat=1.0)
        rbox(f"col{i}", (0.86, 0.86, h), (xs[i], 0, 0.12 + h / 2), bevel=0.12, segs=10, mat=glass)
        strength = 9.0 if active else 0.9
        ccol = col if active else desat(col, 0.35)
        core = emission(f"c{i}", ccol, strength)
        c = cyl(f"core{i}", 0.2 if active else 0.17, h - 0.32, (xs[i], 0, 0.12 + h / 2), core, verts=64)
        c.visible_shadow = False
        tint = principled(f"t{i}", ccol, rough=0.25, trans=0.0, emit=ccol, estr=0.35 if active else 0.04)
        rbox(f"cap{i}", (0.7, 0.7, 0.05), (xs[i], 0, 0.12 + h - 0.12), bevel=0.02, segs=3, mat=tint)
        cyl(f"puck{i}", 0.6, 0.12, (xs[i], 0, 0.06), M_chrome(), bevel=0.03)
        if active:
            light(f"pl{i}", (xs[i], -0.9, 0.12 + h * 0.55), (xs[i], 0, h * 0.5), col, 260, 0.6, kind="POINT")
            crown((xs[i], 0, 0.12 + h + 0.12), 0.62)
    glow_card((0.4, 9, 2.4), 18, MINT, 0.35)
    bokeh((0.8, 7.0, 2.8), (5, 2.5, 2.6), 28, seed=n)
    base_lights((0, 0, 1.6), key=1100, rim=1400, fill=80)
    # hero sits in x 0.47..0.97 of the frame
    camera((-0.2, -27.0, 3.6), (0.0, 0, 2.0), lens=85, shift_x=-0.225, shift_y=0.02, fstop=5.6)


def scene_level5():
    floor()
    me = coin_mesh(True)
    trophy((0, 0, 0), 1.18, True)
    coin_pile(me, (0, -0.2), 46, 2.4, seed=5, scale=0.9)
    # coins arcing up right → left
    rnd = random.Random(9)
    for i in range(16):
        t = i / 15
        x = 3.2 - 5.0 * t
        z = 0.6 + 3.8 * math.sin(math.pi * (0.15 + 0.7 * t)) + rnd.uniform(-0.3, 0.3)
        y = -0.6 + rnd.uniform(-0.8, 0.8)
        coin(me, (x, y, z), (rnd.uniform(0, math.tau), rnd.uniform(0, math.tau), 0), 0.75 + rnd.random() * 0.25)
    # out-of-focus foreground coins on the right
    for (x, y, z, s) in [(2.4, -4.2, 0.9, 1.4), (1.2, -5.0, 2.2, 1.2), (3.2, -3.4, 2.9, 1.1)]:
        coin(me, (x, y, z), (rnd.uniform(0.6, 1.4), rnd.uniform(0, 1), rnd.uniform(0, 3)), s)
    glow_card((0, 9, 2.6), 18, MINT, 0.3)
    bokeh((0, 7.0, 3.0), (5, 2.5, 2.6), 26, seed=7)
    base_lights((0, 0, 1.9), key=300, rim=1500, fill=120)
    light("warm", (2.5, -3.0, 6.0), (0, 0, 2.2), WARM, 1100, 2.0)
    camera((-0.3, -29.0, 3.6), (0.0, 0, 2.3), lens=85, shift_x=-0.2, shift_y=0.02, fstop=4.0, focus=28.0)


def scene_in_market():
    floor()
    up = principled("up", MINT_SOFT, rough=0.06, trans=0.85, ior=1.45, emit=MINT, estr=1.6, coat=1.0)
    dn = principled("dn", srgb("#E57976"), rough=0.08, trans=0.6, emit=srgb("#E57976"), estr=0.9, coat=1.0)
    rnd = random.Random(11)
    price = 0.4
    for i in range(17):
        t = i / 16
        x = -2.2 + 5.4 * t
        y = 1.8 + 2.4 * t
        o = abs(rnd.gauss(0.2, 0.12)) if i % 6 != 4 else -abs(rnd.gauss(0.18, 0.06))
        h = abs(o) + 0.18 + 0.15 * t
        candle((x, y, price), h, 0.24, 0.25 + rnd.random() * 0.35, up if o > 0 else dn)
        price = max(0.25, price + o * 0.8 + 0.06)
    stopwatch((0.9, -0.4, 1.95), 1.0, rot=(math.radians(4), 0, math.radians(-12)), progress_deg=150, hand_deg=150)
    glow_card((0.8, 9, 2.4), 18, MINT, 0.35)
    bokeh((0.8, 7.0, 2.8), (5, 2.5, 2.6), 26, seed=4)
    base_lights((0.9, 0, 1.95), key=1100, rim=1500, fill=120)
    camera((0.6, -26.0, 3.0), (0.9, 0, 2.1), lens=85, shift_x=-0.225, shift_y=0.02, fstop=5.6, focus=26.0)


def scene_profit(lit=True):
    floor()
    me = coin_mesh(lit)
    trophy((0, 0, 0), 1.0, lit)
    coin_pile(me, (0, -0.1), 26, 2.0, seed=3, scale=0.85)
    coin_stack(me, (1.55, -0.9, 0), 7, scale=0.85)
    coin_stack(me, (-1.45, -0.6, 0), 4, scale=0.85)
    if lit:
        glow_card((0, 9, 2.2), 16, MINT, 0.35)
        bokeh((0, 7, 2.8), (4, 2.5, 2.4), 22, seed=2)
        base_lights((0, 0, 1.6), key=300, rim=1400, fill=110)
        light("warm", (2.5, -3.0, 6.0), (0, 0, 2.0), WARM, 1000, 2.0)
    else:
        glow_card((0, 9, 2.2), 16, RIM, 0.12)
        base_lights((0, 0, 1.6), key=900, rim=1600, fill=60, key_color=RIM)
    camera((0.0, -19.0, 2.6), (0.0, 0, 1.7), lens=85, shift_x=-0.04, shift_y=-0.14, fstop=5.6)


def scene_support():
    """Mark hovering over a dark platform with glowing rings and a faint light beam (Mini App bg)."""
    world_color("#0c1019")
    floor("#0c1019", 0.14)
    plat = M_obsidian()
    lathe("plat", [(0, 0), (2.0, 0), (2.08, 0.04), (2.1, 0.14), (2.04, 0.2), (1.9, 0.22), (0, 0.22)], mat=plat, sub=1)
    ring = emission("ring", MINT, 3.0)
    ring_dim = emission("ring2", MINT, 1.1)
    for i, R in enumerate((0.75, 1.3, 1.85)):
        torus(f"r{i}", R, 0.018, (0, 0, 0.225), ring if i != 1 else ring_dim)
    for i, R in enumerate((2.7, 3.6)):
        torus(f"fr{i}", R, 0.012, (0, 0, 0.005), ring_dim)
    # volumetric beam
    bpy.ops.mesh.primitive_cone_add(radius1=1.25, radius2=0.45, depth=2.2, location=(0, 0, 1.33), vertices=96)
    beam = bpy.context.active_object
    m = bpy.data.materials.new("beam")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    o = nt.nodes.new("ShaderNodeOutputMaterial")
    v = nt.nodes.new("ShaderNodeEmission")
    v.inputs[0].default_value = (*MINT, 1)
    v.inputs[1].default_value = 0.0
    # emission volume via Principled Volume
    pv = nt.nodes.new("ShaderNodeVolumePrincipled")
    pv.inputs["Density"].default_value = 0.0
    pv.inputs["Emission Strength"].default_value = 0.09
    pv.inputs["Emission Color"].default_value = (*MINT, 1)
    nt.links.new(pv.outputs[0], o.inputs["Volume"])
    beam.data.materials.append(m)
    beam.visible_shadow = False
    mark((0, 0, 2.75), 1.25, rot=(math.radians(-8), math.radians(10), math.radians(-24)), core_strength=5.5)
    bokeh((0, 4, 2.6), (4.5, 2, 2.2), 22, seed=12)
    light("key", (-4, -4, 5), (0, 0, 2.6), MINT, 900, 2.5)
    light("rim", (4, 4, 4.5), (0, 0, 2.6), RIM, 1300, 1.2, 3.4)
    light("top", (0, 0, 7), (0, 0, 2.6), (1, 1, 1), 160, 2.0)
    camera((0, -13.5, 4.2), (0, 0, 1.75), lens=50, fstop=5.6)


def scene_splash():
    floor("#07090C", 0.12)
    mark((0, 0, 1.55), 1.85, rot=(0, 0, math.radians(-26)), core_strength=5.0)
    glow_card((0, 8, 2.0), 14, MINT, 0.45)
    bokeh((0, 5, 2.4), (3.5, 2.0, 2.0), 22, seed=21)
    light("key", (-4, -4, 4.5), (0, 0, 1.5), MINT, 900, 2.5)
    light("rim", (4, 4, 4.5), (0, 0, 1.5), RIM, 1400, 1.2, 3.4)
    camera((0, -11.0, 2.6), (0, 0, 1.45), lens=60, fstop=4.0)


def scene_avatar(k):
    """Abstract 3D form on #2E344A. 24 variants: 8 shapes × 3 materials."""
    world_color("#2E344A")
    rnd = random.Random(k * 13)
    mats = [M_chrome, lambda: M_gold(True),
            lambda: principled("mg", MINT_SOFT, rough=0.06, trans=1.0, ior=1.45, emit=MINT, estr=0.8, coat=1.0),
            M_obsidian]
    shape = (k - 1) % 8
    m = mats[((k - 1) // 8 + shape) % 4]()
    m2 = mats[((k - 1) // 8 + shape + 2) % 4]()
    if shape == 0:
        sphere("s", 1.0, (0, 0, 0), m)
        torus("t", 1.12, 0.05, (0, 0, 0), m2, rot=(1.2, 0.3, 0))
        o = bpy.data.objects["s"]
        o.scale = (0.82, 0.82, 0.82)
    elif shape == 1:
        torus("t", 0.85, 0.36, (0, 0, 0), m, rot=(1.0, 0.25, 0.4))
    elif shape == 2:
        rbox("b", (1.4, 1.4, 1.4), (0, 0, 0), bevel=0.32, segs=10, mat=m, rot=(0.6, 0.4, 0.7))
    elif shape == 3:
        bpy.ops.mesh.primitive_cone_add(radius1=1.05, depth=1.7, location=(0, 0, -0.15), vertices=4,
                                        rotation=(0.15, 0.1, 0.6))
        o = bpy.context.active_object
        o.modifiers.new("bv", "BEVEL").width = 0.06
        _finish(o, m, smooth=False)
    elif shape == 4:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(0, 0, 0), segments=64, ring_count=32)
        o = bpy.context.active_object
        o.scale = (1, 1, 1.8)
        o.rotation_euler = (0.3, 0.5, 0)
        _finish(o, m)
    elif shape == 5:
        torus("a", 0.85, 0.12, (0, 0, 0), m, rot=(1.3, 0, 0.2))
        torus("b", 0.85, 0.12, (0, 0, 0), m2, rot=(1.3, 0, 1.75))
    elif shape == 6:
        sphere("a", 0.62, (-0.42, 0, 0.25), m)
        sphere("b", 0.5, (0.52, -0.2, -0.32), m2)
    else:
        cyl("c", 0.85, 0.5, (0, 0, 0), m, bevel=0.15, rot=(1.1, 0.4, 0))
        cyl("c2", 0.4, 0.6, (0, 0, 0), m2, bevel=0.1, rot=(1.1, 0.4, 0))
    light("key", (-3, -3, 3), (0, 0, 0), (1, 1, 1), 380, 2)
    light("rim", (3, 3, 2), (0, 0, 0), MINT, 420, 2)
    light("rim2", (3, -1, -2), (0, 0, 0), RIM, 160, 2)
    camera((0, -8.0, 0.6), (0, 0, 0), lens=100)


def _blob(objs, voxel=0.05, ratio=0.035, mat=None):
    """Join primitives, voxel-remesh them into one skin, then collapse to a faceted low-poly sculpt."""
    bpy.ops.object.select_all(action="DESELECT")
    meshes = []
    for o in objs:
        if o.type == "CURVE":
            bpy.context.view_layer.objects.active = o
            o.select_set(True)
            bpy.ops.object.convert(target="MESH")
            o.select_set(False)
        meshes.append(bpy.context.view_layer.objects.active if o.type == "CURVE" else o)
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    o = bpy.context.active_object
    r = o.modifiers.new("rm", "REMESH")
    r.mode = "VOXEL"
    r.voxel_size = voxel
    d = o.modifiers.new("dec", "DECIMATE")
    d.ratio = ratio
    bpy.ops.object.convert(target="MESH")
    for p in o.data.polygons:
        p.use_smooth = False
    o.data.materials.clear()
    if mat:
        o.data.materials.append(mat)
    return o


def ellipsoid(loc, scale, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=1, location=loc, segments=48, ring_count=24, rotation=rot)
    o = bpy.context.active_object
    o.scale = scale
    return o


def horn(pts, r0, r1):
    cu = bpy.data.curves.new("horn", "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = 1.0
    cu.bevel_resolution = 6
    cu.use_fill_caps = True
    sp = cu.splines.new("NURBS")
    sp.points.add(len(pts) - 1)
    for i, (p, c) in enumerate(zip(sp.points, pts)):
        p.co = (*c, 1)
        t = i / (len(pts) - 1)
        p.radius = r0 + (r1 - r0) * t
    sp.order_u = 4
    sp.use_endpoint_u = True
    sp.resolution_u = 24
    o = bpy.data.objects.new("horn", cu)
    bpy.context.collection.objects.link(o)
    return o


def bull_head():
    """Bull head + neck, facing +X, origin under the skull."""
    parts = [
        ellipsoid((0, 0, 0), (1.05, 0.78, 0.86)),            # skull
        ellipsoid((1.0, 0, -0.6), (0.75, 0.52, 0.5), (0, 0.35, 0)),      # muzzle
        ellipsoid((1.55, 0, -0.95), (0.3, 0.46, 0.34)),       # nose pad
        ellipsoid((0.45, 0, -0.85), (0.7, 0.5, 0.4)),         # jaw
        ellipsoid((-0.9, 0, -1.0), (1.1, 0.85, 1.2), (0, 0.6, 0)),  # neck
        ellipsoid((-1.4, 0, -2.4), (1.2, 1.0, 1.4)),          # chest
        ellipsoid((0.15, 0, 0.62), (0.55, 0.62, 0.3)),        # poll
    ]
    for s in (-1, 1):
        parts.append(ellipsoid((-0.15, s * 0.95, 0.25), (0.42, 0.2, 0.18), (s * 0.4, 0, 0)))  # ear
        parts.append(ellipsoid((0.55, s * 0.55, 0.05), (0.14, 0.1, 0.1)))  # brow
        parts.append(horn([(0.05, s * 0.55, 0.5), (0.05, s * 1.25, 0.62), (0.2, s * 1.75, 1.05),
                           (0.45, s * 1.8, 1.6), (0.75, s * 1.55, 2.0)], 0.24, 0.03))
    return parts


def bear_head():
    """Bear head + hump, facing -X."""
    parts = [
        ellipsoid((0, 0, 0), (1.0, 0.95, 0.9)),               # skull
        ellipsoid((-0.95, 0, -0.3), (0.65, 0.48, 0.42)),      # snout
        ellipsoid((-1.5, 0, -0.22), (0.2, 0.24, 0.18)),       # nose
        ellipsoid((-0.55, 0, -0.65), (0.6, 0.5, 0.35)),       # jaw
        ellipsoid((0.85, 0, -0.8), (1.1, 0.95, 1.1), (0, -0.5, 0)),  # neck
        ellipsoid((1.5, 0, -2.2), (1.2, 1.1, 1.4)),          # hump
        ellipsoid((-0.45, 0, 0.35), (0.45, 0.6, 0.25)),       # brow
    ]
    for s in (-1, 1):
        parts.append(ellipsoid((0.2, s * 0.62, 0.78), (0.26, 0.16, 0.3)))   # ear
        parts.append(ellipsoid((0.0, s * 0.95, -0.25), (0.45, 0.25, 0.5)))  # cheek ruff
    return parts


def scene_backdrop():
    """Bull (left) vs bear (right) facing the centre; monochrome, rim-lit. Toned down in hero_post --mono."""
    world_color("#000000", 0.0)
    mat = principled("sculpt", srgb("#3a4152"), rough=0.55, metal=0.0)
    bull = _blob(bull_head(), voxel=0.045, ratio=0.02, mat=mat)
    bull.location = (-2.35, 0.0, 2.15)
    bull.rotation_euler = (0, 0, math.radians(-32))
    bull.scale = (1.15, 1.15, 1.15)
    bear = _blob(bear_head(), voxel=0.045, ratio=0.02, mat=mat)
    bear.location = (2.4, 0.0, 1.85)
    bear.rotation_euler = (0, 0, math.radians(32))
    bear.scale = (1.15, 1.15, 1.15)
    light("rimL", (-2.0, 5.0, 4.5), (-2.4, 0, 2.2), (0.85, 0.9, 1.0), 2200, 2.0)
    light("rimR", (2.0, 5.0, 4.5), (2.4, 0, 2.0), (0.85, 0.9, 1.0), 2200, 2.0)
    light("sideL", (-7.0, -1.0, 3.5), (-2.4, 0, 2.0), (0.8, 0.86, 1.0), 900, 3.0)
    light("sideR", (7.0, -1.0, 3.5), (2.4, 0, 2.0), (0.8, 0.86, 1.0), 900, 3.0)
    light("front", (0, -9, 5), (0, 0, 2), (1, 1, 1), 450, 6.0)
    camera((0, -11.5, 2.4), (0, 0, 2.6), lens=45)


SCENES = {
    "in_market": scene_in_market,
    "profit": lambda: scene_profit(True),
    "loss": lambda: scene_profit(False),
    "support": scene_support,
    "splash": scene_splash,
    "level5": scene_level5,
    "backdrop": scene_backdrop,
}
if scene_name in SCENES:
    SCENES[scene_name]()
elif scene_name.startswith("level"):
    scene_level(int(scene_name[5:]))
elif scene_name.startswith("avatar"):
    scene_avatar(int(scene_name[6:]))
else:
    raise SystemExit(f"unknown scene {scene_name}")

bpy.ops.render.render(write_still=True)
print("rendered", OUT)
