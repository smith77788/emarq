"""Channel posts in the owner's reference form (BinoDex App «Копитрейдинг теперь на Forex», 27.12).

One post = a fresh banner, then the caption: an emoji and a bold title, one line about the value with
the key words in **bold**, a ✅ list of what the reader gets, and one button with an icon that opens
the matching section of the app. Every line describes a real feature of the app; nothing here
promises income or quotes a number.

Captions are kept as plain text so the owner can edit them in the admin: ``**words**`` marks bold.
``caption_html`` turns that into Telegram HTML and, when premium emoji are on, swaps the glyphs for
BinoDex App premium emoji (the glyph stays inside as the fallback).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from html import escape
import re
import zlib

from bot.editor.campaign_posts import LABELS, Campaign
from bot.services import reference_copy


@dataclass(frozen=True)
class Variant:
    emoji: str
    title: str
    lead: str
    bullets: tuple[str, ...]
    banner: tuple[str, str]      # banner headline: main words, accent words (italic, brand colour)
    button: str                  # leading glyph becomes the button's premium icon
    mode: str | None = None      # app section opened by the button (product_story.MARKETS / copy)


_FOREX = {
    "ru": Variant("📈", "Forex в BinoDex App", "Торгуйте **валютными парами** прямо из Telegram, в том же аккаунте, что и опционы.",
                  ("Основные валютные пары в одном списке", "Сделки на рост и на снижение", "История сделок всегда под рукой"),
                  ("Forex trading", "is here"), "⚡ Открыть Forex", "forex"),
    "en": Variant("📈", "Forex in BinoDex App", "Trade **currency pairs** right from Telegram, in the same account as options.",
                  ("Major currency pairs in one list", "Go long or short", "Your trade history always at hand"),
                  ("Forex trading", "is here"), "⚡ Open Forex", "forex"),
}
_FUTURES = {
    "ru": Variant("📊", "Фьючерсы в BinoDex App", "Открывайте позиции **на рост или снижение** цены без перехода на другую платформу.",
                  ("Long и short в пару касаний", "Позиции и история в одном экране", "Тот же аккаунт и баланс"),
                  ("Futures,", "one tap away"), "⚡ Открыть Futures", "futures"),
    "en": Variant("📊", "Futures in BinoDex App", "Open positions **on a rise or a fall** in price without leaving Telegram.",
                  ("Long and short in a couple of taps", "Positions and history on one screen", "Same account, same balance"),
                  ("Futures,", "one tap away"), "⚡ Open Futures", "futures"),
}
_OPTIONS = {
    "ru": Variant("⚡", "Цифровые опционы", "Выберите **направление и срок** сделки, всё остальное уже на экране.",
                  ("Направление: вверх или вниз", "Срок сделки на ваш выбор", "Результат сразу в истории"),
                  ("Digital options", "made simple"), "⚡ Открыть опционы", "options"),
    "en": Variant("⚡", "Digital options", "Pick a **direction and an expiry**, everything else is already on screen.",
                  ("Direction: up or down", "Expiry of your choice", "The result lands in your history"),
                  ("Digital options", "made simple"), "⚡ Open options", "options"),
}
_PREDICT = {
    "ru": Variant("🌍", "Predictions: рынки событий", "Торгуйте **исходами событий**: выберите вариант, который считаете верным.",
                  ("Рынки на реальные события", "Понятный выбор исхода", "Всё в том же аккаунте"),
                  ("Trade the", "outcome"), "⚡ Открыть Predictions", "predict"),
    "en": Variant("🌍", "Predictions: event markets", "Trade **event outcomes**: pick the one you believe in.",
                  ("Markets on real events", "A clear choice of outcome", "All in the same account"),
                  ("Trade the", "outcome"), "⚡ Open Predictions", "predict"),
}

LEGACY_DEPOSIT_VARIANTS = {
    "ru": (
        Variant("💰", "Пополнение прямо в Telegram", "Пополните счёт BinoDex App **не выходя из чата**, форма открывается кнопкой ниже.",
                ("Доступные способы оплаты в одной форме", "Сумму видно до подтверждения", "Статус платежа в кабинете"),
                ("Top up", "in one tap"), "💰 Внести депозит"),
        Variant("🚀", "Готовы к реальному счёту?", "Освоились на демо? Пополните счёт и торгуйте **на всех четырёх рынках**.",
                ("Опционы, Forex, фьючерсы и Predictions", "Копитрейдинг и автотрейд", "Вывод средств там же, в Telegram"),
                ("Ready to", "go live?"), "💰 Внести депозит"),
        Variant("💎", "Подключайтесь к копитрейдингу", "Пополните счёт и выберите, **чьи сделки повторять**.",
                ("Пополнение прямо в Telegram", "Трейдеры с открытой историей", "Размер копии задаёте вы"),
                ("Fund it.", "Copy it."), "💰 Внести депозит"),
    ),
    "en": (
        Variant("💰", "Deposits right in Telegram", "Top up your BinoDex App account **without leaving the chat**, the form opens below.",
                ("Available payment methods in one form", "See the amount before you confirm", "Payment status in your account"),
                ("Top up", "in one tap"), "💰 Make a deposit"),
        Variant("🚀", "Ready for a real account?", "Done with the demo? Fund your account and trade **on all four markets**.",
                ("Options, Forex, futures and Predictions", "Copy trading and autotrading", "Withdrawals right there in Telegram"),
                ("Ready to", "go live?"), "💰 Make a deposit"),
        Variant("💎", "Join copy trading", "Fund your account and choose **whose trades to follow**.",
                ("Deposit right in Telegram", "Traders with an open history", "You set the copy size"),
                ("Fund it.", "Copy it."), "💰 Make a deposit"),
    ),
}


VARIANTS: dict[str, dict[str, tuple[Variant, ...]]] = {
    "copy": {
        "ru": (
            Variant("📈", "Копитрейдинг в BinoDex App", "Копируйте сделки опытных трейдеров **на опционах, фьючерсах и валютных парах**.",
                    ("Выберите трейдера по истории сделок", "Задайте сумму для копирования", "Сделки повторяются на вашем счёте **автоматически**"),
                    ("Copy trading", "is here"), "⚡ Открыть копитрейдинг", "copy"),
            Variant("💎", "Повторяйте сделки трейдеров", "Сделки выбранного трейдера **открываются на вашем счёте сами**, вы только задаёте размер.",
                    ("История трейдера открыта до подключения", "Размер копии настраиваете вы", "Остановить копирование можно в любой момент"),
                    ("Their trades.", "Your size."), "⚡ Выбрать трейдера", "copy"),
            Variant("🚀", "Копитрейдинг за три шага", "Подключиться к трейдеру можно **прямо в Telegram**, без отдельного приложения.",
                    ("Откройте список трейдеров", "Сравните историю их сделок", "Задайте сумму и подтвердите"),
                    ("Copy the pros", "in 3 steps"), "⚡ Открыть копитрейдинг", "copy"),
        ),
        "en": (
            Variant("📈", "Copy trading in BinoDex App", "Copy experienced traders **on options, futures and currency pairs**.",
                    ("Pick a trader by their trade history", "Set the amount to copy", "Trades repeat on your account **automatically**"),
                    ("Copy trading", "is here"), "⚡ Open copy trading", "copy"),
            Variant("💎", "Follow traders' trades", "A chosen trader's trades **open on your account by themselves**, you just set the size.",
                    ("See the full history before you start", "You set the copy size", "Stop copying at any time"),
                    ("Their trades.", "Your size."), "⚡ Pick a trader", "copy"),
            Variant("🚀", "Copy trading in three steps", "Connect to a trader **right inside Telegram**, no extra app needed.",
                    ("Open the trader list", "Compare their trade history", "Set the amount and confirm"),
                    ("Copy the pros", "in 3 steps"), "⚡ Open copy trading", "copy"),
        ),
    },
    "markets": {lang: (_FOREX[lang], _FUTURES[lang], _OPTIONS[lang], _PREDICT[lang]) for lang in ("ru", "en")},
    "mini_app": {
        "ru": (
            Variant("📱", "BinoDex App прямо в Telegram", "Графики, сделки и баланс открываются **в один тап**, без отдельного приложения.",
                    ("Четыре рынка в одном аккаунте", "Демо-счёт для первых шагов", "Пополнение и вывод не выходя из чата"),
                    ("Your trading app", "inside Telegram"), "⚡ Открыть приложение"),
            Variant("🚀", "Начните с демо-счёта", "Освойтесь на **учебном балансе**: те же графики и рынки, что на реальном счёте.",
                    ("Все разделы доступны сразу", "Сделки и история как на реальном счёте", "Перейти на реальный счёт можно в любой момент"),
                    ("Start with", "the demo"), "⚡ Открыть демо"),
            Variant("⚡", "Всё для трейдинга в одном чате", "Опционы, Forex, фьючерсы и Predictions **в одном приложении** внутри Telegram.",
                    ("Один аккаунт для всех рынков", "Копитрейдинг и автотрейд", "Поддержка прямо в боте"),
                    ("Four markets.", "One app."), "⚡ Открыть BinoDex App"),
        ),
        "en": (
            Variant("📱", "BinoDex App inside Telegram", "Charts, trades and balance open **in one tap**, no separate app.",
                    ("Four markets in one account", "A demo account for your first steps", "Deposits and withdrawals without leaving the chat"),
                    ("Your trading app", "inside Telegram"), "⚡ Open the app"),
            Variant("🚀", "Start with the demo", "Get comfortable on a **practice balance**: the same charts and markets as the real account.",
                    ("Every section available right away", "Trades and history as on a real account", "Switch to a real account whenever you like"),
                    ("Start with", "the demo"), "⚡ Open the demo"),
            Variant("⚡", "Everything for trading in one chat", "Options, Forex, futures and Predictions **in one app** inside Telegram.",
                    ("One account for every market", "Copy trading and autotrading", "Support right in the bot"),
                    ("Four markets.", "One app."), "⚡ Open BinoDex App"),
        ),
    },
    "autotrade": {
        "ru": (
            Variant("🤖", "Автотрейд на демо-счёте", "Посмотрите, как бот **сам открывает и закрывает сделки**, на учебном балансе.",
                    ("Выберите пару", "Задайте сумму сделки", "Следите за сделками в истории"),
                    ("Autotrade", "on autopilot"), "🚀 Запустить автотрейд"),
            Variant("🚀", "Пусть сделки открывает бот", "Включите автотрейд на **демо-счёте** и посмотрите весь процесс от входа до закрытия.",
                    ("Запуск в пару касаний", "Сумму сделки задаёте вы", "Каждая сделка видна в истории"),
                    ("Let the bot", "trade for you"), "🚀 Запустить автотрейд"),
        ),
        "en": (
            Variant("🤖", "Autotrade on the demo account", "Watch the bot **open and close trades by itself** on a practice balance.",
                    ("Pick a pair", "Set the trade amount", "Follow every trade in your history"),
                    ("Autotrade", "on autopilot"), "🚀 Launch autotrade"),
            Variant("🚀", "Let the bot open the trades", "Turn on autotrade on the **demo account** and watch the whole flow from entry to close.",
                    ("Starts in a couple of taps", "You set the trade amount", "Every trade shows in your history"),
                    ("Let the bot", "trade for you"), "🚀 Launch autotrade"),
        ),
    },
    "withdraw": {
        "ru": (
            Variant("💸", "Вывод средств в Telegram", "Оформите вывод **прямо в BinoDex App**: сумма и условия видны до подтверждения.",
                    ("Форма вывода в один тап", "Реквизиты и сумма перед подтверждением", "Статус заявки в истории"),
                    ("Withdraw", "in one tap"), "💸 Открыть вывод"),
            Variant("💸", "Где посмотреть статус вывода", "Все заявки на вывод собраны **в истории кабинета**.",
                    ("Статус каждой заявки", "Новая заявка из того же раздела", "Поддержка прямо в боте"),
                    ("Your withdrawals,", "all in one place"), "💸 Открыть вывод"),
        ),
        "en": (
            Variant("💸", "Withdrawals in Telegram", "Request a withdrawal **right in BinoDex App**: amount and terms are shown before you confirm.",
                    ("The withdrawal form in one tap", "Details and amount before you confirm", "Request status in your history"),
                    ("Withdraw", "in one tap"), "💸 Open withdrawals"),
            Variant("💸", "Where to check a withdrawal", "All your withdrawal requests are **in your account history**.",
                    ("Status of every request", "A new request from the same section", "Support right in the bot"),
                    ("Your withdrawals,", "all in one place"), "💸 Open withdrawals"),
        ),
    },
    "referral": {
        "ru": (
            Variant("🎁", "Приглашайте друзей в BinoDex App", "За друга, который пришёл по вашей ссылке, начисляются **Минты** после его первого подтверждённого пополнения.",
                    ("Личная ссылка в разделе приглашений", "Награда за первое пополнение друга", "Условия программы там же"),
                    ("Invite friends,", "earn Mints"), "🎁 Пригласить друзей"),
            Variant("🔥", "Поделитесь своей ссылкой", "Покажите другу BinoDex App и получите **Минты** за его первое подтверждённое пополнение.",
                    ("Скопируйте ссылку в один тап", "Друг начинает с демо-счёта", "Награда приходит на ваш баланс Минтов"),
                    ("Share the app,", "get rewarded"), "🎁 Пригласить друзей"),
        ),
        "en": (
            Variant("🎁", "Invite friends to BinoDex App", "A friend who joins with your link earns you **Mints** after their first confirmed deposit.",
                    ("Your personal link in the referral section", "A reward for a friend's first deposit", "Program terms in the same place"),
                    ("Invite friends,", "earn Mints"), "🎁 Invite friends"),
            Variant("🔥", "Share your link", "Show a friend BinoDex App and get **Mints** for their first confirmed deposit.",
                    ("Copy your link in one tap", "Your friend starts on the demo", "The reward lands in your Mints balance"),
                    ("Share the app,", "get rewarded"), "🎁 Invite friends"),
        ),
    },
}
TOPICS = frozenset({*VARIANTS, "deposit"})
KINDS = {"copy": "copy_guide", "markets": "market_grid", "mini_app": "mini_app", "autotrade": "autotrade",
         "deposit": "deposit", "withdraw": "withdraw", "referral": "referral"}
VISUALS = {"copy_guide": "traders", "market_grid": "chart", "mini_app": "phone", "autotrade": "bot",
           "deposit": "wallet", "withdraw": "withdraw", "referral": "invite", "feature": "chart"}


def seed_for(*parts) -> int:
    return zlib.crc32(":".join(map(str, parts)).encode()) & 0x7FFFFFFF


def text_of(variant: Variant) -> str:
    bullets = "\n".join(f"✅ {line}" for line in variant.bullets)
    return f"{variant.emoji} {variant.title}\n\n{variant.lead}\n\n{bullets}"


def campaign(topic: str, language: str, edition: int) -> Campaign | None:
    """The post for ``topic``; ``edition`` picks the wording, and every edition gets its own banner."""
    if topic == "deposit" and language in reference_copy.DEPOSIT_STORIES:
        stories = reference_copy.DEPOSIT_STORIES[language]
        next_step, story = divmod(edition, len(stories))
        banner, title, lead = stories[story]
        detail, action = reference_copy.edition_blocks(next_step, *reference_copy.DEPOSIT_NEXT[language])
        main, _, accent = banner.rpartition(" ")
        variant = Variant("💰", title, lead, (detail, f"{action} 👇"),
                          (main, accent), LABELS["deposit"][language == "en"])
    else:
        variants = VARIANTS.get(topic, {}).get(language)
        if not variants:
            return None
        variant = variants[edition % len(variants)]
    kind = KINDS[topic]
    main, accent = variant.banner
    rich = {"style": "post", "visual": VISUALS[kind], "seed": seed_for(topic, language, edition)}
    if variant.mode:
        rich["mode"] = variant.mode
    return Campaign(kind, language, main, accent, "", text_of(variant), variant.button, None, rich=rich)


def fresh(campaign_: Campaign, *salt) -> Campaign:
    """A new banner for this post: the same words, a different composition."""
    if campaign_.report_image:
        return campaign_
    rich = dict(campaign_.rich or {"style": "banner", "visual": "offer" if campaign_.expires else
                                   VISUALS.get(campaign_.kind, "chart")})
    rich["seed"] = seed_for(campaign_.kind, campaign_.language, *salt)
    return replace(campaign_, rich=rich)


def is_post(campaign_: Campaign) -> bool:
    return bool(campaign_.rich and campaign_.rich.get("style") == "post")


_BOLD = re.compile(r"\*\*(.+?)\*\*", re.S)


def caption_html(text: str, *, premium: bool = False) -> str:
    """Owner text → Telegram HTML: bold first line (after its emoji), ``**bold**``, premium glyphs."""
    first, newline, rest = text.partition("\n")
    first = first.replace("**", "")
    lead = re.match(r"^(\W{1,3}?)\s+(?=\w)", first)
    if lead and not lead[1].isspace():
        heading = f"{escape(lead[1], quote=False)} <b>{escape(first[lead.end():], quote=False)}</b>"
    else:
        heading = f"<b>{escape(first, quote=False)}</b>"
    body = _BOLD.sub(lambda m: f"<b>{m[1]}</b>", escape(rest, quote=False))
    html = heading + newline + body
    if premium:
        from bot.services.channel_copy import premium as with_premium
        html = with_premium(html)
    return html


def plain(text: str) -> str:
    return text.replace("**", "")
