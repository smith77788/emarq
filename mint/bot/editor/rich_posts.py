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
from itertools import permutations
from math import gcd
import re
import zlib

from bot.editor.campaign_posts import LABELS, STUDIO_LIBRARY, Campaign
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


# Deposit posts queued before the scenario-led stories; unpack upgrades them by their text.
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


@dataclass(frozen=True)
class Pool:
    """Interchangeable parts of one kind of post. Any title fits any lead and any three bullets."""
    titles: tuple[str, ...]                  # each starts with its emoji
    leads: tuple[str, ...]                   # **words** are bold
    bullets: tuple[str, ...]                 # three are picked per post
    banners: tuple[tuple[str, str], ...]     # banner headline: main words, accent words (italic, brand green)
    button: str                              # leading glyph becomes the button's premium icon
    mode: str | None = None                  # app section the button opens (product_story.MARKETS / copy)


def _pool(titles, leads, bullets, banners, button, mode=None):
    return Pool(tuple(titles), tuple(leads), tuple(bullets), tuple(banners), button, mode)


RU, EN = "ru", "en"
POOLS: dict[str, dict[str, tuple[Pool, ...]]] = {
    "copy": {
        RU: (_pool(
            ("📈 Копитрейдинг теперь на всех рынках", "💎 Торгуйте вместе с опытными трейдерами",
             "🚀 Сделки профи на вашем счёте", "🔥 Копитрейдинг в BinoDex App", "🧠 Пусть опыт работает на вас"),
            ("Повторяйте сделки опытных трейдеров не только в опционах, но и на **Forex и фьючерсах**.",
             "Не нужно сидеть у графика весь день: сделки выбранного трейдера **открываются на вашем счёте сами**.",
             "Выберите трейдера, задайте сумму, и его сделки **повторяются у вас автоматически**.",
             "Подключиться к трейдеру можно **прямо в Telegram**, без отдельного приложения и сложных настроек."),
            ("Выберите трейдера по истории сделок", "Задайте сумму для копирования",
             "Сделки повторяются на вашем счёте **автоматически**", "История каждого трейдера открыта",
             "Размер копии задаёте вы", "Опционы, Forex и фьючерсы в одном месте"),
            (("Copy trading", "is here"), ("Trade alongside", "the pros"), ("Their trades.", "Your size."),
             ("Copy the pros", "in one tap")),
            "⚡ Открыть копитрейдинг", "copy"),),
        EN: (_pool(
            ("📈 Copy trading, now on every market", "💎 Trade alongside experienced traders",
             "🚀 Pro trades on your account", "🔥 Copy trading in BinoDex App", "🧠 Put experience to work for you"),
            ("Copy experienced traders not only in options but on **Forex and futures** too.",
             "No need to watch charts all day: a chosen trader's trades **open on your account by themselves**.",
             "Pick a trader, set the amount, and their trades **repeat for you automatically**.",
             "Connect to a trader **right inside Telegram**, no extra app and no complex setup."),
            ("Pick a trader by their trade history", "Set the amount to copy",
             "Trades repeat on your account **automatically**", "Every trader's history is open",
             "You set the copy size", "Options, Forex and futures in one place"),
            (("Copy trading", "is here"), ("Trade alongside", "the pros"), ("Their trades.", "Your size."),
             ("Copy the pros", "in one tap")),
            "⚡ Open copy trading", "copy"),),
    },
    "markets": {
        RU: (
            _pool(("📈 Forex теперь в BinoDex App", "💱 Валютные пары в одном тапе", "🌍 Мировые валюты прямо в Telegram"),
                  ("Валютные пары, опционы и фьючерсы **в одном аккаунте**, без перехода на другие платформы.",
                   "Открывайте сделки **на главных валютных парах** прямо из чата.",
                   "Новый рынок в BinoDex App: **Forex** с тем же балансом, что и опционы."),
                  ("Главные валютные пары в одном списке", "Сделки на рост и на падение", "Один баланс для всех рынков",
                   "История сделок всегда под рукой", "Копитрейдинг работает и на Forex"),
                  (("Forex trading", "is here"), ("Major pairs,", "one tap away"), ("Trade the world's", "currencies")),
                  "⚡ Открыть Forex", "forex"),
            _pool(("📊 Фьючерсы: сделки в обе стороны", "🚀 Фьючерсы в BinoDex App", "⚡ Long или short? Решать вам"),
                  ("Цена растёт или падает, вы можете открыть позицию **в любую сторону**.",
                   "Фьючерсы в том же аккаунте и с **тем же балансом**, что и остальные рынки.",
                   "Открывайте позиции на рост и на падение **без перехода на другую платформу**."),
                  ("Long и short в пару касаний", "Позиции и история на одном экране", "Тот же аккаунт и баланс",
                   "Сделки на рост и на падение цены", "Копитрейдинг работает и на фьючерсах"),
                  (("Futures,", "both ways"), ("Go long.", "Go short."), ("Futures", "made simple")),
                  "⚡ Открыть Futures", "futures"),
            _pool(("⚡ Цифровые опционы за 3 касания", "🎯 Вверх или вниз? Решать вам", "📈 Опционы в BinoDex App"),
                  ("Выберите актив, **направление и срок**, и сделка открыта.",
                   "Самый простой способ торговать: **один прогноз**, понятный срок и результат в истории.",
                   "Опционы открываются **прямо в Telegram**, без отдельного терминала."),
                  ("Вверх или вниз: решаете вы", "Срок сделки на ваш выбор", "Результат сразу в истории",
                   "Понятный результат каждой сделки", "Попробовать можно на демо-счёте"),
                  (("Digital options", "in 3 taps"), ("Up or down?", "Your call."), ("Options", "made simple")),
                  "⚡ Открыть опционы", "options"),
            _pool(("🌍 Predictions: торгуйте исходами событий", "🔮 Новый рынок: Predictions", "🎯 Выберите исход, в который верите"),
                  ("Новый рынок в BinoDex App: выберите исход, в который **верите**, и откройте позицию.",
                   "Торгуйте **исходами реальных событий** в том же аккаунте, что и остальные рынки."),
                  ("Рынки на реальные события", "Понятный выбор исхода", "Всё в одном аккаунте",
                   "Позиции и история на одном экране"),
                  (("Trade the", "outcome"), ("Predict.", "Trade."), ("Event markets", "are here")),
                  "⚡ Открыть Predictions", "predict"),
        ),
        EN: (
            _pool(("📈 Forex is now in BinoDex App", "💱 Currency pairs in one tap", "🌍 World currencies right in Telegram"),
                  ("Currency pairs, options and futures **in one account**, no other platforms needed.",
                   "Open trades **on the major currency pairs** right from the chat.",
                   "A new market in BinoDex App: **Forex**, on the same balance as options."),
                  ("Major currency pairs in one list", "Go long or short", "One balance for every market",
                   "Your trade history always at hand", "Copy trading works on Forex too"),
                  (("Forex trading", "is here"), ("Major pairs,", "one tap away"), ("Trade the world's", "currencies")),
                  "⚡ Open Forex", "forex"),
            _pool(("📊 Futures: trade both ways", "🚀 Futures in BinoDex App", "⚡ Long or short? Your call"),
                  ("Price up or down, you can open a position **either way**.",
                   "Futures in the same account, on **the same balance** as every other market.",
                   "Open long and short positions **without leaving Telegram**."),
                  ("Long and short in a couple of taps", "Positions and history on one screen", "Same account, same balance",
                   "Trades on a rise or a fall in price", "Copy trading works on futures too"),
                  (("Futures,", "both ways"), ("Go long.", "Go short."), ("Futures", "made simple")),
                  "⚡ Open Futures", "futures"),
            _pool(("⚡ Digital options in 3 taps", "🎯 Up or down? Your call", "📈 Options in BinoDex App"),
                  ("Pick an asset, **a direction and an expiry**, and the trade is open.",
                   "The simplest way to trade: **one call**, a clear expiry and the result in your history.",
                   "Options open **right inside Telegram**, no separate terminal."),
                  ("Up or down: you decide", "Expiry of your choice", "The result lands in your history",
                   "A clear result for every trade", "Try it on the demo account"),
                  (("Digital options", "in 3 taps"), ("Up or down?", "Your call."), ("Options", "made simple")),
                  "⚡ Open options", "options"),
            _pool(("🌍 Predictions: trade event outcomes", "🔮 A new market: Predictions", "🎯 Pick the outcome you believe in"),
                  ("A new market in BinoDex App: pick the outcome you **believe in** and open a position.",
                   "Trade **real-world event outcomes** in the same account as every other market."),
                  ("Markets on real events", "A clear choice of outcome", "All in one account",
                   "Positions and history on one screen"),
                  (("Trade the", "outcome"), ("Predict.", "Trade."), ("Event markets", "are here")),
                  "⚡ Open Predictions", "predict"),
        ),
    },
    "mini_app": {
        RU: (_pool(
            ("📱 Весь трейдинг в одном чате", "⚡ Четыре рынка. Одно приложение.", "🚀 BinoDex App прямо в Telegram",
             "💎 Трейдинг, который всегда под рукой"),
            ("Графики, сделки, пополнение и вывод **в одном тапе от переписки**. Никаких отдельных приложений.",
             "Опционы, Forex, фьючерсы и Predictions **в одном аккаунте** внутри Telegram.",
             "Откройте BinoDex App **прямо из чата**: всё для торговли уже на месте."),
            ("Опционы, Forex, фьючерсы и Predictions", "Копитрейдинг и автотрейд", "Поддержка прямо в боте",
             "Один баланс для всех рынков", "Пополнение и вывод в пару касаний", "Демо-счёт для первых шагов"),
            (("Your trading app", "inside Telegram"), ("Four markets.", "One app."), ("Trading,", "always at hand")),
            "⚡ Открыть BinoDex App"),
            _pool(
            ("🚀 Начните с демо-счёта", "🎮 Сначала потренируйтесь", "🧠 Учитесь на демо, торгуйте с уверенностью"),
            ("Попробуйте все рынки на **учебном балансе**: те же графики и сделки, что на реальном счёте.",
             "Демо-счёт открывается **сразу после регистрации**: тренируйтесь, сколько нужно."),
            ("Все разделы открыты сразу", "Ничем не рискуете, пока учитесь", "Перейти на реальный счёт можно в любой момент",
             "Те же графики, что на реальном счёте", "Автотрейд тоже работает на демо"),
            (("Practice first,", "go live later"), ("Start with", "the demo"), ("Learn the ropes", "risk-free")),
            "⚡ Открыть демо")),
        EN: (_pool(
            ("📱 All your trading in one chat", "⚡ Four markets. One app.", "🚀 BinoDex App right inside Telegram",
             "💎 Trading that's always at hand"),
            ("Charts, trades, deposits and withdrawals **one tap from your chats**. No separate apps.",
             "Options, Forex, futures and Predictions **in one account** inside Telegram.",
             "Open BinoDex App **right from the chat**: everything for trading is already there."),
            ("Options, Forex, futures and Predictions", "Copy trading and autotrading", "Support right in the bot",
             "One balance for every market", "Deposits and withdrawals in a couple of taps", "A demo account for your first steps"),
            (("Your trading app", "inside Telegram"), ("Four markets.", "One app."), ("Trading,", "always at hand")),
            "⚡ Open BinoDex App"),
            _pool(
            ("🚀 Start with the demo account", "🎮 Practice first", "🧠 Learn on demo, trade with confidence"),
            ("Try every market on a **practice balance**: the same charts and trades as the real account.",
             "The demo account opens **right after sign-up**: practise as long as you need."),
            ("Every section open right away", "Nothing at stake while you learn", "Switch to a real account whenever you like",
             "The same charts as the real account", "Autotrading works on demo too"),
            (("Practice first,", "go live later"), ("Start with", "the demo"), ("Learn the ropes", "risk-free")),
            "⚡ Open the demo")),
    },
    "autotrade": {
        RU: (_pool(
            ("🤖 Бот торгует, вы наблюдаете", "🚀 Автотрейд в пару касаний", "⚡ Включите автопилот", "🧠 Автотрейд на демо-счёте"),
            ("Включите автотрейд на демо-счёте и смотрите, как бот **сам открывает и закрывает сделки**.",
             "Запустите бота на **учебном балансе** и пройдите весь путь сделки: от входа до закрытия.",
             "Пока вы заняты своими делами, **бот ведёт сделки** на демо-счёте."),
            ("Выберите пару", "Задайте сумму сделки", "Каждая сделка видна в истории", "Запуск без сложных настроек",
             "Работает на учебном балансе"),
            (("Autotrade", "on autopilot"), ("Let the bot", "trade for you"), ("Sit back,", "watch it trade")),
            "🚀 Запустить автотрейд"),),
        EN: (_pool(
            ("🤖 The bot trades, you watch", "🚀 Autotrade in a couple of taps", "⚡ Switch on autopilot", "🧠 Autotrade on the demo account"),
            ("Turn on autotrade on the demo account and watch the bot **open and close trades by itself**.",
             "Run the bot on a **practice balance** and follow a trade from entry to close.",
             "While you get on with your day, **the bot runs trades** on the demo account."),
            ("Pick a pair", "Set the trade amount", "Every trade shows in your history", "No complex setup",
             "Runs on a practice balance"),
            (("Autotrade", "on autopilot"), ("Let the bot", "trade for you"), ("Sit back,", "watch it trade")),
            "🚀 Launch autotrade"),),
    },
    "withdraw": {
        RU: (_pool(
            ("💸 Вывод средств прямо в Telegram", "💸 Ваши выводы под контролем", "⚡ Вывод в пару касаний",
             "💰 Вывести средства? Это просто"),
            ("Оформите вывод в BinoDex App **за пару касаний**: сумма и условия видны до подтверждения.",
             "Все заявки на вывод собраны **в истории кабинета**: видно статус каждой.",
             "Форма вывода открывается **прямо из Telegram**, без отдельного сайта."),
            ("Форма вывода в один тап", "Реквизиты и сумма до подтверждения", "Статус заявки всегда в истории",
             "Новая заявка из того же раздела", "Поддержка прямо в боте"),
            (("Withdraw", "in one tap"), ("Your withdrawals,", "under control"), ("Cash out,", "the easy way")),
            "💸 Открыть вывод"),),
        EN: (_pool(
            ("💸 Withdrawals right in Telegram", "💸 Your withdrawals, under control", "⚡ Withdraw in a couple of taps",
             "💰 Want to withdraw? It's simple"),
            ("Request a withdrawal in BinoDex App **in a couple of taps**: amount and terms are shown before you confirm.",
             "Every withdrawal request is **in your account history**, with the status of each.",
             "The withdrawal form opens **right from Telegram**, no separate website."),
            ("The withdrawal form in one tap", "Details and amount before you confirm", "Request status always in your history",
             "A new request from the same section", "Support right in the bot"),
            (("Withdraw", "in one tap"), ("Your withdrawals,", "under control"), ("Cash out,", "the easy way")),
            "💸 Open withdrawals"),),
    },
    "referral": {
        RU: (_pool(
            ("🎁 Приглашайте друзей и получайте Минты", "🔥 Делитесь BinoDex App с друзьями", "💎 Ваша ссылка приносит Минты",
             "🚀 Торгуйте вместе с друзьями", "🎁 Друзья в BinoDex App, Минты у вас"),
            ("Поделитесь личной ссылкой: после **первого подтверждённого пополнения** друга вам начислят Минты.",
             "Друг начинает с **демо-счёта**, а вы получаете Минты после его первого подтверждённого пополнения.",
             "Расскажите друзьям о BinoDex App: за каждого, кто **пополнит счёт**, вам начислят Минты."),
            ("Личная ссылка в один тап", "Награда за каждого друга с пополнением", "Условия программы в разделе приглашений",
             "Друг осваивается на демо-счёте", "Минты приходят на ваш баланс"),
            (("Invite friends,", "earn Mints"), ("Share the app,", "get rewarded"), ("Better", "together")),
            "🎁 Пригласить друзей"),),
        EN: (_pool(
            ("🎁 Invite friends and earn Mints", "🔥 Share BinoDex App with friends", "💎 Your link earns you Mints",
             "🚀 Trade together with friends", "🎁 Friends in BinoDex App, Mints for you"),
            ("Share your personal link: after a friend's **first confirmed deposit** you get Mints.",
             "Your friend starts on the **demo account**, and you get Mints after their first confirmed deposit.",
             "Tell your friends about BinoDex App: for everyone who **funds their account**, you get Mints."),
            ("Your personal link in one tap", "A reward for every friend who deposits", "Program terms in the referral section",
             "Your friend learns on the demo account", "Mints land in your balance"),
            (("Invite friends,", "earn Mints"), ("Share the app,", "get rewarded"), ("Better", "together")),
            "🎁 Invite friends"),),
    },
}
TOPICS = frozenset({*POOLS, "deposit"})
KINDS = {"copy": "copy_guide", "markets": "market_grid", "mini_app": "mini_app", "autotrade": "autotrade",
         "deposit": "deposit", "withdraw": "withdraw", "referral": "referral"}
VISUALS = {"copy_guide": "traders", "market_grid": "chart", "mini_app": "phone", "autotrade": "bot",
           "deposit": "wallet", "withdraw": "withdraw", "referral": "invite", "feature": "chart"}


def seed_for(*parts) -> int:
    return zlib.crc32(":".join(map(str, parts)).encode()) & 0x7FFFFFFF


def text_of(variant: Variant) -> str:
    bullets = "\n".join(f"✅ {line}" for line in variant.bullets)
    return f"{variant.emoji} {variant.title}\n\n{variant.lead}\n\n{bullets}"


def _wording(pool: Pool, number: int):
    """The ``number``-th wording of a pool. Consecutive numbers walk through every combination of
    title, lead and ordered bullets before any text comes back (hundreds to thousands per pool)."""
    orders = list(permutations(range(len(pool.bullets)), 3))
    total = len(pool.titles) * len(pool.leads) * len(orders)
    step = next(k for k in range(7919, 7919 + total + 2) if gcd(k, total) == 1)
    index = number * step % total
    index, title = divmod(index, len(pool.titles))
    order, lead = divmod(index, len(pool.leads))
    bullets = "\n".join(f"✅ {pool.bullets[i]}" for i in orders[order])
    return f"{pool.titles[title]}\n\n{pool.leads[lead]}\n\n{bullets}", pool.banners[number % len(pool.banners)]


# Adjacent editions change composition, even when a fixed slot keeps the same subject all week.
_ART_DIRECTION = (
    ("classic", "scene"), ("studio", "scene"), ("glass", "duet"), ("studio", "closeup"),
    ("glass", "panorama"), ("studio", "scene"), ("classic", "closeup"), ("glass", "cascade"),
    ("studio", "wide"), ("glass", "split"), ("studio", "scene"), ("glass", "fan"),
)


def art_direction(edition):
    cycle, position = divmod(edition, len(_ART_DIRECTION))
    artwork, composition = _ART_DIRECTION[position]
    variants = [i for i, (family, _) in enumerate(_ART_DIRECTION) if family == artwork]
    return {"artwork": artwork, "composition": composition, "art_variant": cycle * len(variants) + variants.index(position)}


def campaign(topic: str, language: str, edition: int) -> Campaign | None:
    """The post for ``topic``: ``edition`` picks the wording, and every edition has its own banner."""
    if topic == "deposit" and language in reference_copy.DEPOSIT_STORIES:
        # Scenario-led deposit stories: each gives the reader a reason to fund the account.
        stories = reference_copy.DEPOSIT_STORIES[language]
        next_step, story = divmod(edition, len(stories))
        banner, title, lead = stories[story]
        detail, action = reference_copy.edition_blocks(next_step, *reference_copy.DEPOSIT_NEXT[language])
        main, _, accent = banner.rpartition(" ")
        variant = Variant("💰", title, lead, (detail, f"{action} 👇"),
                          (main, accent), LABELS["deposit"][language == "en"])
        text, button, mode = text_of(variant), variant.button, variant.mode
    else:
        pools = POOLS.get(topic, {}).get(language)
        if not pools:
            return None
        pool = pools[edition % len(pools)]
        text, (main, accent) = _wording(pool, edition // len(pools))
        button, mode = pool.button, pool.mode
    kind = KINDS[topic]
    rich = {"style": "post", "visual": VISUALS[kind], "seed": seed_for(topic, language, edition), "edition": edition}
    direction = art_direction(edition)
    if direction["artwork"] == "studio":
        scenes = STUDIO_LIBRARY[kind]
        direction["studio_scene"] = scenes[direction["art_variant"] % len(scenes)]
    rich.update(direction)
    rich["layout"] = ("checklist", "quote", "compact")[edition % 3]
    if mode:
        rich["mode"] = mode
    return Campaign(kind, language, main, accent, "", text, button, None, rich=rich)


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


def caption_html(text: str, *, premium: bool = False, layout: str | None = None) -> str:
    """Owner text → Telegram HTML: bold first line (after its emoji), ``**bold**``, premium glyphs."""
    first, newline, rest = text.partition("\n")
    first = first.replace("**", "")
    lead = re.match(r"^(\W{1,3}?)\s+(?=\w)", first)
    if lead and not lead[1].isspace():
        heading = f"{escape(lead[1], quote=False)} <b>{escape(first[lead.end():], quote=False)}</b>"
    else:
        heading = f"<b>{escape(first, quote=False)}</b>"
    body = _BOLD.sub(lambda m: f"<b>{m[1]}</b>", escape(rest, quote=False))
    if layout == "quote" and body.lstrip():
        lead, paragraph, notes = body.lstrip().partition("\n\n")
        body = f"\n<blockquote>{lead}</blockquote>{paragraph}{notes}"
    elif layout == "compact":
        body = re.sub(r"(?m)^✅ ", "• ", body)
    html = heading + newline + body
    if premium:
        from bot.services.channel_copy import premium as with_premium
        html = with_premium(html)
    return html


def plain(text: str) -> str:
    return text.replace("**", "")
