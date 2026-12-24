"""Shared Blender rig for every BinoDex App illustration.

One render setup, one camera language, one light rig and one material library,
so the whole set reads as a single series. Scenes import this module and only
add their props. Run scenes through ``assets/blender/render.py``.

Art direction (DESIGN-SPEC §12.1): photoreal 3D, dark reflective floor, deep
navy background ``#0B0E13``, mint key light ``#7EF3AF`` from one side, cold rim
light, gold strictly for money and rewards. No orange anywhere, no text.
"""
from __future__ import annotations

import math
import random

import bpy
import bmesh
from mathutils import Vector

BG_HEX = "#0B0E13"
MINT_HEX = "#7EF3AF"
MINT_SOFT_HEX = "#A3F0C4"
RIM_HEX = "#9DB7FF"
GOLD_HEX = "#F2C35B"


# ----------------------------------------------------------------- colour
def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_lin(h: str, a: float = 1.0) -> tuple[float, float, float, float]:
    h = h.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return (srgb_to_linear(r), srgb_to_linear(g), srgb_to_linear(b), a)


# ----------------------------------------------------------------- scene
def reset(width: int, height: int, samples: int = 192, transparent: bool = False) -> bpy.types.Scene:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device = "CPU"
    s.cycles.samples = samples
    s.cycles.use_adaptive_sampling = True
    s.cycles.adaptive_threshold = 0.02
    s.cycles.use_denoising = True
    s.cycles.denoiser = "OPENIMAGEDENOISE"
    s.cycles.max_bounces = 10
    s.cycles.glossy_bounces = 6
    s.cycles.transmission_bounces = 10
    s.cycles.caustics_reflective = False
    s.cycles.caustics_refractive = False
    s.cycles.blur_glossy = 1.0
    s.render.resolution_x = width
    s.render.resolution_y = height
    s.render.resolution_percentage = 100
    s.render.film_transparent = transparent
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
    s.render.image_settings.color_depth = "8"
    s.view_settings.view_transform = "AgX"
    s.view_settings.look = "AgX - Medium High Contrast"
    s.view_settings.exposure = 0.0
    world("#000000", 0.0)
    return s


def world(hex_color: str, strength: float = 1.0) -> None:
    w = bpy.data.worlds.new("World")
    bpy.context.scene.world = w
    w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = hex_lin(hex_color)
    bg.inputs["Strength"].default_value = strength


def studio_world(top_hex: str = "#3A4A66", strength: float = 0.35) -> None:
    """A dim sky-to-black dome that metal and glass can reflect. With a transparent film the
    camera never sees it; it only shows up in reflections and as soft ambient light."""
    w = bpy.context.scene.world
    nt = w.node_tree
    bg = nt.nodes["Background"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0, 0, 0, 1)
    ramp.color_ramp.elements[1].position = 0.8
    ramp.color_ramp.elements[1].color = hex_lin(top_hex)
    nt.links.new(tc.outputs["Generated"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], ramp.inputs[0])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = strength


def camera(loc, target, lens: float = 70.0, dof_target=None, fstop: float = 2.8,
           shift_x: float = 0.0, shift_y: float = 0.0) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens = lens
    cam_data.shift_x = shift_x
    cam_data.shift_y = shift_y
    cam = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam)
    cam.location = loc
    look_at(cam, target)
    if dof_target is not None:
        cam_data.dof.use_dof = True
        cam_data.dof.focus_distance = (Vector(loc) - Vector(dof_target)).length
        cam_data.dof.aperture_fstop = fstop
    bpy.context.scene.camera = cam
    return cam


def look_at(obj, target) -> None:
    d = Vector(target) - obj.location
    obj.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def area_light(name, loc, target, hex_color, power, size=2.0, size_y=None, spread=180, shape="RECTANGLE"):
    ld = bpy.data.lights.new(name, "AREA")
    ld.color = hex_lin(hex_color)[:3]
    ld.energy = power
    ld.shape = shape
    ld.size = size
    ld.size_y = size_y or size
    ld.spread = math.radians(spread)
    ob = bpy.data.objects.new(name, ld)
    bpy.context.collection.objects.link(ob)
    ob.location = loc
    look_at(ob, target)
    return ob


def light_rig(center=(0, 0, 0.8), dist: float = 3.0, key: float = 600, rim: float = 400,
              fill: float = 40, key_hex: str = MINT_HEX, rim_hex: str = RIM_HEX) -> None:
    """DESIGN-SPEC 12.3: mint key front-left 40°/30° up at 3 m, cold rim back-right 150°/20° up,
    faint neutral fill front-right. Camera looks along +Y, so "front" is -Y."""
    c = Vector(center)

    def at(az, el, d):
        az, el = math.radians(az), math.radians(el)
        # azimuth 0 = towards camera (-Y), positive = to the camera's left (-X)
        return c + Vector((-math.sin(az) * math.cos(el) * d, -math.cos(az) * math.cos(el) * d, math.sin(el) * d))

    # round softbox: its reflection in chrome and glass reads as a round highlight
    area_light("Key", at(40, 30, dist), c, key_hex, key, 2.0, 2.0, shape="DISK")
    r = area_light("Rim", at(-150, 40, dist), c, rim_hex, rim, 1.0, 3.0)
    r.data.spread = math.radians(60)  # keep it off the floor in front of the hero
    f = area_light("Fill", at(-40, 10, dist * 1.3), c, "#FFFFFF", fill, 3.0, 3.0)
    f.visible_glossy = False  # no hot spot of the fill on the reflective floor


def frame_camera(hero_height: float, frac_height: float, base_y: float, center_x: float,
                 lens: float = 85.0, fstop: float = 4.0, focus=(0, 0, 0)) -> bpy.types.Object:
    """Place an 85 mm camera on -Y looking along +Y so that a hero standing at the origin
    is ``frac_height`` of the frame tall, its base sits at ``base_y`` (0 = top) and its
    axis at ``center_x`` (0 = left). Uses lens shift, so verticals stay vertical."""
    s = bpy.context.scene
    aspect = s.render.resolution_x / s.render.resolution_y
    sensor = 36.0
    vfov_half = math.atan((sensor / aspect) / 2 / lens)
    frame_h = hero_height / frac_height
    dist = frame_h / 2 / math.tan(vfov_half)
    cam_z = (base_y - 0.5) * frame_h
    cam = camera((0, -dist, cam_z), (0, 0, cam_z), lens, dof_target=focus, fstop=fstop,
                 shift_x=-(center_x - 0.5))
    cam.data.sensor_width = sensor
    cam.data.sensor_fit = "HORIZONTAL"
    return cam


def mint_particles(rng, n=160, box_min=(-4, 1, 0.1), box_max=(4, 6, 3.5), strength=4.0,
                   size=(0.008, 0.024)) -> None:
    """Tiny mint emitters scattered behind the hero; depth of field turns them into bokeh."""
    m = emission("Particle", MINT_HEX, strength)
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=1)
    proto = bpy.context.active_object
    proto.data.materials.append(m)
    for i in range(n):
        o = proto.copy()
        bpy.context.collection.objects.link(o)
        r = rng.uniform(*size)
        o.scale = (r, r, r)
        o.location = tuple(rng.uniform(a, b) for a, b in zip(box_min, box_max))
        o.visible_shadow = False
    bpy.data.objects.remove(proto)


def unlink_light(light_names, receivers) -> None:
    """Light linking: the named lights neither light nor reflect in ``receivers`` (e.g. keep
    studio strips that the chrome needs out of the glossy floor)."""
    coll = bpy.data.collections.new("Excluded_" + "_".join(light_names))
    for o in receivers:
        coll.objects.link(o)
    for n in light_names:
        lo = bpy.data.objects[n]
        lo.light_linking.receiver_collection = coll
    for child in coll.collection_objects:
        child.light_linking.link_state = "EXCLUDE"


def floor(hex_color: str = "#07090C", roughness: float = 0.18, size: float = 400) -> bpy.types.Object:
    bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 0, 0))
    ob = bpy.context.active_object
    ob.name = "Floor"
    m = principled("FloorMat", hex_color, roughness=roughness, specular=0.5)
    ob.data.materials.append(m)
    return ob


def soft_floor(radius: float = 4.0, hex_color: str = "#242A3A", roughness: float = 0.25) -> bpy.types.Object:
    """A round reflective floor whose edge fades to fully transparent, so on a transparent
    film the UI background shows through beyond it and there is no horizon line."""
    bpy.ops.mesh.primitive_plane_add(size=radius * 2, location=(0, 0, 0))
    ob = bpy.context.active_object
    ob.name = "Floor"
    m = principled("SoftFloorMat", hex_color, roughness=roughness, specular=0.5)
    nt = m.node_tree
    p = nt.nodes["Principled BSDF"]
    out = nt.nodes["Material Output"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (2, 2, 2)
    mp.inputs["Location"].default_value = (-1, -1, 0)
    gr = nt.nodes.new("ShaderNodeTexGradient")
    gr.gradient_type = "SPHERICAL"
    pw = nt.nodes.new("ShaderNodeMath")
    pw.operation = "POWER"
    pw.inputs[1].default_value = 0.6
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
    nt.links.new(mp.outputs[0], gr.inputs[0])
    nt.links.new(gr.outputs["Fac"], pw.inputs[0])
    nt.links.new(pw.outputs[0], mix.inputs[0])
    nt.links.new(tr.outputs[0], mix.inputs[1])
    nt.links.new(p.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out.inputs["Surface"])
    ob.data.materials.append(m)
    return ob


# ----------------------------------------------------------------- materials
def principled(name, hex_color, *, metallic=0.0, roughness=0.4, specular=0.5, transmission=0.0,
               ior=1.45, emission_hex=None, emission=0.0, coat=0.0, coat_rough=0.03,
               alpha=1.0, anisotropic=0.0) -> bpy.types.Material:
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = hex_lin(hex_color)
    p.inputs["Metallic"].default_value = metallic
    p.inputs["Roughness"].default_value = roughness
    p.inputs["Specular IOR Level"].default_value = specular
    p.inputs["Transmission Weight"].default_value = transmission
    p.inputs["IOR"].default_value = ior
    p.inputs["Coat Weight"].default_value = coat
    p.inputs["Coat Roughness"].default_value = coat_rough
    p.inputs["Anisotropic"].default_value = anisotropic
    p.inputs["Alpha"].default_value = alpha
    if emission_hex:
        p.inputs["Emission Color"].default_value = hex_lin(emission_hex)
        p.inputs["Emission Strength"].default_value = emission
    return m


def emission(name, hex_color, strength=6.0) -> bpy.types.Material:
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    e = nt.nodes.new("ShaderNodeEmission")
    e.inputs["Color"].default_value = hex_lin(hex_color)
    e.inputs["Strength"].default_value = strength
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(e.outputs[0], out.inputs[0])
    return m


def gold(name="Gold", roughness=0.22):
    return principled(name, "#E1B95A", metallic=1.0, roughness=roughness, coat=0.3)


def chrome(name="Chrome", roughness=0.12):
    return principled(name, "#C8CCD2", metallic=1.0, roughness=roughness)


def obsidian(name="Obsidian"):
    return principled(name, "#0E1418", metallic=0.2, roughness=0.3)


def dark_plastic(name="DarkPlastic"):
    return principled(name, "#14191F", roughness=0.45)


def gunmetal(name="Gunmetal", roughness=0.28):
    return principled(name, "#2B3240", metallic=1.0, roughness=roughness)


def glass(name="Glass", tint="#E9FFF4", roughness=0.02, ior=1.45):
    return principled(name, tint, transmission=1.0, roughness=roughness, ior=ior, specular=0.5)


def mint_glass(name="MintGlass", glow=1.5, tint="#A3F0C4"):
    return principled(name, tint, transmission=1.0, roughness=0.0, ior=1.6,
                      emission_hex=MINT_HEX, emission=glow)


# ----------------------------------------------------------------- geometry
def smooth(ob, angle: float = 40.0) -> None:
    for poly in ob.data.polygons:
        poly.use_smooth = True
    try:
        ob.data.set_sharp_from_angle(angle=math.radians(angle))
    except AttributeError:
        pass


def lathe(name, profile, steps=160, mat=None, subsurf=0) -> bpy.types.Object:
    """Revolve a list of (radius, z) points around Z."""
    me = bpy.data.meshes.new(name)
    verts = [(r, 0.0, z) for r, z in profile]
    edges = [(i, i + 1) for i in range(len(verts) - 1)]
    me.from_pydata(verts, edges, [])
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    sc = ob.modifiers.new("Screw", "SCREW")
    sc.axis = "Z"
    sc.steps = steps
    sc.render_steps = steps
    sc.use_merge_vertices = True
    sc.use_normal_calculate = True
    if subsurf:
        ss = ob.modifiers.new("Sub", "SUBSURF")
        ss.levels = ss.render_levels = subsurf
    apply_mods(ob)
    smooth(ob, 50)
    if mat:
        ob.data.materials.append(mat)
    return ob


def apply_mods(ob) -> None:
    bpy.context.view_layer.objects.active = ob
    for o in bpy.context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    for md in list(ob.modifiers):
        bpy.ops.object.modifier_apply(modifier=md.name)


def bevel(ob, width=0.01, segments=4) -> None:
    b = ob.modifiers.new("Bevel", "BEVEL")
    b.width = width
    b.segments = segments
    b.limit_method = "ANGLE"


def coin(name, radius=0.16, thick=0.024, mat=None, rim=0.13, relief=0.006) -> bpy.types.Object:
    """A minted coin: bevelled disk with a raised rim and a recessed field."""
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=96,
                          radius1=radius, radius2=radius, depth=thick)
    caps = [f for f in bm.faces if abs(f.normal.z) > 0.9]
    res = bmesh.ops.inset_individual(bm, faces=caps, thickness=radius * rim, depth=0.0)
    res2 = bmesh.ops.inset_individual(bm, faces=caps, thickness=radius * 0.05, depth=-relief)
    res3 = bmesh.ops.inset_individual(bm, faces=caps, thickness=radius * 0.18, depth=relief * 0.8)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    b = ob.modifiers.new("Bevel", "BEVEL")
    b.width = 0.0025
    b.segments = 3
    b.limit_method = "ANGLE"
    smooth(ob, 35)
    if mat:
        ob.data.materials.append(mat)
    return ob


def gem(name, size=0.08, mat=None, seed=0) -> bpy.types.Object:
    """Faceted gem: a cut octahedral crystal with a table on top."""
    bm = bmesh.new()
    n = 8
    crown, girdle, table_h, pav = size * 0.55, size, size * 0.45, size * 1.1
    top = [bm.verts.new((crown * math.cos(2 * math.pi * i / n + math.pi / n),
                         crown * math.sin(2 * math.pi * i / n + math.pi / n), table_h)) for i in range(n)]
    mid = [bm.verts.new((girdle * math.cos(2 * math.pi * i / n), girdle * math.sin(2 * math.pi * i / n), 0))
           for i in range(n)]
    tip = bm.verts.new((0, 0, -pav))
    bm.faces.new(top)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((mid[i], mid[j], top[i]))
        bm.faces.new((top[i], mid[j], top[j]))
        bm.faces.new((mid[j], mid[i], tip))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    if mat:
        ob.data.materials.append(mat)
    return ob


def tube_curve(name, points, radius, mat=None, resolution=24, closed=False) -> bpy.types.Object:
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.bevel_depth = radius
    cu.bevel_resolution = 8
    cu.resolution_u = resolution
    cu.use_fill_caps = True
    sp = cu.splines.new("BEZIER")
    sp.bezier_points.add(len(points) - 1)
    for bp, p in zip(sp.bezier_points, points):
        bp.co = p
        bp.handle_left_type = bp.handle_right_type = "AUTO"
    sp.use_cyclic_u = closed
    ob = bpy.data.objects.new(name, cu)
    bpy.context.collection.objects.link(ob)
    if mat:
        ob.data.materials.append(mat)
    return ob


def scatter_rng(seed: int) -> random.Random:
    return random.Random(seed)


def render(path: str) -> None:
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
