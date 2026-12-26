"""Editable Telegram campaign drafts with original MINT artwork."""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from io import BytesIO
from pathlib import Path
import re

from PIL import Image, ImageDraw

from bot.editor.content_formats import promo_topic, wrap
from bot.editor.profit_design import fit, font

FORMATS = {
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
SCENES = {
    "promo_bonus": "bonus", "promo_reminder": "reminder", "contest": "contest",
    "feature": "feature", "mini_app": "platform", "referral": "referral", "copy_guide": "copy_guide",
    "market_grid": "feature",
}
COLORS = {
    "premium": "#77F6C3", "neon": "#62F5DF", "minimal": "#E6F2EE",
    "gold": "#F5D297", "terminal": "#A5D2FF", "light": "#C4FFE9",
}

LABELS = {
    "promo_bonus": ("Пополнить с {code}", "Deposit with {code}"),
    "promo_reminder": ("Активировать {code}", "Activate {code}"),
    "contest": ("Участвовать", "Enter the contest"),
    "feature": ("Открыть платформу", "Explore the platform"),
    "mini_app": ("Открыть приложение", "Open the app"),
    "referral": ("Пригласить друзей", "Invite friends"),
    "copy_guide": ("Открыть копитрейдинг", "Open copy trading"),
}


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
            lead = (f"Apply {code} for a {highlight} deposit bonus." if en else
                    f"Используй {code}, чтобы получить {highlight} к депозиту.")
            if minimum:
                lead += f" Minimum deposit: ${minimum}." if en else f" Минимальный депозит — ${minimum}."
            if cap:
                lead += f" Bonus cap: ${cap}." if en else f" Максимальный бонус — ${cap}."
            badge = code
        footer = (f"Ends {deadline}.\nTerms: {source}" if en else
                  f"До {deadline}.\nУсловия: {source}")
        if kind == "contest" and code:
            lead += f" Promo code: {code}." if en else f" Промокод: {code}."
        caption = f"{headline}\n\n{lead}\n\n{terms}\n\n{footer}"
    else:
        highlight = headline
        labels = {
            "feature": ("PLATFORM", "ПЛАТФОРМА"),
            "mini_app": ("TELEGRAM", "TELEGRAM"),
            "referral": ("REFERRALS", "РЕФЕРАЛЫ"),
            "copy_guide": ("COPY TRADING", "КОПИТРЕЙДИНГ"),
        }
        badge = labels[kind][not en]
        intros = {
            "feature": ("Возможности и доступность смотри на платформе.", "Check features and availability on the platform."),
            "mini_app": ("Кнопка ниже открывает приложение в Telegram.", "Use the button below to open the app in Telegram."),
            "referral": ("Условия и размер награды проверь в реферальном разделе.", "Check the terms and reward in the referral section."),
            "copy_guide": ("До запуска проверь размер позиции и допустимый риск.", "Before you start, check the position size and your risk limits."),
        }
        if kind == "copy_guide":
            steps = [step.strip() for step in terms.splitlines() if step.strip()]
            if not 2 <= len(steps) <= 5:
                raise ValueError("Укажи от двух до пяти шагов, каждый с новой строки.")
            terms = "\n".join(f"{i}. {step}" for i, step in enumerate(steps, start=1))
        caption = f"{headline}\n\n{terms}\n\n{intros[kind][en]}"
    risk = "Trading involves risk of loss." if en else "Торговля связана с риском убытков."
    return Campaign(kind, language, headline, highlight, badge,
                    f"{caption}\n\n{risk}", LABELS[kind][en].format(code=code), expires)



_CODE_LINE = re.compile(r"(?:^|(?<=\.))(Apply |Используй | Promo code: | Промокод: )([A-Za-z0-9_-]{2,24})(?=[\s,.!?;:]|$)", re.M)


def telegram_caption(text, *, code=""):
    """Keep author edits as plain text and mark only the heading and promo code."""
    headline, newline, rest = text.partition("\n")
    escaped = escape(rest, quote=False)
    escaped = _CODE_LINE.sub(r"\1<code>\2</code>", escaped)
    if code and "<code>" not in escaped:
        tag = escape(code, quote=False)
        escaped = re.sub(rf"(?<![A-Za-z0-9_-]){re.escape(tag)}(?![A-Za-z0-9_-])",
                         lambda match: f"<code>{match[0]}</code>", escaped, count=1)
    return f"<b>{escape(headline, quote=False)}</b>{newline}{escaped}"


def artwork(campaign, theme, *, edition='', creative=0, subtitle=''):
    """Overlay exact campaign text on an original 16:9 MINT scene."""
    scene = SCENES[campaign.kind]
    with Image.open(ART_DIR / f"{scene}.jpg") as source:
        image = source.convert("RGB")
    width, height = image.size
    if edition and creative % 3:
        variant = creative % 3
        image = image.crop((40 * variant, 20 * variant, width - 8 * variant, height - 17 * variant))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    mirrored = bool(edition and creative % 2)
    x_offset = 568 if mirrored else 0
    if mirrored:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    accent = COLORS[theme]
    # This scrim keeps the live words readable as scene lighting changes.
    fade = Image.new("L", (width, 1))
    columns = range(width - 1, -1, -1) if mirrored else range(width)
    fade.putdata([int(215 * max(0, 1 - x / 760) ** .8) for x in columns])
    image.paste("#041211", (0, 0, width, height), fade.resize(image.size))
    draw = ImageDraw.Draw(image)
    white, muted = "#F2FFF9", "#C5DBD5"
    draw.rounded_rectangle((58 + x_offset, 50, 72 + x_offset, 82), radius=7, fill=accent)
    draw.text((89 + x_offset, 50), "MINT TRADE", font=font(30, True), fill=white)
    draw.line((59 + x_offset, 114, 535 + x_offset, 114), fill="#477365", width=2)
    draw.line((59 + x_offset, 114, 161 + x_offset, 114), fill=accent, width=3)
    en = campaign.language == "en"
    if campaign.kind in OFFERS:
        kicker = "CAMPAIGN" if en else "ПРЕДЛОЖЕНИЕ"
        if campaign.kind == "promo_reminder":
            kicker = "ENDING SOON" if en else "АКЦИЯ ЗАВЕРШАЕТСЯ"
        draw.text((60 + x_offset, 169), kicker, font=font(23, True), fill=accent)
        draw.text((55 + x_offset, 207), campaign.highlight, font=fit(draw, campaign.highlight, 576, 126, True), fill=accent)
        draw.text((60 + x_offset, 359), campaign.headline, font=fit(draw, campaign.headline, 550, 55), fill=white)
        if campaign.badge:
            code_font = fit(draw, campaign.badge, 360, 41, True)
            code_w = draw.textlength(campaign.badge, font=code_font)
            right = int(114 + x_offset + code_w)
            draw.rounded_rectangle((58 + x_offset, 456, right, 531), radius=16, fill=accent)
            draw.text((87 + x_offset, 494), campaign.badge, font=code_font, fill="#071B17", anchor="lm")
        until = datetime.fromtimestamp(campaign.expires, timezone.utc).strftime("%d.%m · %H:%M UTC")
        label = "Ends " if en else "До "
        draw.text((61 + x_offset, 563), label + until, font=font(26, True), fill=muted)
    else:
        draw.text((60 + x_offset, 174), campaign.badge, font=font(24, True), fill=accent)
        title_size = 72
        while title_size > 40 and len(wrap(draw, campaign.headline, 545, font(title_size))) > 3:
            title_size -= 4
        lines = wrap(draw, campaign.headline, 545, font(title_size))
        baseline = 238
        for i, line in enumerate(lines):
            draw.text((60 + x_offset, baseline), line, font=fit(draw, line, 545, title_size),
                      fill=accent if i == len(lines) - 1 else white)
            baseline += title_size + 12
    if subtitle:
        size = 28
        while size > 20 and len(wrap(draw, subtitle, 520, font(size))) > 2:
            size -= 2
        for index, line in enumerate(wrap(draw, subtitle, 520, font(size))):
            draw.text((60 + x_offset, 510 + 32 * index), line, font=font(size), fill=muted)
    if edition:
        draw.rounded_rectangle((58 + x_offset, 604, 375 + x_offset, 646), radius=10, fill="#092520", outline="#285b4c")
        draw.text((75 + x_offset, 614), edition, font=font(18, True), fill=muted)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()
