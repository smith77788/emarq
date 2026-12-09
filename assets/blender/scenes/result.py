"""PROFIT / LOSS card heroes (DESIGN-SPEC 12.2 №21–22, §10 B3).

The card places this raster in its right 55 % × top 520 px and dissolves it left and
down; the amount sits right-aligned around y 300–430. So the trophy stands in the upper
right of the frame and the lower half stays dark under the numbers.
PROFIT: gold trophy, a few coins, mint key. LOSS: same staging, obsidian trophy, cold
light only, no mint, no particles.
"""
import common as C
import post
import props as P

W, H = 1408, 1040


def make(kind: str):
    loss = kind == "loss"
    out = f"assets/cards/{'loss' if loss else 'profit'}-hero.jpg"
    outputs = {out: lambda im: post.card(im, left=(0.0, 0.35), top=(0.0, 0.04), bottom=(0.0, 0.55),
                                         bloom_amount=0.35 if loss else 0.5)}

    def build(preview: bool) -> None:
        s = 2 if preview else 1
        sc = C.reset(W // s, H // s, samples=48 if preview else 256, transparent=True)
        C.studio_world("#33405A" if loss else "#3A4A66", 0.6)
        rng = C.scatter_rng(21 if not loss else 22)
        fl = C.floor()
        mat = C.obsidian("TrophyObsidian") if loss else C.gold("TrophyGold", 0.14)
        if loss:
            mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.18
            mat.node_tree.nodes["Principled BSDF"].inputs["Metallic"].default_value = 0.6
        P.trophy(mat=mat, gem_mat=C.glass("SmokeGem", "#5B6A86") if loss else None,
                 inlay_hex="#9DB7FF" if loss else None)
        # trophy ~0.47 of frame height, base at y 0.54, axis at x 0.66
        C.frame_camera(1.585, 0.47, 0.54, 0.66, focus=(0, -0.3, 0.8), fstop=2.4)
        if loss:
            C.light_rig(center=(0, 0, 0.8), key=420, rim=420, key_hex="#9DB7FF", fill=30)
            C.unlink_light(["Rim"], [fl])
        else:
            C.light_rig(center=(0, 0, 0.8), key=420, rim=320)
            C.unlink_light(["Rim"], [fl])
            C.area_light("Warm", (0, -0.3, 3.2), (0, 0, 1.0), "#FFD27A", 750, 1.8, shape="DISK")
            P.glow_backdrop((0.3, 10.0, 1.4), 15.0, "#17604A", strength=0.25, falloff=1.4)
            C.mint_particles(rng, 30, (-2.0, 3.0, 0.3), (3.5, 12.0, 3.4), 5.0)
        # big soft card behind the camera: something bright for the metal to mirror
        C.area_light("FrontCard", (0.6, -7.0, 2.6), (0, 0, 1.0), "#FFF1D6" if not loss else "#C9D6EE",
                     1100 if not loss else 700, 4.0, 1.6)
        C.unlink_light(["FrontCard"], [fl])
        coin_m = C.principled("DullCoin", "#3A4150", metallic=1.0, roughness=0.35) if loss else P.coin_material()
        P.coin_pile((0.05, 0.05), 0.95, 16, coin_m, rng)
        P.coin_stack((0.72, -0.3), 6, coin_m, rng, name="StackA")
        P.coin_stack((-0.7, -0.2), 4, coin_m, rng, name="StackB")

    return outputs, build
