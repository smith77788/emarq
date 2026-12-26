"""Product facts behind MINT channel stories and their authorized entry points."""
from dataclasses import replace

from bot.editor.campaign_posts import Campaign
from bot.services.channel_copy import COMMUNITY_CTA

# Mirrors the four native trading modes in cabinet_ui, without advertising
# account terms, payouts or leverage unsupported by the signed-in account.
MARKETS = {
    "options": ("Digital Options", "Выбор направления и срока сделки.", "Choose direction and expiry."),
    "forex": ("Forex", "Валютные пары и условия маржи.", "Currency pairs and margin terms."),
    "futures": ("Futures", "Позиции на рост или снижение цены.", "Take long or short positions."),
    "predict": ("Predictions", "Рынки исходов событий.", "Markets for event outcomes."),
}
COPY_STEPS = {
    "ru": (
        ("Открой копитрейдинг", "В кабинете MINT открой раздел торговли и выбери «Копитрейдинг»."),
        ("Проверь трейдера", "Посмотри его историю и условия копирования. Учти периоды с убытками."),
        ("Настрой размер позиции", "Выбери пропорцию, фиксированную сумму или процент от баланса, если это доступно."),
        ("Проверь перед подтверждением", "Копитрейдинг использует реальный счёт. Проверь сумму, инструменты и ограничения."),
    ),
    "en": (
        ("Open Copy Trading", "In the MINT cabinet, open Trading and select Copy Trading."),
        ("Review the trader", "Read the trading record and copy terms. Include periods with losses."),
        ("Set the position size", "Choose proportional, fixed or balance-based sizing if available."),
        ("Review before confirming", "Copy trading uses a real account. Check size, instruments and limits."),
    ),
}
MODES = frozenset((*MARKETS, "copy"))


def mode_label(mode, language):
    if mode == "copy":
        return "Копитрейдинг" if language == "ru" else "Copy Trading"
    return MARKETS[mode][0]


def allowed_destinations(kind):
    if kind == "market_grid":
        return tuple(MARKETS)
    if kind == "copy_guide":
        return ("copy",)
    return ()


def market_story(language):
    ru = language == "ru"
    headline = "Четыре рынка в MINT" if ru else "Four markets in MINT"
    lines = [f"{label} · {description_ru if ru else description_en}"
             for label, description_ru, description_en in MARKETS.values()]
    terms = ("Доступность инструментов и условия зависят от счёта." if ru
             else "Instruments and trading terms depend on the account.")
    return Campaign("market_grid", language, headline, headline, "MINT MARKETS",
                    "\n\n".join((headline, "\n".join(lines), terms)), headline, None)


def copy_story(campaign, *, mirror=False):
    language = campaign.language
    steps = COPY_STEPS[language]
    lines = "\n".join(f"{i}. {head}" for i, (head, _) in enumerate(steps, 1))
    footer = ("Копитрейдинг использует реальный счёт. Хочешь повторить настройки? Открой раздел и пройди шаги выше 👇"
              if language == "ru" else "Copy trading uses a real account. Want to copy the setup? Open the section and follow the steps above 👇")
    button = COMMUNITY_CTA[language]["mirror" if mirror else "copy"]
    return replace(campaign, caption="\n\n".join((campaign.headline, lines, footer)), button=button)


def introduction(campaign):
    if campaign.story_text:
        return campaign.story_text["intro"]
    if campaign.kind == "market_grid":
        return ("Four markets in one account. Choose the one you want to explore."
                if campaign.language == "en" else "Четыре рынка в одном аккаунте. Выбери, с какого начать.")
    return ("Here’s how copy trading works. Pick a trader, set your position size, then confirm when you’re ready."
            if campaign.language == "en" else
            "Вот как подключить копитрейдинг. Выбери трейдера, настрой размер позиции и подтверди, когда будешь готов.")


def footer(campaign):
    if campaign.story_text:
        return campaign.story_text["footer"]
    return campaign.caption.rsplit("\n\n", 1)[-1]


def sections(campaign):
    if campaign.kind == "market_grid":
        ru = campaign.language == "ru"
        entries = tuple((label, description_ru if ru else description_en)
                        for label, description_ru, description_en in MARKETS.values())
    elif campaign.kind == "copy_guide":
        entries = COPY_STEPS[campaign.language]
    else:
        return ()
    if campaign.story_text:
        return tuple((title, detail) for (title, _), detail in zip(entries, campaign.story_text["details"], strict=True))
    return entries


def slides(campaign):
    """Cover and one illustrated card per real mode or step."""
    entries = sections(campaign)
    if not entries:
        return ()
    total = len(entries) + 1
    cover = replace(campaign, badge=f"01/{total:02d} · MINT")
    return [(cover, "")] + [
        (replace(campaign, badge=f"{number:02d}/{total:02d} · MINT", headline=title, highlight=title), subtitle)
        for number, (title, subtitle) in enumerate(entries, 2)
    ]
