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
        ("Подтверди и начни копирование", "Для запуска нужен реальный счёт. Сверь сумму и инструменты."),
    ),
    "en": (
        ("Open Copy Trading", "In the MINT cabinet, open Trading and select Copy Trading."),
        ("Review the trader", "Read the trading record and copy terms. Include periods with losses."),
        ("Set the position size", "Choose proportional, fixed or balance-based sizing if available."),
        ("Confirm and start copying", "Before starting on your real account, check the size and instruments."),
    ),
}
COPY_CARD_LINES = {
    "ru": ("Открой меню торговли", "Чьи сделки хочешь копировать?", "Их сделки. Твой размер.",
           "Последний шаг перед запуском"),
    "en": ("Open the trading menu", "Who would you copy?", "Their trades. Your position size.",
           "One step before you go live"),
}
COPY_FOOTERS = {
    "ru": ("Выбираешь трейдера и размер позиции. Остальное настраивается в копитрейдинге.",
           "Хочешь повторить настройки? Открывай копитрейдинг 👇",
           "Кого бы ты выбрал? Открой список трейдеров 👇",
           "Настрой размер копии под свой счёт. Начни с кнопки ниже 👇"),
    "en": ("You choose the trader and the position size. Open Copy Trading to set it up.",
           "Want to copy the setup? Open Copy Trading 👇",
           "Who would you copy? Open the trader list 👇",
           "Their trades. Your settings. Start below 👇"),
}
_OLD_COPY_FOOTER = {
    "ru": "Копитрейдинг использует реальный счёт. Хочешь повторить настройки? Открой раздел и пройди шаги выше 👇",
    "en": "Copy trading uses a real account. Want to copy the setup? Open the section and follow the steps above 👇",
}
MODES = frozenset((*MARKETS, "copy"))


def mode_label(mode, language):
    if mode == "copy":
        return "Копитрейдинг" if language == "ru" else "Copy Trading"
    return MARKETS[mode][0]


def allowed_destinations(kind):
    if kind == "series":
        return ("autotrade", "deposit")
    if kind in {"daystats", "weekstats"}:
        return ("autotrade",)
    if kind == "market_grid":
        return tuple(MARKETS)
    if kind == "copy_guide":
        return ("copy",)
    return ()


def market_story(language, *, edition=0):
    ru = language == "ru"
    headlines = (("Четыре рынка в MINT", "Один аккаунт для разных рынков", "С какого рынка начнёшь?")
                 if ru else ("Four markets in MINT", "One account for every market", "Which market would you open?"))
    headline = headlines[edition % len(headlines)]
    lines = [f"{label} · {description_ru if ru else description_en}"
             for label, description_ru, description_en in MARKETS.values()]
    terms = ("Доступность инструментов и условия зависят от счёта." if ru
             else "Instruments and trading terms depend on the account.")
    return Campaign("market_grid", language, headline, headline, "MINT MARKETS",
                    "\n\n".join((headline, "\n".join(lines), terms)), headline, None)


def copy_story(campaign, *, mirror=False, edition=0):
    language = campaign.language
    steps = COPY_STEPS[language]
    lines = "\n".join(f"{i}. {head} — {detail}" for i, (head, detail) in enumerate(steps, 1))
    choices = COPY_FOOTERS[language]
    footer = choices[edition % len(choices)]
    button = COMMUNITY_CTA[language]["mirror" if mirror else "copy"]
    return replace(campaign, caption="\n\n".join((campaign.headline, lines, footer)), button=button)


def introduction(campaign):
    if campaign.story_text:
        return campaign.story_text["intro"]
    if campaign.kind == "market_grid":
        return ("Four markets in one account. Choose the one you want to explore."
                if campaign.language == "en" else "Четыре рынка в одном аккаунте. Выбери, с какого начать.")
    return ("How copy trading works 👇\nPick a trader, set your position size, and confirm when you’re ready."
            if campaign.language == "en" else
            "Как подключить копитрейдинг 👇\nВыбери трейдера, настрой размер позиции и подтверди, когда будешь готов.")


def footer(campaign):
    if campaign.story_text:
        return campaign.story_text["footer"]
    text = campaign.caption.rsplit("\n\n", 1)[-1]
    if campaign.kind == "copy_guide" and text == _OLD_COPY_FOOTER[campaign.language]:
        return COPY_FOOTERS[campaign.language][0]
    return text


def sections(campaign):
    if campaign.rich and campaign.rich.get("style") == "post":
        return ()  # reference-form post: one banner and one caption, not a story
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
    card_lines = (COPY_CARD_LINES[campaign.language] if campaign.kind == "copy_guide"
                  else tuple(detail for _, detail in entries))
    cover = replace(campaign, badge=f"01/{total:02d} · MINT")
    return [(cover, "")] + [
        (replace(campaign, badge=f"{number:02d}/{total:02d} · MINT", headline=title, highlight=title), subtitle)
        for number, ((title, _), subtitle) in enumerate(zip(entries, card_lines, strict=True), 2)
    ]
