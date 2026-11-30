"""Reusable hero props: trophy, coin piles, flying coins, gems, glow backdrop, stopwatch."""
from __future__ import annotations

import math

import bpy
from mathutils import Euler, Vector

import common as C


# ---------------------------------------------------------------- backdrop glow
def glow_backdrop(loc, size, hex_color, strength=1.0, falloff=1.0, name="Glow"):
    """A large camera-facing card with a soft radial emission (the coloured haze
    behind a hero). Invisible to reflections of itself, lights the scene a bit."""
    bpy.ops.mesh.primitive_plane_add(size=size, location=loc)
    ob = bpy.context.active_object
    ob.name = name
    ob.rotation_euler = (math.radians(90), 0, 0)
    m = bpy.data.materials.new(name + "Mat")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Location"].default_value = (-0.5, -0.5, 0)
    gr = nt.nodes.new("ShaderNodeTexGradient")
    gr.gradient_type = "SPHERICAL"
    cr = nt.nodes.new("ShaderNodeValToRGB")
    cr.color_ramp.interpolation = "EASE"
    cr.color_ramp.elements[0].color = (0, 0, 0, 1)
    cr.color_ramp.elements[1].position = 1.0
    cr.color_ramp.elements[1].color = C.hex_lin(hex_color)
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Strength"].default_value = strength
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    L = nt.links.new
    L(tc.outputs["UV"], mp.inputs["Vector"])
    # spherical gradient expects -1..1 around origin: scale UV to that range
    mp.inputs["Scale"].default_value = (2, 2, 2)
    mp.inputs["Location"].default_value = (-1, -1, 0)
    L(mp.outputs[0], gr.inputs[0])
    L(gr.outputs["Fac"], cr.inputs[0])  # colour ramp on raw falloff
    L(cr.outputs["Color"], em.inputs["Color"])
    pw = nt.nodes.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 1.5 * falloff
    L(gr.outputs["Fac"], pw.inputs[0])
    L(pw.outputs[0], mix.inputs[0])
    L(tr.outputs[0], mix.inputs[1])
    L(em.outputs[0], mix.inputs[2])
    L(mix.outputs[0], out.inputs[0])
    ob.data.materials.append(m)
    ob.visible_glossy = False
    ob.visible_shadow = False
    return ob


# ---------------------------------------------------------------- trophy
TROPHY_PROFILE = [
    # (radius, z) – outer surface bottom→lip, then inner wall back down
    (0.0, 0.0), (0.40, 0.0), (0.415, 0.012), (0.415, 0.05), (0.40, 0.065), (0.33, 0.075),
    (0.30, 0.10), (0.30, 0.13), (0.26, 0.15), (0.17, 0.19), (0.10, 0.25), (0.075, 0.32),
    (0.07, 0.40), (0.105, 0.44), (0.11, 0.47), (0.08, 0.51), (0.065, 0.56), (0.07, 0.62),
    (0.10, 0.68), (0.17, 0.73), (0.27, 0.80), (0.36, 0.90), (0.42, 1.02), (0.455, 1.15),
    (0.47, 1.27), (0.475, 1.36), (0.49, 1.39), (0.495, 1.405), (0.485, 1.415),
    (0.455, 1.40), (0.445, 1.30), (0.43, 1.16), (0.40, 1.04), (0.33, 0.93), (0.22, 0.86),
    (0.0, 0.83),
]


def trophy(loc=(0, 0, 0), scale=1.0, mat=None, plinth=True, gem_mat=None, inlay_hex=None):
    mat = mat or C.gold("TrophyGold", 0.13)
    parts = []
    cup = C.lathe("Trophy", TROPHY_PROFILE, steps=192, mat=mat, subsurf=1)
    parts.append(cup)
    # handles: two mirrored bezier tubes
    for side in (1, -1):
        pts = [(side * 0.44, 0, 1.28), (side * 0.70, 0, 1.30), (side * 0.78, 0, 1.12),
               (side * 0.62, 0, 0.90), (side * 0.34, 0, 0.86)]
        h = C.tube_curve(f"Handle{side}", pts, 0.032, mat)
        parts.append(h)
    # gem set into the bowl front
    g = C.gem("TrophyGem", 0.075, gem_mat or C.mint_glass("TrophyGemMat", 0.3, "#3FE39A"))
    g.rotation_euler = (math.radians(90), 0, 0)
    g.location = (0, -0.455, 1.12)
    parts.append(g)
    if plinth:
        bpy.ops.mesh.primitive_cube_add(size=1)
        p = bpy.context.active_object
        p.name = "Plinth"
        p.scale = (0.62, 0.62, 0.17)
        bpy.ops.object.transform_apply(scale=True)
        p.location = (0, 0, 0.085)
        C.bevel(p, 0.02, 4)
        p.data.materials.append(C.principled("PlinthMat", "#121725", roughness=0.18, coat=1.0,
                                             coat_rough=0.04, specular=0.6))
        # thin mint inlay line around the plinth
        bpy.ops.mesh.primitive_cube_add(size=1)
        s = bpy.context.active_object
        s.name = "PlinthLine"
        s.scale = (0.625, 0.625, 0.008)
        bpy.ops.object.transform_apply(scale=True)
        s.location = (0, 0, 0.05)
        s.data.materials.append(C.emission("PlinthLineMat", inlay_hex or C.MINT_HEX, 4.0))
        parts += [p, s]
        for o in (cup, *parts[1:]):
            if o.name not in ("Plinth", "PlinthLine"):
                o.location.z += 0.17
    root = bpy.data.objects.new("TrophyRoot", None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    root.location = loc
    root.scale = (scale, scale, scale)
    return root


# ---------------------------------------------------------------- coins
def coin_material():
    return C.gold("CoinGold", 0.2)


def coin_stack(loc, n, mat, rng, radius=0.16, thick=0.024, jitter=0.012, name="Stack"):
    obs = []
    for i in range(n):
        c = C.coin(f"{name}{i}", radius, thick, mat)
        c.location = (loc[0] + rng.uniform(-jitter, jitter), loc[1] + rng.uniform(-jitter, jitter),
                      (loc[2] if len(loc) > 2 else 0.0) + thick / 2 + i * thick * 1.02)
        c.rotation_euler = (rng.uniform(-0.03, 0.03), rng.uniform(-0.03, 0.03), rng.uniform(0, 6.28))
        obs.append(c)
    return obs


def coin_pile(center, radius, n, mat, rng, coin_r=0.16, name="Pile"):
    """Coins lying around on the floor, some tilted against each other."""
    obs = []
    for i in range(n):
        a = rng.uniform(0, math.tau)
        d = radius * math.sqrt(rng.uniform(0.15, 1.0))
        x, y = center[0] + d * math.cos(a), center[1] + d * math.sin(a)
        tilt = rng.choice([0, 0, 0, rng.uniform(0.2, 0.9)])
        c = C.coin(f"{name}{i}", coin_r * rng.uniform(0.85, 1.05), 0.024, mat)
        c.rotation_euler = (tilt, rng.uniform(-0.1, 0.1), rng.uniform(0, math.tau))
        c.location = (x, y, 0.012 + (math.sin(tilt) * coin_r * 0.9 if tilt else rng.uniform(0, 0.02)))
        obs.append(c)
    return obs


def flying(objs_factory, n, box_min, box_max, rng, name="Fly"):
    obs = []
    for i in range(n):
        o = objs_factory(f"{name}{i}")
        o.location = tuple(rng.uniform(a, b) for a, b in zip(box_min, box_max))
        o.rotation_euler = Euler((rng.uniform(0, math.tau), rng.uniform(0, math.tau), rng.uniform(0, math.tau)))
        obs.append(o)
    return obs


# ---------------------------------------------------------------- stopwatch
def stopwatch(loc=(0, 0, 0), rot_z=0.0, tilt=0.0, progress=0.72, scale=1.0):
    """Chrome stopwatch facing -Y. Dial with ticks, mint progress arc, hands, glass crystal,
    crown with bow ring and two side pushers. Returns the root empty."""
    chrome = C.chrome("WatchChrome", 0.06)
    brushed = C.principled("WatchBrushed", "#C9D1DB", metallic=1.0, roughness=0.22, anisotropic=0.6)
    dial_m = C.principled("Dial", "#0A0E16", roughness=0.55, specular=0.3)
    tick_m = C.principled("Tick", "#B8C2CE", metallic=1.0, roughness=0.25)
    mint_e = C.emission("Progress", "#1FD67E", 2.2)
    mint_dim = C.principled("ProgressTrack", "#0C1018", roughness=0.6, specular=0.2)
    hand_m = C.principled("Hand", "#E9EEF3", roughness=0.3, coat=0.5)
    sec_m = C.emission("SecHand", "#7EF3AF", 2.5)
    crystal_m = C.glass("Crystal", "#F2FFF9", 0.0, 1.5)
    parts = []

    R = 0.62
    case = C.lathe("Case", [
        (0.0, -0.13), (R * 0.86, -0.13), (R * 0.95, -0.115), (R * 1.0, -0.08), (R * 1.02, -0.02),
        (R * 1.02, 0.03), (R * 1.0, 0.07), (R * 0.97, 0.09), (R * 0.93, 0.095), (R * 0.90, 0.088),
        (R * 0.88, 0.07), (0.0, 0.07)], steps=192, mat=chrome, subsurf=1)
    parts.append(case)
    dial = C.lathe("DialDisk", [(0.0, 0.072), (R * 0.88, 0.072)], steps=192, mat=dial_m)
    parts.append(dial)
    # minute ticks
    for i in range(60):
        a = math.tau * i / 60
        big = i % 5 == 0
        L = 0.07 if big else 0.035
        w = 0.016 if big else 0.007
        bpy.ops.mesh.primitive_cube_add(size=1)
        t = bpy.context.active_object
        t.scale = (w, L, 0.006)
        r = R * 0.78 - L / 2
        t.location = (r * math.sin(a), r * math.cos(a), 0.078)
        t.rotation_euler = (0, 0, -a)
        t.data.materials.append(tick_m)
        parts.append(t)
    # progress arc (mint, emissive) + dim track, built as partial lathe rings
    def ring(name, r0, r1, frac, mat, z):
        bpy.ops.mesh.primitive_circle_add(vertices=4)
        me = bpy.data.meshes.new(name)
        steps = max(8, int(220 * frac))
        verts, faces = [], []
        for k in range(steps + 1):
            a = math.tau * frac * k / steps
            for rr in (r0, r1):
                verts.append((rr * math.sin(a), rr * math.cos(a), z))
        for k in range(steps):
            i = k * 2
            faces.append((i, i + 1, i + 3, i + 2))
        me.from_pydata(verts, [], faces)
        bpy.data.objects.remove(bpy.context.active_object)
        ob = bpy.data.objects.new(name, me)
        bpy.context.collection.objects.link(ob)
        sol = ob.modifiers.new("Sol", "SOLIDIFY")
        sol.thickness = 0.01
        ob.data.materials.append(mat)
        return ob
    parts.append(ring("Track", R * 0.795, R * 0.87, 0.999, mint_dim, 0.076))
    parts.append(ring("Arc", R * 0.795, R * 0.87, progress, mint_e, 0.081))
    # inner sub-dial
    sub = C.lathe("SubDial", [(0.0, 0.074), (0.10, 0.074), (0.108, 0.077), (0.112, 0.074)], 96,
                  C.principled("SubDialM", "#151B29", roughness=0.25, metallic=0.4))
    sub.location = (0, -0.24, 0.0)
    parts.append(sub)
    # hands
    def hand(name, length, width, angle, z, tail=0.08, mat=None):
        bpy.ops.mesh.primitive_cube_add(size=1)
        h = bpy.context.active_object
        h.name = name
        h.scale = (width, length + tail, 0.008)
        bpy.ops.object.transform_apply(scale=True)
        for v in h.data.vertices:
            v.co.y += (length - tail) / 2
        h.rotation_euler = (0, 0, -angle)
        h.location = (0, 0, z)
        h.data.materials.append(mat or hand_m)
        return h
    parts.append(hand("HandMin", R * 0.55, 0.026, math.tau * 0.12, 0.092))
    parts.append(hand("HandSec", R * 0.76, 0.010, math.tau * progress, 0.100, 0.13, sec_m))
    cap = C.lathe("Cap", [(0.0, 0.112), (0.035, 0.112), (0.04, 0.100), (0.04, 0.085)], 64, chrome)
    parts.append(cap)
    # thin flat crystal: a single surface rendered as thin-walled glass, so it reflects
    # without lens distortion of the dial
    crystal = C.lathe("Crystal", [(0.0, 0.112), (R * 0.9, 0.112)], 128, crystal_m)
    crystal_m.node_tree.nodes["Principled BSDF"].inputs["Thin Wall"].default_value = True
    parts.append(crystal)
    # crown + bow (top, +Y in local dial plane before rotation)
    stem = C.lathe("Stem", [(0.0, 0.0), (0.05, 0.0), (0.05, 0.12), (0.0, 0.12)], 48, brushed)
    stem.rotation_euler = (math.radians(-90), 0, 0)
    stem.location = (0, R * 0.98, -0.03)
    crown = C.lathe("Crown", [(0.0, 0.0), (0.085, 0.0), (0.095, 0.015), (0.095, 0.085), (0.085, 0.1),
                              (0.0, 0.1)], 72, chrome, subsurf=1)
    crown.rotation_euler = (math.radians(-90), 0, 0)
    crown.location = (0, R * 0.98 + 0.11, -0.03)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.15, minor_radius=0.025, major_segments=96,
                                     minor_segments=24)
    bow = bpy.context.active_object
    bow.name = "Bow"
    bow.rotation_euler = (0, math.radians(90), 0)
    bow.location = (0, R * 0.98 + 0.33, -0.03)
    C.smooth(bow)
    bow.data.materials.append(chrome)
    parts += [stem, crown, bow]
    for ang in (-42, 42):
        a = math.radians(ang)
        pu = C.lathe(f"Pusher{ang}", [(0.0, 0.0), (0.04, 0.0), (0.04, 0.1), (0.055, 0.105),
                                       (0.055, 0.15), (0.0, 0.15)], 48, chrome, subsurf=1)
        pu.rotation_euler = (math.radians(-90), 0, -a)
        pu.location = (R * 0.97 * math.sin(a), R * 0.97 * math.cos(a), -0.03)
        parts.append(pu)

    root = bpy.data.objects.new("StopwatchRoot", None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    # dial plane local XY → world XZ facing -Y
    root.rotation_euler = (math.radians(90) - tilt, 0, rot_z)
    root.location = loc
    root.scale = (scale, scale, scale)
    return root


def glass_candles(rng, n=18, start=(-1.0, 1.2), end=(3.5, 7.5), base=0.0, height0=0.35, trend=0.09,
                  width=0.16, gap_ratio=1.0, name="Candle", body=(0.18, 0.5)):
    """A receding row of glass candlesticks climbing in a trend. Bullish ones are mint glass
    with a glowing core, a few bearish ones smoky glass."""
    up_glass = C.principled("CandleUp", "#7EF3AF", transmission=1.0, roughness=0.06, ior=1.45,
                            emission_hex=C.MINT_HEX, emission=0.35)
    dn_glass = C.principled("CandleDn", "#5B6A86", transmission=1.0, roughness=0.12, ior=1.45)
    core_up = C.emission("CoreUp", C.MINT_HEX, 5.0)
    wick_m = C.principled("Wick", "#9FB0C8", metallic=1.0, roughness=0.2)
    obs = []
    level = height0
    for i in range(n):
        t = i / max(1, n - 1)
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        up = rng.random() > 0.28
        body_h = rng.uniform(*body)
        lo = level if up else level - body_h * 0.6
        level = lo + body_h if up else lo
        level += trend
        hi = lo + body_h
        bpy.ops.mesh.primitive_cube_add(size=1)
        b = bpy.context.active_object
        b.name = f"{name}{i}"
        b.scale = (width, width, body_h)
        bpy.ops.object.transform_apply(scale=True)
        b.location = (x, y, base + lo + body_h / 2)
        C.bevel(b, 0.012, 3)
        b.data.materials.append(up_glass if up else dn_glass)
        obs.append(b)
        if up:
            bpy.ops.mesh.primitive_cube_add(size=1)
            c = bpy.context.active_object
            c.scale = (width * 0.18, width * 0.18, body_h * 0.8)
            c.location = b.location
            c.data.materials.append(core_up)
            obs.append(c)
        wl = rng.uniform(0.08, 0.22)
        bpy.ops.mesh.primitive_cylinder_add(radius=0.008, depth=body_h + 2 * wl, vertices=12)
        w = bpy.context.active_object
        w.location = (x, y, base + lo + body_h / 2)
        w.data.materials.append(wick_m)
        obs.append(w)
    return obs


# ---------------------------------------------------------------- level columns
LEVEL_MINT = "#2FE08A"  # every column is mint: red means loss, purple is off-brand


def _desat(hex_color: str, amount: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    grey = 0.3 * r + 0.59 * g + 0.11 * b
    r, g, b = (round(grey + (c - grey) * amount) for c in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


def _darken(hex_color: str, k: float) -> str:
    h = hex_color.lstrip("#")
    return "#" + "".join(f"{round(int(h[i:i + 2], 16) * k):02X}" for i in (0, 2, 4))


def crown(name="Crown", r=0.17, mat=None):
    """Small five-point gold crown: a band with spikes and ball tips."""
    mat = mat or C.gold("CrownGold", 0.18)
    parts = [C.lathe(name + "Band", [(r * 0.92, 0.0), (r, 0.0), (r * 1.04, 0.02), (r, 0.05), (r * 1.06, 0.07),
                                      (r * 0.98, 0.075), (r * 0.92, 0.07), (r * 0.92, 0.0)], 96, mat)]
    for i in range(5):
        a = math.tau * i / 5
        bpy.ops.mesh.primitive_cone_add(vertices=24, radius1=r * 0.32, radius2=0.0, depth=r * 1.0)
        sp = bpy.context.active_object
        sp.location = (r * 0.95 * math.cos(a), r * 0.95 * math.sin(a), 0.07 + r * 0.5)
        sp.rotation_euler = (0.18 * -math.sin(a), 0.18 * math.cos(a), 0)
        C.smooth(sp)
        sp.data.materials.append(mat)
        bpy.ops.mesh.primitive_uv_sphere_add(radius=r * 0.13, segments=24, ring_count=12)
        b = bpy.context.active_object
        b.location = (r * 1.04 * math.cos(a), r * 1.04 * math.sin(a), 0.07 + r * 1.02)
        C.smooth(b)
        b.data.materials.append(mat)
        parts += [sp, b]
    gem = C.gem(name + "Gem", r * 0.22, C.mint_glass(name + "GemM", 0.4, "#3FE39A"))
    gem.rotation_euler = (math.radians(90), 0, 0)
    gem.location = (0, -r * 1.02, 0.035)
    parts.append(gem)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root


def level_columns(active: int, heights=(0.75, 1.05, 1.4, 1.8, 2.25), width=0.42, gap=0.16):
    """Five glass columns, each with a glowing inner core in its level colour, on chrome
    washers. Column ``active`` (1-based) burns bright and wears a crown; the others are
    dimmed and desaturated. Returns (root, [column centres in local X], top of active)."""
    chrome = C.chrome("WasherChrome", 0.08)
    glass_m = C.principled("ColGlass", "#FFFFFF", transmission=1.0, roughness=0.03, ior=1.45)
    parts, xs = [], []
    for i, h in enumerate(heights):
        lvl = i + 1
        on = lvl == active
        passed = lvl < active
        col = LEVEL_MINT
        x = i * (width + gap)
        xs.append(x)
        # chrome washer
        bpy.ops.mesh.primitive_cube_add(size=1)
        w = bpy.context.active_object
        w.scale = (width + 0.08, width + 0.08, 0.045)
        bpy.ops.object.transform_apply(scale=True)
        w.location = (x, 0, 0.0225)
        C.bevel(w, 0.012, 4)
        w.data.materials.append(chrome)
        # glass shell
        bpy.ops.mesh.primitive_cube_add(size=1)
        g = bpy.context.active_object
        g.scale = (width, width, h)
        bpy.ops.object.transform_apply(scale=True)
        g.location = (x, 0, 0.045 + h / 2)
        C.bevel(g, 0.035, 6)
        C.smooth(g, 30)
        g.data.materials.append(glass_m)
        # glowing core (a light "liquid" filling most of the column)
        fill = h * (0.86 if (on or passed) else 0.55)
        bpy.ops.mesh.primitive_cube_add(size=1)
        c = bpy.context.active_object
        c.scale = (width * 0.78, width * 0.78, fill)
        bpy.ops.object.transform_apply(scale=True)
        c.location = (x, 0, 0.045 + 0.03 + fill / 2)
        C.bevel(c, 0.025, 4)
        if on:
            cm = C.emission(f"Core{lvl}", col, 1.25)
        elif passed:
            cm = C.principled(f"Core{lvl}", _darken(col, 0.55), roughness=0.3, transmission=0.3,
                              emission_hex=col, emission=0.35)
        else:
            cm = C.principled(f"Core{lvl}", "#1A2130", roughness=0.35, transmission=0.3)
        c.data.materials.append(cm)
        parts += [w, g, c]
        if on:
            cr = crown()
            cr.location = (x, 0, 0.045 + h + 0.03)
            parts.append(cr)
    root = bpy.data.objects.new("Columns", None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root, xs, 0.045 + heights[active - 1]


# ---------------------------------------------------------------- brand mark
def brand_mark(size=1.0, glass_hex="#A3F0C4", glow=0.6, band_hex="#06170F", name="Mark"):
    """The recorder-box mark in 3D: a chunky rounded mint-glass cube with a glowing core,
    wrapped by two dark bands at 30–40 % and 60–70 % of its height (the CSS mark's stripes)."""
    s = size
    bpy.ops.mesh.primitive_cube_add(size=1)
    box = bpy.context.active_object
    box.name = name + "Box"
    box.scale = (s, s * 0.62, s)
    bpy.ops.object.transform_apply(scale=True)
    C.bevel(box, s * 0.22, 8)
    C.smooth(box, 30)
    box.data.materials.append(C.principled(name + "Glass", glass_hex, transmission=1.0, roughness=0.05,
                                           ior=1.5, emission_hex=C.MINT_HEX, emission=glow * 0.4))
    bpy.ops.mesh.primitive_cube_add(size=1)
    core = bpy.context.active_object
    core.scale = (s * 0.62, s * 0.3, s * 0.62)
    bpy.ops.object.transform_apply(scale=True)
    C.bevel(core, s * 0.12, 6)
    core.data.materials.append(C.emission(name + "Core", C.MINT_HEX, 2.5 * glow))
    parts = [box, core]
    band_m = C.principled(name + "Band", band_hex, roughness=0.55, specular=0.25)
    C.apply_mods(box)
    for z0 in (0.30, 0.60):
        # band = slightly inflated copy of the rounded box, intersected with a thin slab,
        # so it hugs the box's rounded corners like reflective tape
        b = box.copy()
        b.data = box.data.copy()
        b.data.materials.clear()
        bpy.context.collection.objects.link(b)
        b.scale = (1.025, 1.04, 1.0)
        bpy.ops.mesh.primitive_cube_add(size=1)
        slab = bpy.context.active_object
        slab.scale = (s * 3, s * 3, s * 0.1)
        slab.location = (0, 0, s * (z0 + 0.05 - 0.5))
        bo = b.modifiers.new("Cut", "BOOLEAN")
        bo.operation = "INTERSECT"
        bo.object = slab
        C.apply_mods(b)
        bpy.data.objects.remove(slab)
        b.data.materials.clear()  # the boolean leaves an empty slot that would render white
        b.data.materials.append(band_m)
        for poly in b.data.polygons:
            poly.material_index = 0
        parts.append(b)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root


def holo_platform(radius=1.2, rings=4, name="Platform"):
    """Dark chrome pedestal disk with glowing concentric mint rings and a soft light beam."""
    parts = [C.lathe(name + "Base", [(0.0, 0.0), (radius, 0.0), (radius * 1.02, 0.03), (radius, 0.09),
                                     (radius * 0.97, 0.1), (0.0, 0.1)], 160,
                     C.principled(name + "Metal", "#1B2230", metallic=1.0, roughness=0.18), subsurf=1)]
    ring_m = C.emission(name + "Ring", C.MINT_HEX, 3.0)
    for i in range(rings):
        r = radius * (0.32 + 0.2 * i)
        bpy.ops.mesh.primitive_torus_add(major_radius=r, minor_radius=0.008 + 0.003 * (rings - i),
                                         major_segments=192, minor_segments=12)
        t = bpy.context.active_object
        t.location = (0, 0, 0.105)
        t.data.materials.append(ring_m)
        parts.append(t)
    # floor rings beyond the pedestal, fainter
    faint = C.emission(name + "RingFaint", C.MINT_HEX, 0.9)
    for r in (radius * 1.35, radius * 1.75):
        bpy.ops.mesh.primitive_torus_add(major_radius=r, minor_radius=0.006, major_segments=192, minor_segments=8)
        t = bpy.context.active_object
        t.location = (0, 0, 0.006)
        t.data.materials.append(faint)
        parts.append(t)
    # beam: open cone, emission fading with height, transparent elsewhere
    bpy.ops.mesh.primitive_cone_add(vertices=96, radius1=radius * 0.55, radius2=radius * 0.85, depth=1.8,
                                    end_fill_type="NOTHING")
    beam = bpy.context.active_object
    beam.location = (0, 0, 0.1 + 0.9)
    m = bpy.data.materials.new(name + "Beam")
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    inv = nt.nodes.new("ShaderNodeMath")
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    pw = nt.nodes.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 2.2
    mul = nt.nodes.new("ShaderNodeMath")
    mul.operation = "MULTIPLY"
    mul.inputs[1].default_value = 0.11
    em = nt.nodes.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = C.hex_lin(C.MINT_HEX)
    em.inputs["Strength"].default_value = 1.6
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    L = nt.links.new
    L(tc.outputs["Generated"], sep.inputs[0])
    L(sep.outputs["Z"], inv.inputs[1])
    L(inv.outputs[0], pw.inputs[0])
    L(pw.outputs[0], mul.inputs[0])
    L(mul.outputs[0], mix.inputs[0])
    L(tr.outputs[0], mix.inputs[1])
    L(em.outputs[0], mix.inputs[2])
    L(mix.outputs[0], out.inputs[0])
    beam.data.materials.append(m)
    beam.visible_shadow = False
    parts.append(beam)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root


# ---------------------------------------------------------------- bull & bear (low-poly busts)
def _meta_head(name, parts, influence=1.7, resolution=0.05, decimate=0.1, mat=None):
    """Build a head from metaball ellipsoids, convert it to a mesh and facet it into a
    low-poly sculpture. ``parts`` is a list of (centre, half-extents)."""
    mb = bpy.data.metaballs.new(name)
    mb.resolution = resolution
    mb.render_resolution = resolution
    mb.threshold = 0.5
    for loc, ext in parts:
        # an ellipsoid element's size_* scale its radius, so radius carries the largest
        # half-extent and the sizes carry the proportions
        m = max(ext)
        el = mb.elements.new(type="ELLIPSOID")
        el.co = loc
        el.radius = m * influence
        el.size_x, el.size_y, el.size_z = (e / m for e in ext)
    ob = bpy.data.objects.new(name, mb)
    bpy.context.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    for o in bpy.context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    bpy.ops.object.convert(target="MESH")
    me_ob = bpy.context.active_object
    me_ob.name = name
    d = me_ob.modifiers.new("Facet", "DECIMATE")
    d.ratio = decimate
    C.apply_mods(me_ob)
    for p in me_ob.data.polygons:
        p.use_smooth = False
    if mat:
        me_ob.data.materials.append(mat)
    return me_ob


def bull_head(mat, horn_mat=None):
    """Low-poly bull bust facing +X: heavy skull, broad muzzle, thick neck, curving horns."""
    head = _meta_head("BullHead", [
        ((0.0, 0, 0.0), (0.36, 0.36, 0.28)),        # skull
        ((0.05, 0, 0.2), (0.24, 0.4, 0.12)),        # brow
        ((0.48, 0, -0.24), (0.28, 0.22, 0.2)),      # muzzle
        ((0.72, 0, -0.32), (0.1, 0.2, 0.15)),       # nose pad
        ((0.36, 0, -0.42), (0.24, 0.16, 0.08)),     # jaw
        ((-0.45, 0, -0.38), (0.36, 0.36, 0.4)),     # neck
        ((-0.95, 0, -0.95), (0.5, 0.56, 0.48)),     # shoulders
        ((-0.95, 0, -0.35), (0.3, 0.3, 0.2)),       # hump
        ((-0.08, 0.44, 0.1), (0.16, 0.08, 0.05)),   # ears
        ((-0.08, -0.44, 0.1), (0.16, 0.08, 0.05)),
    ], mat=mat)
    horns = []
    for side in (1, -1):
        pts = [(0.02, side * 0.28, 0.24), (0.0, side * 0.62, 0.30), (0.12, side * 0.86, 0.55),
               (0.38, side * 0.84, 0.86)]
        horns.append(tube_taper(f"Horn{side}", pts, 0.09, 0.012, horn_mat or mat))
    root = bpy.data.objects.new("Bull", None)
    bpy.context.collection.objects.link(root)
    for o in (head, *horns):
        o.parent = root
    return root


def bear_head(mat):
    """Low-poly bear bust facing -X: round skull, short snout, round ears, heavy shoulders."""
    head = _meta_head("BearHead", [
        ((0.0, 0, 0.0), (0.36, 0.36, 0.32)),        # skull
        ((-0.05, 0, -0.14), (0.3, 0.42, 0.2)),      # cheeks
        ((-0.46, 0, -0.14), (0.22, 0.17, 0.14)),    # snout
        ((-0.66, 0, -0.08), (0.06, 0.1, 0.06)),     # nose
        ((0.05, 0.34, 0.36), (0.08, 0.1, 0.1)),     # ears
        ((0.05, -0.34, 0.36), (0.08, 0.1, 0.1)),
        ((0.45, 0, -0.48), (0.42, 0.46, 0.42)),     # neck
        ((0.95, 0, -1.0), (0.56, 0.64, 0.48)),      # shoulders
    ], mat=mat)
    root = bpy.data.objects.new("Bear", None)
    bpy.context.collection.objects.link(root)
    head.parent = root
    return root


def tube_taper(name, points, r0, r1, mat=None):
    """Bezier tube whose radius tapers from r0 to r1 (horns)."""
    ob = C.tube_curve(name, points, 1.0, mat, resolution=24)
    sp = ob.data.splines[0]
    n = len(sp.bezier_points)
    for i, bp in enumerate(sp.bezier_points):
        bp.radius = r0 + (r1 - r0) * (i / (n - 1))
    return ob


# ---------------------------------------------------------------- mascot "Штурман"
def mascot(pose: str = "wave"):
    """The navigator mascot: a chunky graphite robot with a big rounded head, a dark glass
    visor with mint eyes, a navigator cap with a mint band, mitt hands and short boots.
    Built facing -Y (camera); the scene turns it toward the speech bubble.
    Poses: wave (right hand up), point (right arm out to the side), cheer (both arms up,
    happy squint)."""
    shell = C.principled("MascotShell", "#2E3546", roughness=0.32, coat=0.8, coat_rough=0.06)
    trim = C.principled("MascotTrim", "#C8CCD2", metallic=1.0, roughness=0.18)
    visor_m = C.principled("MascotVisor", "#05070B", roughness=0.05, coat=1.0, coat_rough=0.0, specular=0.8)
    eye_m = C.emission("MascotEye", C.MINT_HEX, 6.0)
    cap_m = C.principled("MascotCap", "#161B26", roughness=0.4)
    band_m = C.emission("MascotCapBand", C.MINT_HEX, 2.5)
    mitt_m = C.principled("MascotMitt", "#E9EEF3", roughness=0.35, coat=0.4)
    parts = []

    def rbox(name, size, loc, bevel, mat, rot=(0, 0, 0)):
        bpy.ops.mesh.primitive_cube_add(size=1)
        o = bpy.context.active_object
        o.name = name
        o.scale = size
        bpy.ops.object.transform_apply(scale=True)
        C.bevel(o, bevel, 8)
        C.apply_mods(o)
        C.smooth(o, 30)
        o.location = loc
        o.rotation_euler = rot
        o.data.materials.append(mat)
        parts.append(o)
        return o

    def ball(name, r, loc, mat, scale=(1, 1, 1)):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=r, segments=48, ring_count=24, location=loc)
        o = bpy.context.active_object
        o.name = name
        o.scale = scale
        C.smooth(o)
        o.data.materials.append(mat)
        parts.append(o)
        return o

    # body + head
    rbox("Body", (0.62, 0.48, 0.5), (0, 0, 0.5), 0.2, shell)
    rbox("Belt", (0.64, 0.5, 0.06), (0, 0, 0.42), 0.03, trim)
    rbox("Head", (1.0, 0.82, 0.78), (0, 0, 1.22), 0.3, shell)
    rbox("Visor", (0.82, 0.08, 0.5), (0, -0.39, 1.2), 0.16, visor_m)
    happy = pose == "cheer"
    for sx in (-0.2, 0.2):
        e = ball(f"Eye{sx}", 0.075, (sx, -0.44, 1.22 if not happy else 1.25), eye_m,
                 (1.0, 0.4, 1.45 if not happy else 0.38))
    # navigator cap: crown, mint band, visor brim
    crown = C.lathe("CapCrown", [(0.0, 0.0), (0.42, 0.0), (0.44, 0.04), (0.42, 0.2), (0.36, 0.26),
                                 (0.0, 0.27)], 96, cap_m, subsurf=1)
    crown.location = (0, 0.02, 1.58)
    crown.scale = (1.1, 0.95, 1.0)
    parts.append(crown)
    bandr = C.lathe("CapBand", [(0.445, 0.0), (0.455, 0.0), (0.455, 0.06), (0.445, 0.06)], 96, band_m)
    bandr.location = (0, 0.02, 1.59)
    bandr.scale = (1.1, 0.95, 1.0)
    parts.append(bandr)
    brim = rbox("Brim", (0.62, 0.3, 0.035), (0, -0.46, 1.6), 0.015, cap_m, rot=(math.radians(-12), 0, 0))
    # antenna
    ant = C.lathe("Antenna", [(0.0, 0.0), (0.018, 0.0), (0.018, 0.22), (0.0, 0.22)], 24, trim)
    ant.location = (0.28, 0.05, 1.8)
    parts.append(ant)
    ball("AntennaTip", 0.045, (0.28, 0.05, 2.04), eye_m)

    # arms: shoulder → elbow → hand, as tubes; hands are mitts
    def arm(side, hand_pos, elbow):
        sh = (side * 0.36, 0.0, 0.66)
        t = C.tube_curve(f"Arm{side}", [sh, elbow, hand_pos], 0.065, trim)
        parts.append(t)
        ball(f"Mitt{side}", 0.13, hand_pos, mitt_m, (1.0, 0.85, 1.0))

    if pose == "wave":
        arm(1, (0.78, -0.05, 1.28), (0.66, -0.02, 0.82))
        arm(-1, (-0.52, -0.05, 0.3), (-0.5, 0.0, 0.5))
    elif pose == "point":
        arm(1, (0.98, -0.12, 0.78), (0.66, -0.05, 0.72))
        arm(-1, (-0.52, -0.05, 0.3), (-0.5, 0.0, 0.5))
    else:  # cheer
        arm(1, (0.66, -0.05, 1.38), (0.66, 0.0, 0.88))
        arm(-1, (-0.66, -0.05, 1.38), (-0.66, 0.0, 0.88))
    # legs + boots
    for sx in (-0.17, 0.17):
        leg = C.lathe(f"Leg{sx}", [(0.0, 0.0), (0.06, 0.0), (0.06, 0.2), (0.0, 0.2)], 32, trim)
        leg.location = (sx, 0, 0.1)
        parts.append(leg)
        rbox(f"Boot{sx}", (0.2, 0.3, 0.12), (sx, -0.04, 0.06), 0.05, cap_m)

    root = bpy.data.objects.new("Mascot", None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root


# ---------------------------------------------------------------- onboarding props
def phone(mat_body=None, screen_bars=True, name="Phone"):
    """Slim phone slab standing upright, dark glass screen with a few glowing mint candles."""
    body = mat_body or C.principled(name + "Body", "#1A2030", metallic=0.7, roughness=0.22, coat=0.6)
    bpy.ops.mesh.primitive_cube_add(size=1)
    b = bpy.context.active_object
    b.scale = (0.78, 0.08, 1.6)
    bpy.ops.object.transform_apply(scale=True)
    C.bevel(b, 0.1, 8)
    C.apply_mods(b)
    C.smooth(b, 30)
    b.location = (0, 0, 0.8)
    b.data.materials.append(body)
    bpy.ops.mesh.primitive_cube_add(size=1)
    sc = bpy.context.active_object
    sc.scale = (0.7, 0.01, 1.48)
    bpy.ops.object.transform_apply(scale=True)
    C.bevel(sc, 0.07, 6)
    sc.location = (0, -0.041, 0.8)
    sc.data.materials.append(C.principled(name + "Screen", "#05080C", roughness=0.45, specular=0.08))
    parts = [b, sc]
    if screen_bars:
        up = C.emission(name + "Up", "#2FE08A", 2.2)
        dn = C.emission(name + "Dn", "#5B6A86", 1.2)
        level = 0.35
        rng = C.scatter_rng(7)
        for i in range(9):
            x = -0.27 + i * 0.068
            hgt = rng.uniform(0.08, 0.22)
            upc = rng.random() > 0.3
            z = level + (hgt / 2 if upc else -hgt / 2)
            level += 0.07 if upc else -0.03
            bpy.ops.mesh.primitive_cube_add(size=1)
            c = bpy.context.active_object
            c.scale = (0.04, 0.004, hgt)
            c.location = (x, -0.049, z + 0.25)
            c.data.materials.append(up if upc else dn)
            parts.append(c)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in parts:
        o.parent = root
    return root


def shield(name="Shield", mat=None):
    """Heater shield in mint glass with a chrome rim, standing upright facing -Y."""
    pts = [(0, 1.0), (0.42, 0.92), (0.7, 0.8), (0.68, 0.35), (0.52, -0.1), (0.25, -0.42), (0, -0.6)]
    outline = pts + [(-x, y) for x, y in reversed(pts[1:-1])]
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "2D"
    cu.fill_mode = "BOTH"
    cu.extrude = 0.07
    cu.bevel_depth = 0.04
    cu.bevel_resolution = 6
    sp = cu.splines.new("BEZIER")
    sp.bezier_points.add(len(outline) - 1)
    for bp, (x, y) in zip(sp.bezier_points, outline):
        bp.co = (x, y, 0)
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    sp.bezier_points[0].handle_left_type = sp.bezier_points[0].handle_right_type = "VECTOR"
    sp.bezier_points[len(pts) - 1].handle_left_type = sp.bezier_points[len(pts) - 1].handle_right_type = "VECTOR"
    sp.use_cyclic_u = True
    ob = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(ob)
    ob.rotation_euler = (math.radians(90), 0, 0)
    ob.data.materials.append(mat or C.mint_glass(name + "Glass", 0.12))
    rim = ob.copy()
    rim.data = cu.copy()
    rim.data.fill_mode = "NONE"
    rim.data.extrude = 0.0
    rim.data.bevel_depth = 0.05
    rim.data.materials.clear()
    rim.data.materials.append(C.chrome(name + "Rim"))
    bpy.context.collection.objects.link(rim)
    root = bpy.data.objects.new(name + "Root", None)
    bpy.context.collection.objects.link(root)
    ob.parent = rim.parent = root
    return root


def padlock(name="Lock"):
    """Chrome padlock with a glowing mint keyhole, facing -Y."""
    chrome = C.chrome(name + "Chrome", 0.1)
    bpy.ops.mesh.primitive_cube_add(size=1)
    b = bpy.context.active_object
    b.scale = (1.0, 0.42, 0.8)
    bpy.ops.object.transform_apply(scale=True)
    C.bevel(b, 0.12, 8)
    C.apply_mods(b)
    C.smooth(b, 30)
    b.location = (0, 0, 0.4)
    b.data.materials.append(chrome)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.32, minor_radius=0.07, major_segments=96, minor_segments=24)
    sh = bpy.context.active_object
    sh.rotation_euler = (math.radians(90), 0, 0)
    sh.location = (0, 0, 0.82)
    C.smooth(sh)
    sh.data.materials.append(chrome)
    # cut the lower half of the shackle into the body: hide by scaling into body is enough
    hole = C.emission(name + "Hole", C.MINT_HEX, 5.0)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.07, depth=0.05, vertices=48)
    h1 = bpy.context.active_object
    h1.rotation_euler = (math.radians(90), 0, 0)
    h1.location = (0, -0.21, 0.48)
    h1.data.materials.append(hole)
    bpy.ops.mesh.primitive_cube_add(size=1)
    h2 = bpy.context.active_object
    h2.scale = (0.05, 0.05, 0.18)
    h2.location = (0, -0.21, 0.36)
    h2.data.materials.append(hole)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in (b, sh, h1, h2):
        o.parent = root
    return root


def magnifier(name="Loupe"):
    """Chrome magnifying glass, lens facing -Y, handle down-right."""
    chrome = C.chrome(name + "Chrome", 0.08)
    bpy.ops.mesh.primitive_torus_add(major_radius=0.5, minor_radius=0.06, major_segments=128, minor_segments=24)
    ring = bpy.context.active_object
    ring.rotation_euler = (math.radians(90), 0, 0)
    C.smooth(ring)
    ring.data.materials.append(chrome)
    lens = C.lathe(name + "Lens", [(0.0, 0.03), (0.5, 0.0), (0.0, -0.03)], 96, C.glass(name + "Glass", "#F2FFF9", 0.0, 1.5))
    lens.rotation_euler = (math.radians(90), 0, 0)
    handle = C.lathe(name + "Handle", [(0.0, 0.0), (0.07, 0.0), (0.075, 0.6), (0.06, 0.62), (0.0, 0.62)], 48,
                     C.principled(name + "Grip", "#151A24", roughness=0.4), subsurf=1)
    handle.rotation_euler = (0, math.radians(140), 0)
    handle.location = (0.38, 0, -0.38)
    root = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(root)
    for o in (ring, lens, handle):
        o.parent = root
    return root
