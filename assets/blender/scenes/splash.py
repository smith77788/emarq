"""Bot avatar and Mini App splash (DESIGN-SPEC 12.2 №26): the 3D mark, centred, on #0B0E13."""
import math

import common as C
import post
import props as P
from PIL import Image

W = H = 1024
BG = "#0B0E13"


def _finish(im):
    return post.card(im, BG, left=None, top=(0.0, 0.05), bottom=(0.0, 0.10), bloom_amount=0.5)


OUTPUTS = {
    "webapp/static/img/splash.webp": _finish,
    "assets/cards/bot-avatar.png": lambda im: _finish(im).resize((512, 512), Image.LANCZOS),
}


def build(preview: bool) -> None:
    s = 2 if preview else 1
    C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
    C.studio_world("#3A4A66", 0.5)
    fl = C.soft_floor(3.0, "#0B0E13", 0.2)
    mark = P.brand_mark(1.0, glow=0.8)
    mark.location = (0, 0, 0.95)
    mark.rotation_euler = (math.radians(6), 0, math.radians(-28))
    C.camera((0, -5.6, 1.5), (0, 0, 0.9), 85.0, dof_target=(0, 0, 0.95), fstop=5.6)
    C.light_rig(center=(0, 0, 0.95), key=420, rim=460)
    C.unlink_light(["Rim"], [fl])
    C.area_light("FrontCard", (0.8, -6.0, 3.0), (0, 0, 1.0), "#E8F4FF", 500, 3.0, 1.2)
    C.unlink_light(["FrontCard"], [fl])
    P.glow_backdrop((0, 6.0, 1.2), 10.0, "#1E5A48", strength=0.3, falloff=1.4)
