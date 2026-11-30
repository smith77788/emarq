"""Mascot «Штурман» (DESIGN-SPEC 12.2 №3): three poses, transparent PNG 360×360.

The character looks right, toward the speech bubble; 8 % margins; the contact shadow is
baked in through a shadow-catcher floor. Rendered 1080² and downscaled for clean edges.
``python render.py mascot_wave`` / ``mascot_point`` / ``mascot_cheer``.
"""
import math

import bpy
from PIL import Image

import common as C
import props as P

S = 1080


def _finish(im):
    return im.convert("RGBA").resize((360, 360), Image.LANCZOS)


def make(pose: str):
    outputs = {f"webapp/static/img/mascot-{pose}.png": _finish}

    def build(preview: bool) -> None:
        s = 2 if preview else 1
        sc = C.reset(S // s, S // s, samples=48 if preview else 256, transparent=True)
        sc.render.image_settings.color_mode = "RGBA"
        C.studio_world("#4A5A78", 0.7)
        bpy.ops.mesh.primitive_circle_add(vertices=64, radius=0.9, fill_type="NGON")
        catcher = bpy.context.active_object
        catcher.is_shadow_catcher = True
        m = P.mascot(pose)
        m.rotation_euler = (0, 0, math.radians(32))  # turned to look right
        C.camera((0, -6.4, 1.5), (0.05, 0, 1.05), 85.0)
        C.light_rig(center=(0, 0, 1.0), key=420, rim=520)
        C.studio_world("#4A5A78", 0.7)
        C.area_light("FrontCard", (0.5, -6.0, 3.0), (0, 0, 1.1), "#EAF2FF", 650, 3.0, 1.4)
        C.area_light("Top", (0, 0, 5.0), (0, 0, 0), "#FFFFFF", 300, 2.0)

    return outputs, build
