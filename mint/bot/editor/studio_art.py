"""Compose studio photography with readable Telegram cover typography."""

from io import BytesIO
from random import Random

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from bot.editor import banner_art, campaign_posts
from bot.editor.content_formats import wrap

WIDTH, HEIGHT = 1280, 720
BACKGROUNDS = ("#061512", "#081717", "#0b1c18", "#0e1c1c")
# The scene occupies the right of the source, with a blank extension on the left.
SUBJECT = (412, 0, WIDTH, HEIGHT)

# Each layout reserves independent areas for the logo, picture and text.
LAYOUTS = (
    ((80, 160, 575, 628), (626, 45, 1210, 675), "left"),
    ((90, 97, 1190, 255), (262, 252, 1018, 690), "center"),
    ((82, 485, 1198, 650), (354, 16, 1198, 482), "left"),
    ((705, 160, 1200, 628), (70, 45, 654, 675), "left"),
)


def _subject(source):
    picture = source.convert("RGB").crop(SUBJECT)
    highlights = picture.convert("L").point(lambda tone: 255 if tone >= 58 else 0)
    bounds = highlights.getbbox()
    if bounds is None:
        return picture
    x0, y0, x1, y1 = bounds
    # Keep surrounding dark glass and the shadow, even when only one edge catches the light.
    pad_x = max(82, (620 - (x1 - x0)) // 2)
    pad_y = max(70, (450 - (y1 - y0)) // 2)
    return picture.crop((max(0, x0 - pad_x), max(0, y0 - pad_y),
                         min(picture.width, x1 + pad_x), min(picture.height, y1 + pad_y)))


def _photograph(image, art, frame, padding, mirror):
    x0, y0, x1, y1 = frame
    picture = ImageOps.mirror(art) if mirror else art
    picture = ImageOps.contain(picture, (x1 - x0 - padding * 2, y1 - y0 - padding * 2),
                               Image.Resampling.LANCZOS)
    x = x0 + (x1 - x0 - picture.width) // 2
    y = y0 + (y1 - y0 - picture.height) // 2
    # Feather the source background so the art reads as a scene, with room around its silhouette.
    mask = Image.new("L", picture.size)
    ImageDraw.Draw(mask).rounded_rectangle((17, 17, picture.width - 18, picture.height - 18),
                                          radius=38, fill=255)
    image.paste(picture, (x, y), mask.filter(ImageFilter.GaussianBlur(13)))


def headline_lines(draw, campaign, width, height):
    main = campaign.headline.strip()
    accent = campaign.highlight.strip()
    if accent == main:
        accent = ""
    title = " ".join(part for part in (main, accent) if part)
    for size in range(90, 19, -2):
        font = campaign_posts.headline_font(size, "Bold", campaign.language, title)
        italic = campaign_posts.headline_font(size, "BoldItalic", campaign.language, title)
        lines = wrap(draw, title, width, font)
        line_height = int(size * 1.09)
        faces = [font] * len(lines)
        if len(lines) > 1:
            faces[-1] = italic
        widths = [draw.textlength(line, font=face) for line, face in zip(lines, faces, strict=True)]
        if lines and len(lines) <= 3 and line_height * len(lines) <= height and max(widths) <= width:
            return tuple(zip(lines, faces, widths, strict=True)), line_height
    return (), 0


def render(campaign):
    rich = campaign.rich
    rng = Random(rich["seed"])
    variant = rich.get("art_variant", rich["seed"])
    index = (variant + rich["seed"] // len(LAYOUTS)) % len(LAYOUTS)
    (x0, y0, x1, y1), picture_box, alignment = LAYOUTS[index]
    image = Image.new("RGB", (WIDTH, HEIGHT), rng.choice(BACKGROUNDS))
    fx0, fy0, fx1, fy1 = picture_box
    light_x = rng.uniform(fx0, fx1)
    light_y = rng.uniform(fy0 + 80, fy1 - 60)
    light = banner_art._soft(
        image.size,
        lambda draw, scale: draw.ellipse(((light_x - 420) / scale, (light_y - 340) / scale,
                                          (light_x + 420) / scale, (light_y + 340) / scale), fill=255),
        rng.uniform(104, 168),
    ).point(lambda tone: tone // 7)
    image.paste((10, rng.randrange(83, 126), rng.randrange(64, 110)), (0, 0, WIDTH, HEIGHT), light)
    name = campaign_posts.studio_scene(campaign)
    with Image.open(campaign_posts.ART_DIR / f"{name}.jpg") as source:
        picture = _subject(source)
    # Close-ups fill more of the safe area and wide shots get more breathing room.
    padding = {"closeup": 10, "wide": 38}.get(rich.get("composition"), 25)
    _photograph(image, picture, picture_box, padding + rng.randrange(13), mirror=index == 3)
    banner_art._logo(image, 61, 43, size=38)
    draw = ImageDraw.Draw(image)
    lines, step = headline_lines(draw, campaign, x1 - x0, y1 - y0)
    y = y0 + ((y1 - y0) - len(lines) * step) // 2
    for i, (line, face, width) in enumerate(lines):
        x = (x0 + x1 - width) / 2 if alignment == "center" else x0
        color = banner_art.MINT if i == len(lines) - 1 and len(lines) > 1 else banner_art.WHITE
        draw.text((x, y), line, font=face, fill=color, anchor="lt")
        y += step
    image_file = BytesIO()
    image.save(image_file, "PNG", compress_level=1)
    return image_file.getvalue()
