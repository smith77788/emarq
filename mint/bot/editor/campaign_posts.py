"""Editable Telegram campaign drafts with original MINT artwork."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
from html import escape
from io import BytesIO
import json
from random import Random
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont

from bot.editor.content_formats import promo_topic, wrap
from bot.services.channel_copy import COMMUNITY_CTA, deposit_offer_line

FORMATS = {
    "deposit": "Пополнение счёта",
    "promo_bonus": "Бонус к депозиту",
    "promo_reminder": "Бонус · последние 3 часа",
    "contest": "Турнир",
    "feature": "Анонс функции или рынка",
    "mini_app": "Открыть Mini App",
    "referral": "Реферальная программа",
    "copy_guide": "Как начать копировать сделки",
}
OFFERS = frozenset(("promo_bonus", "promo_reminder", "contest"))
MODE = "editorial_campaign"
REMINDER_MODE = MODE + "_reminder"
REMINDER_SECONDS = 3 * 3600
ART_DIR = Path(__file__).resolve().parents[1] / "assets" / "campaigns"
BANNER_FONTS = ART_DIR / "fonts" / "supplied"
_GILROY_GLYPHS = frozenset(json.loads((BANNER_FONTS / "gilroy-coverage.json").read_text(encoding="utf-8")))
SCENES = {
    "deposit": "bonus",
    "promo_bonus": "bonus", "promo_reminder": "reminder", "contest": "contest",
    "feature": "feature", "mini_app": "platform", "referral": "referral", "copy_guide": "copy_guide",
    "market_grid": "market-cover", "autotrade": "autotrade", "withdraw": "withdraw",
}
STUDIO_SCENES = {
    "deposit": ("coin", "entry", "stack", "orbit", "arrow", "links"),
    "withdraw": ("entry", "arrow", "coin", "stack"),
    "mini_app": ("orbit", "entry", "stack", "arrow"),
    "market_grid": ("orbit", "arrow", "stack", "coin"),
    "copy_guide": ("links", "stack", "orbit", "entry"),
    "autotrade": ("arrow", "orbit", "entry", "stack"),
    "referral": ("links", "orbit", "coin", "stack"),
}
STUDIO_LIBRARY = {
    "deposit": ("bridge", "rings", "lock", "checkmark", "key", "compass", "stairs", "rail", "cube", "columns",
                "coin", "entry", "stack", "orbit", "arrow", "links"),
    "withdraw": ("hourglass", "checkmark", "rail", "bridge", "rings", "key", "lock", "envelope", "compass",
                 "cube", "entry", "arrow", "coin", "stack"),
    "mini_app": ("cube", "compass", "prism", "key", "chip", "bridge", "mobius", "panels", "constellation",
                 "gimbal", "rail", "stairs", "orbit", "entry", "stack", "arrow"),
    "market_grid": ("prism", "wave", "gyroscope", "panels", "constellation", "compass", "stairs", "columns",
                     "gimbal", "rail", "cube", "bridge", "orbit", "arrow", "stack", "coin"),
    "copy_guide": ("hex-links", "columns", "bridge", "mobius", "rail", "compass", "constellation", "panels",
                   "cube", "checkmark", "rings", "links", "stack", "orbit", "entry"),
    "autotrade": ("chip", "turbine", "gimbal", "spring", "rail", "mobius", "gyroscope", "wave", "panels",
                  "compass", "hourglass", "checkmark", "cube", "arrow", "orbit", "entry", "stack"),
    "referral": ("envelope", "hex-links", "leaves", "columns", "key", "bridge", "constellation", "cube",
                 "checkmark", "rings", "mobius", "links", "orbit", "coin", "stack"),
}
COLORS = {
    "premium": "#77F6C3", "neon": "#62F5DF", "minimal": "#E6F2EE",
    "gold": "#F5D297", "terminal": "#A5D2FF", "light": "#C4FFE9",
}

LABELS = {
    "deposit": (COMMUNITY_CTA["ru"]["fund"], COMMUNITY_CTA["en"]["fund"]),
    "promo_bonus": ("Пополнить с {code}", "Deposit with {code}"),
    "promo_reminder": ("Активировать {code}", "Activate {code}"),
    "contest": ("Участвовать", "Enter the contest"),
    "feature": ("Открыть платформу", "Explore the platform"),
    "mini_app": ("Открыть приложение", "Open the app"),
    "referral": ("Пригласить друзей", "Invite friends"),
    "copy_guide": (COMMUNITY_CTA["ru"]["copy"], COMMUNITY_CTA["en"]["copy"]),
}


def promo_button(language, code, highlight):
    if highlight == "+100%":
        return "Удвоить депозит" if language == "ru" else "DOUBLE YOUR DEPOSIT"
    return (f"Пополнить с {code}" if language == "ru" else f"DEPOSIT WITH {code}")


def channel_action(campaign):
    """Use current labels for saved campaigns as well as new ones."""
    language, kind = campaign.language, campaign.kind
    if kind in {"promo_bonus", "promo_reminder"}:
        return promo_button(language, campaign.badge, campaign.highlight)
    if campaign.rich and campaign.rich.get("style") == "post":
        return campaign.button
    if kind == "copy_guide" and campaign.button == COMMUNITY_CTA[language]["mirror"]:
        return campaign.button
    if kind in {"deposit", "mini_app", "feature", "copy_guide"}:
        key = {"deposit": "fund", "mini_app": "start", "feature": "start", "copy_guide": "copy"}[kind]
        return COMMUNITY_CTA[language][key]
    return campaign.button


@dataclass(frozen=True)
class Campaign:
    kind: str
    language: str
    headline: str
    highlight: str
    badge: str
    caption: str
    button: str
    expires: int | None
    story_text: dict | None = None
    report_image: str | None = None
    destination: str | None = None
    channel_only: bool = False
    audience: str | None = None
    # Fresh-banner posts (editor/rich_posts.py): banner seed, art, the section the button opens.
    rich: dict | None = None
    report_source: tuple[str, int] | None = None


def field(body, key, limit, *, required=True):
    value = body.get(key, "")
    if not isinstance(value, str):
        raise ValueError("Некорректное поле публикации.")
    value = value.strip()
    if len(value) > limit or (required and not value):
        raise ValueError(f"Заполни поле «{key}» (до {limit} символов).")
    return value


def amount(body, key, limit):
    raw = field(body, key, 16, required=False).replace(",", ".")
    if not raw:
        return None
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", raw):
        raise ValueError("Суммы и процент указываются положительным числом.")
    value = Decimal(raw)
    if not 0 < value <= limit:
        raise ValueError("Сумма или процент вне допустимого диапазона.")
    return format(value.normalize(), "f")


def build(kind, language, body, *, now=None):
    if kind not in FORMATS or language not in {"ru", "en"}:
        raise ValueError("Выбери формат и язык публикации.")
    en = language == "en"
    code = ""
    expires = None
    headline = field(body, "title", 72, required=kind not in OFFERS)
    terms = field(body, "terms", 480)
    if kind in OFFERS:
        code = field(body, "code", 24, required=kind != "contest")
        source = field(body, "source", 180)
        end_raw = field(body, "expires", 40)
        promo_topic(code or "EVENT", terms, end_raw, source, now=now, language=language)
        end = datetime.fromisoformat(end_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        expires = int(end.timestamp())
        deadline = end.strftime("%d.%m.%Y, %H:%M UTC")
        if kind == "contest":
            pool = amount(body, "prize_pool", 1_000_000_000)
            if not pool:
                raise ValueError("Укажи призовой фонд в USD.")
            highlight = f"${Decimal(pool):,.2f}".removesuffix(".00")
            headline = headline or ("Trading contest" if en else "Торговый турнир")
            lead = f"Prize pool: {highlight}." if en else f"Призовой фонд: {highlight}."
            badge = code
        else:
            percent = amount(body, "percent", 10_000)
            if not percent:
                raise ValueError("Укажи процент бонуса.")
            minimum = amount(body, "minimum", 1_000_000_000)
            cap = amount(body, "cap", 1_000_000_000)
            highlight = f"+{percent}%"
            headline = ("Deposit bonus" if en else "Бонус к депозиту")
            if kind == "promo_reminder":
                headline = "Final hours" if en else "Последние часы"
            lead = deposit_offer_line(language, code, percent, Decimal(minimum) if minimum else None,
                                      Decimal(cap) if cap else None)
            badge = code
        footer = (f"Ends {deadline}.\nTerms: {source}" if en else
                  f"До {deadline}.\nУсловия: {source}")
        if kind == "contest" and code:
            lead += f" Promo code: {code}." if en else f" Промокод: {code}."
        if kind == "contest":
            caption = f"{headline}\n\n{lead}\n\n{terms}\n\n{footer}"
        else:
            title = f"Get {highlight} on your deposit" if en else f"Заберите {highlight} к депозиту"
            if percent == "100":
                title = f"Double your deposit with {code}" if en else f"Удвойте депозит с {code}"
            if kind == "promo_reminder":
                prefix = "Final hours" if en else "Последние часы"
                title = f"{prefix}: {title[0].lower()}{title[1:]}"
            copy_hint = f"Tap {code} to copy the code 👇" if en else f"Нажмите на {code}, чтобы скопировать код 👇"
            caption = f"{title}\n\n{lead}\n\n{footer}\n\n{terms}\n\n{copy_hint}"
    else:
        highlight = headline
        labels = {
            "deposit": ("", ""),
            "feature": ("PLATFORM", "ПЛАТФОРМА"),
            "mini_app": ("TELEGRAM", "TELEGRAM"),
            "referral": ("REFERRALS", "РЕФЕРАЛЫ"),
            "copy_guide": ("COPY TRADING", "КОПИТРЕЙДИНГ"),
        }
        badge = labels[kind][not en]
        if kind == "copy_guide":
            steps = [step.strip() for step in terms.splitlines() if step.strip()]
            if not 2 <= len(steps) <= 5:
                raise ValueError("Укажи от двух до пяти шагов, каждый с новой строки.")
            terms = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1))
            guidance = ("Before you start, check the position size and your risk limits." if en
                        else "До запуска проверь размер позиции и допустимый риск.")
            terms = f"{terms}\n\n{guidance}"
        caption = f"{headline}\n\n{terms}"
    if kind in {"copy_guide", "contest"}:
        risk = "Trading involves risk of loss." if en else "Торговля связана с риском убытков."
        caption = f"{caption}\n\n{risk}"
    button = LABELS[kind][en].format(code=code)
    if kind in {"promo_bonus", "promo_reminder"} and highlight == "+100%":
        button = promo_button(language, code, highlight)
    return Campaign(kind, language, headline, highlight, badge, caption, button, expires)



_CODE_LINE = re.compile(
    r"((?:^|(?<=\.))(?:Apply |Используй | Promo code: | Промокод: )|(?:with promo code |с промокодом ))"
    r"([A-Za-z0-9_-]{2,24})(?=[\s,.!?;:]|$)", re.M,
)

_CODE_HINT = re.compile(
    r"((?:^|\n)(?:Tap |Нажмите на ))([A-Za-z0-9_-]{2,24})(?=(?: to copy the code|, чтобы скопировать код))",
)


def telegram_caption(text, *, code=""):
    """Keep author edits as plain text and mark only the heading and promo code."""
    headline, newline, rest = text.partition("\n")
    escaped = escape(rest, quote=False)
    escaped = _CODE_LINE.sub(r"\1<code>\2</code>", escaped)
    escaped = _CODE_HINT.sub(r"\1<code>\2</code>", escaped)
    if code and "<code>" not in escaped:
        tag = escape(code, quote=False)
        escaped = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(tag)}(?![A-Za-z0-9_-])",
                         lambda match: f"<code>{match[0]}</code>", escaped, count=1)
    return f"<b>{escape(headline, quote=False)}</b>{newline}{escaped}"


def caption_above_media(campaign):
    return bool(campaign.report_image or (campaign.rich or {}).get("training_example"))


def publication_caption(campaign, *, premium=False):
    if campaign.rich and campaign.rich.get("style") == "post":
        from bot.editor.rich_posts import caption_html
        return caption_html(campaign.caption, premium=premium, layout=campaign.rich.get("layout"))
    html = telegram_caption(campaign.caption, code=campaign.badge if campaign.expires else "")
    if premium:
        from bot.services.channel_copy import premium as with_premium

        return with_premium(html)
    return html


@lru_cache(maxsize=256)
def _font(size, weight="Bold"):
    face = "SemiBold" if weight in {"Regular", "Medium"} else weight
    return ImageFont.truetype(str(BANNER_FONTS / f"Gilroy-{face}.ttf"), size)


_SCRIPTS = {"am": "Ethiopic", "ar": "Arabic", "bn": "Bengali", "fa": "Arabic", "he": "Hebrew",
            "hi": "Devanagari", "th": "Thai", "ur": "Arabic"}


@lru_cache(maxsize=128)
def _fallback_font(size, weight, language):
    face = "Regular" if weight in {"Regular", "Medium", "SemiBold"} else "Bold"
    try:
        if language in {"ja", "ko"}:
            return ImageFont.truetype(f"/usr/share/fonts/opentype/noto/NotoSansCJK-{face}.ttc", size,
                                      index=0 if language == "ja" else 1)
        script = _SCRIPTS.get(language, "")
        return ImageFont.truetype(f"/usr/share/fonts/truetype/noto/NotoSans{script}-{face}.ttf", size)
    except OSError:
        return _font(size, weight)


def headline_font(size, weight, language, text):
    if all(char.isspace() or ord(char) in _GILROY_GLYPHS for char in text):
        return _font(size, weight)
    return _fallback_font(size, weight, language)


def _fit(draw, text, width, size, weight="Bold", language="en"):
    font = headline_font(size, weight, language, text)
    while size > 18 and draw.textlength(text, font=font) > width:
        size -= 1
        font = headline_font(size, weight, language, text)
    return font


def studio_scene(campaign):
    rich = campaign.rich or {}
    scenes = STUDIO_SCENES.get(campaign.kind, STUDIO_SCENES["mini_app"])
    return "studio-" + (rich.get("studio_scene") or scenes[rich.get("art_variant", 0) % len(scenes)])


def artwork(campaign, theme, *, creative=None, subtitle="", scene=None):
    """Overlay exact campaign text on an original 16:9 MINT scene."""
    rng = Random(creative) if creative is not None else None
    rich = campaign.rich or {}
    composition = rich.get("composition")
    studio = rich.get("artwork") == "studio"
    art_variant = rich.get("art_variant", creative or 0)
    if scene is None:
        scenes = {
            "deposit": ("bonus", "deposit-aurora"),
            "copy_guide": ("copy_guide", "copy-leader"),
            "market_grid": ("market-cover", "feature"),
        }.get(campaign.kind, (SCENES[campaign.kind],))
        if studio:
            scene = studio_scene(campaign)
        else:
            scene = scenes[art_variant % len(scenes)]
    with Image.open(ART_DIR / f"{scene}.jpg") as source:
        image = source.convert("RGB")
    width, height = image.size
    if rng:
        zoom = rng.uniform(.08, .15) if composition == "closeup" else rng.uniform(0, .08)
        if composition == "wide":
            zoom *= .45
        dx, dy = round(width * zoom), round(height * zoom)
        left = rng.randint(0, dx)
        top = rng.randint(0, dy)
        image = image.crop((left, top, width - dx + left, height - dy + top))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    mirrored = rng is not None and bool(rng.getrandbits(1))
    if rich.get("studio_scene"):
        mirrored = art_variant % 2 == 1
    x_offset = 568 if mirrored else 0
    if mirrored:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if rng and theme != "premium":
        image = Image.blend(image, Image.new("RGB", image.size, COLORS[theme]), rng.uniform(.035, .095))
    accent = "#8BEFC4" if campaign.kind == "deposit" else COLORS[theme]
    # This scrim keeps the live words readable as scene lighting changes.
    fade = Image.new("L", (width, 1))
    columns = range(width - 1, -1, -1) if mirrored else range(width)
    fade.putdata([int(215 * max(0, 1 - x / 760) ** .8) for x in columns])
    image.paste("#041211", (0, 0, width, height), fade.resize(image.size))
    draw = ImageDraw.Draw(image)
    white, muted = "#F2FFF9", "#C5DBD5"
    x = 60 + x_offset
    if studio:
        from bot.editor.banner_art import _logo
        _logo(image, x, 42, size=36)
    else:
        draw.rounded_rectangle((x, 53, x + 10, 79), radius=5, fill=accent)
        draw.text((x + 22, 53), "MINT TRADE", font=_font(25, "Medium"), fill=white, anchor="lt")
    en = campaign.language == "en"
    if campaign.kind in OFFERS:
        highlight = _fit(draw, campaign.highlight, 535, 132, "Black")
        draw.text((x - 4, 170), campaign.highlight, font=highlight, fill=accent, anchor="lt")
        draw.text((x, 310), campaign.headline, font=_fit(draw, campaign.headline, 535, 56, "BlackItalic", campaign.language), fill=white, anchor="lt")
        if campaign.badge:
            code_label = "PROMO CODE" if en else "ПРОМОКОД"
            label_font = _font(21, "SemiBold")
            label_width = int(draw.textlength(code_label, font=label_font))
            divider = x + 40 + label_width
            code_font = _fit(draw, campaign.badge, 475 - label_width, 48)
            right = int(divider + 36 + draw.textlength(campaign.badge, font=code_font))
            draw.rounded_rectangle((x, 418, right, 497), radius=10, fill=accent)
            draw.text((x + 20, 458), code_label, font=label_font, fill="#071B17", anchor="lm")
            draw.line((divider, 434, divider, 481), fill="#38735B", width=1)
            draw.text((divider + 16, 458), campaign.badge, font=code_font, fill="#071B17", anchor="lm")
        until = datetime.fromtimestamp(campaign.expires, timezone.utc).strftime("%d.%m · %H:%M UTC")
        label = "Ends " if en else "До "
        draw.text((x, 549), label + until, font=_font(31, "Medium"), fill=muted, anchor="lt")
    else:
        if campaign.kind != "mini_app" and campaign.badge:
            draw.text((x, 158), campaign.badge, font=_font(26, "SemiBold"), fill=accent, anchor="lt")
        title_size = 82
        title_weight = "Bold"
        lines = wrap(draw, campaign.headline, 532, headline_font(title_size, title_weight, campaign.language, campaign.headline))
        while title_size > 38 and len(lines) > 3:
            title_size -= 4
            lines = wrap(draw, campaign.headline, 532, headline_font(title_size, title_weight, campaign.language, campaign.headline))
        top = 226 if subtitle else 285 - (len(lines) - 2) * 44
        for i, line in enumerate(lines):
            is_accent = i == len(lines) - 1 and len(lines) > 1
            face = "BoldItalic" if is_accent else title_weight
            draw.text((x, top + i * (title_size - 4)), line, font=_fit(draw, line, 532, title_size, face, campaign.language),
                      fill=accent if is_accent else white, anchor="lt")
        if subtitle:
            size = 36
            copy_lines = wrap(draw, subtitle, 510, headline_font(size, "SemiBold", campaign.language, subtitle))
            while size > 26 and len(copy_lines) > 3:
                size -= 2
                copy_lines = wrap(draw, subtitle, 510, headline_font(size, "SemiBold", campaign.language, subtitle))
            copy_top = max(420, top + len(lines) * (title_size + 2) + 14)
            for index, line in enumerate(copy_lines):
                draw.text((x, copy_top + (size + 8) * index), line,
                          font=_fit(draw, line, 510, size, "SemiBold", campaign.language), fill=muted, anchor="lt")
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
