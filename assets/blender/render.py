"""Render one illustration scene and post-process it.

    pip install bpy==5.3.0 pillow numpy      # Blender as a Python module (Py 3.13)
    python assets/blender/render.py trophy             # final quality
    python assets/blender/render.py trophy --preview   # half size, few samples

Each scene module in ``scenes/`` exposes ``OUTPUTS`` and ``build(preview)``;
``build`` returns a list of post-processing steps applied to the raw render.
"""
from __future__ import annotations

import argparse
import importlib
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scene")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--out", default=None, help="override output directory")
    args = ap.parse_args()

    from PIL import Image

    mod = importlib.import_module(f"scenes.{args.scene}")
    t = time.time()
    finish = mod.build(args.preview)
    raw = os.path.join(HERE, ".raw", f"{args.scene}{'-preview' if args.preview else ''}.png")
    os.makedirs(os.path.dirname(raw), exist_ok=True)
    import common
    common.render(raw)
    print(f"[render] {args.scene}: {time.time() - t:.0f}s")
    img = Image.open(raw)
    for rel, fn in mod.OUTPUTS.items():
        out = fn(img.copy())
        path = os.path.join(args.out or ROOT, rel)
        if args.preview:
            base, ext = os.path.splitext(path)
            path = base + ".preview" + ext
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if path.endswith(".webp"):
            out.save(path, "WEBP", quality=82, method=6)
        elif path.endswith(".jpg"):
            out.convert("RGB").save(path, "JPEG", quality=90, optimize=True, progressive=True, subsampling=0)
        else:
            out.save(path, optimize=True)
        print("[write]", os.path.relpath(path, ROOT), out.size)


if __name__ == "__main__":
    main()
