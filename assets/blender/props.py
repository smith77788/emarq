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


def trophy(loc=(0, 0, 0), scale=1.0, mat=None, plinth=True):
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
    g = C.gem("TrophyGem", 0.075, C.mint_glass("TrophyGemMat", 0.3, "#3FE39A"))
    g.rotation_euler = (math.radians(90), 0, 0)
    g.location = (0, -0.455, 1.12)
    parts.append(g)
    if plinth:
        bpy.ops.mesh.primitive_cube_add(size=1)
        p = bpy.context.active_object
        p.name = "Plinth"
        p.scale = (0.62, 0.62, 0.17)
        bpy.ops.object.transform_apply(scale=True)
        p.location = (0, 0, -0.085)
        C.bevel(p, 0.02, 4)
        p.data.materials.append(C.principled("PlinthMat", "#121725", roughness=0.18, coat=1.0,
                                             coat_rough=0.04, specular=0.6))
        # thin mint inlay line around the plinth
        bpy.ops.mesh.primitive_cube_add(size=1)
        s = bpy.context.active_object
        s.name = "PlinthLine"
        s.scale = (0.625, 0.625, 0.008)
        bpy.ops.object.transform_apply(scale=True)
        s.location = (0, 0, -0.12)
        s.data.materials.append(C.emission("PlinthLineMat", C.MINT_HEX, 4.0))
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
                  width=0.16, gap_ratio=1.0, name="Candle"):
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
        body = rng.uniform(0.18, 0.5)
        lo = level if up else level - body * 0.6
        level = lo + body if up else lo
        level += trend
        hi = lo + body
        bpy.ops.mesh.primitive_cube_add(size=1)
        b = bpy.context.active_object
        b.name = f"{name}{i}"
        b.scale = (width, width, body)
        bpy.ops.object.transform_apply(scale=True)
        b.location = (x, y, base + lo + body / 2)
        C.bevel(b, 0.012, 3)
        b.data.materials.append(up_glass if up else dn_glass)
        obs.append(b)
        if up:
            bpy.ops.mesh.primitive_cube_add(size=1)
            c = bpy.context.active_object
            c.scale = (width * 0.18, width * 0.18, body * 0.8)
            c.location = b.location
            c.data.materials.append(core_up)
            obs.append(c)
        wl = rng.uniform(0.08, 0.22)
        bpy.ops.mesh.primitive_cylinder_add(radius=0.008, depth=body + 2 * wl, vertices=12)
        w = bpy.context.active_object
        w.location = (x, y, base + lo + body / 2)
        w.data.materials.append(wick_m)
        obs.append(w)
    return obs
