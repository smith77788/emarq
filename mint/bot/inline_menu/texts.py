"""Inline-menu copy (ru for CIS locales, en elsewhere).

Honest by construction: real broker payouts, real league standings, no profit
promises and no "wins" from the demo. Every shareable card carries the risk line.
"""
from __future__ import annotations

from bot.league.texts import lang_of

RISK = {"ru": "<i>Торговля связана с риском.</i>", "en": "<i>Trading involves risk.</i>"}

TEXTS: dict[str, dict[str, str]] = {
    "ru": {
        # the button above the results: a personal console
        "console_reg": "💎 {tokens} Минтов · мой MINT",
        "console_new": "🎁 Демо без депозита · {welcome} Минтов",
        "console_pick": "📂 Разделы: зал · раунд · пары · посты",
        # the picker the console opens in the bot (?start=cats)
        "picker": "<b>Что отправить в чат?</b>\n\n"
                  "Выберите раздел: вы вернётесь в нужный чат, и там откроется список готовых карточек. "
                  "Ничего не уйдёт, пока вы сами не нажмёте на карточку.",
        "cat_hall": "🏟 Живой зал", "cat_round": "🌍 Мировой раунд", "cat_pairs": "💱 Пары и выплаты",
        "cat_posts": "📣 Готовые посты", "cat_menu": "✨ Разделы MINT",
        "btn_home": "🏠 Главное меню",
        # pairs
        "pair_title": "{symbol} · выплата {payout}%",
        "pair_desc": "{kind} · отправить карточку пары в чат",
        "pair_card": "💱 <b>{symbol}</b>\nВыплата брокера сейчас: <b>{payout}%</b>\n\n"
                     "MINT AUTOBOT сам анализирует эту пару (тренд, MACD, RSI) и входит в сделки за тебя. "
                     "Попробуй на демо, без депозита.\n{risk}",
        "kind_currency": "Валютная пара", "kind_crypto": "Криптовалюта", "kind_commodity": "Сырьё",
        "kind_stock": "Акция", "kind_index": "Индекс", "kind_other": "Актив",
        "btn_try": "🤖 Попробовать на демо", "btn_more_pairs": "🔎 Другие пары",
        "qf_top": "🔥 Топ выплаты", "qf_otc": "🌙 OTC 24/7", "qf_fx": "💱 Валюты", "qf_crypto": "₿ Крипто",
        "qf_desc": "Подборка · нажмите, чтобы отправить другу",
        "qf_card": "<b>{label}</b>\n\n{lines}\n\nВыплаты брокера на сейчас. MINT AUTOBOT торгует эти пары сам.\n{risk}",
        "btn_show": "🔎 Показать в чате",
        # posts
        "p_short_t": "🤖 Коротко о MINT", "p_short_d": "Одним абзацем: что это и как начать",
        "p_short": "🤖 <b>MINT AUTOBOT: AI-автотрейдер прямо в Telegram</b>\n\n"
                   "Бот сам сканирует рынок Binodex и входит в сделки. Начни на демо: {welcome} Минтов "
                   "на старте, без депозита.\n{risk}",
        "p_how_t": "🧠 Как работает автобот", "p_how_d": "Скан → паттерн → вход → результат",
        "p_how": "🧠 <b>Как работает MINT AUTOBOT</b>\n\n"
                 "1. Сканирует пары и выплаты брокера.\n2. Ищет паттерн: тренд, MACD, RSI.\n"
                 "3. Сам входит в сделку на выбранной экспирации.\n4. Показывает результат каждой сделки.\n\n"
                 "Всё в Telegram, начать можно на демо.\n{risk}",
        "p_dare_t": "🌍 Вызов: кто точнее ИИ?", "p_dare_d": "Позвать друга в Мировой раунд",
        "p_dare": "🌍 <b>Кто точнее предскажет курс за 60 секунд: ты, я или MINT AI?</b>\n\n"
                  "Каждые 5 минут у всех одна пара и реальная котировка. Без денег и без риска, "
                  "только прогноз и таблица недели.",
        "btn_play": "🌍 Сыграть раунд", "btn_open": "🤖 Открыть MINT",
        # sections
        "s_rank_t": "🏆 Моё место недели: #{rank}", "s_rank_d": "Похвастаться результатом в Мировом раунде",
        "s_rank": "🏆 <b>Я на #{rank} месте Мирового раунда MINT</b>\n"
                  "Неделя {week}: {points} очк. за прогнозы по реальной котировке.\n\nСможешь выше? 👇",
        "s_demo_t": "🎁 Демо без депозита", "s_demo_d": "{welcome} Минтов на старте, без риска",
        "s_demo": "🎁 <b>Демо MINT AUTOBOT без депозита</b>\n\n"
                  "После регистрации {welcome} Минтов: смотри, как автобот торгует, ничего не вкладывая.\n{risk}",
        "s_group_t": "👥 Лига для вашего чата", "s_group_d": "Добавить MINT в группу и соревноваться чатами",
        "s_group": "👥 <b>Лига чатов MINT</b>\n\nДобавь бота в групповой чат и напиши /league: "
                   "участники попадут в общую таблицу, чаты соревнуются между собой.",
        "btn_add_group": "👥 Добавить в группу",
        "s_safe_t": "🛡 Как отличить нас от подделок", "s_safe_d": "Официальный бот и правила безопасности",
        "s_safe": "🛡 <b>Официальный бот MINT: @{bot}</b>\n\n"
                  "• Пополнение и вывод только внутри бота, через окно Binodex.\n"
                  "• Мы не просим перевести деньги в личку и не спрашиваем пароли.\n"
                  "• Пишут «от MINT» с другого аккаунта? Это не мы.",
        "s_faq_t": "❓ Ответы на частые вопросы", "s_faq_d": "Регистрация, демо, пополнение, вывод",
        "s_faq": "❓ <b>MINT AUTOBOT: коротко</b>\n\n"
                 "• Регистрация на Binodex прямо в боте.\n• Демо: Минты на старте, без депозита.\n"
                 "• Пополнение и вывод через окно Binodex в боте.\n• Подробный FAQ — в главном меню бота.\n{risk}",
        "nothing_t": "Ничего не нашли", "nothing_d": "Попробуйте: раунд, пары, otc, eur, топ, посты, разделы",
    },
    "en": {
        "console_reg": "💎 {tokens} Mints · my MINT",
        "console_new": "🎁 Demo, no deposit · {welcome} Mints",
        "console_pick": "📂 Sections: hall · round · pairs · posts",
        "picker": "<b>What to send to the chat?</b>\n\n"
                  "Pick a section: you go back to the chat and a list of ready cards opens there. "
                  "Nothing is sent until you tap a card yourself.",
        "cat_hall": "🏟 Live Hall", "cat_round": "🌍 World Round", "cat_pairs": "💱 Pairs & payouts",
        "cat_posts": "📣 Ready posts", "cat_menu": "✨ MINT sections",
        "btn_home": "🏠 Main menu",
        "pair_title": "{symbol} · payout {payout}%",
        "pair_desc": "{kind} · send the pair card to a chat",
        "pair_card": "💱 <b>{symbol}</b>\nBroker payout right now: <b>{payout}%</b>\n\n"
                     "MINT AUTOBOT analyses this pair (trend, MACD, RSI) and enters trades for you. "
                     "Try it on demo, no deposit.\n{risk}",
        "kind_currency": "Currency pair", "kind_crypto": "Crypto", "kind_commodity": "Commodity",
        "kind_stock": "Stock", "kind_index": "Index", "kind_other": "Asset",
        "btn_try": "🤖 Try it on demo", "btn_more_pairs": "🔎 More pairs",
        "qf_top": "🔥 Top payouts", "qf_otc": "🌙 OTC 24/7", "qf_fx": "💱 Currencies", "qf_crypto": "₿ Crypto",
        "qf_desc": "A set · tap to send it to a friend",
        "qf_card": "<b>{label}</b>\n\n{lines}\n\nBroker payouts right now. MINT AUTOBOT trades these pairs itself.\n{risk}",
        "btn_show": "🔎 Show in chat",
        "p_short_t": "🤖 MINT in short", "p_short_d": "One paragraph: what it is and how to start",
        "p_short": "🤖 <b>MINT AUTOBOT: an AI auto-trader right in Telegram</b>\n\n"
                   "The bot scans the Binodex market and enters trades itself. Start on demo: {welcome} Mints "
                   "to begin, no deposit.\n{risk}",
        "p_how_t": "🧠 How the autobot works", "p_how_d": "Scan → pattern → entry → result",
        "p_how": "🧠 <b>How MINT AUTOBOT works</b>\n\n"
                 "1. Scans pairs and broker payouts.\n2. Looks for a pattern: trend, MACD, RSI.\n"
                 "3. Enters the trade at the chosen expiry.\n4. Shows the result of every trade.\n\n"
                 "All inside Telegram, and you can start on demo.\n{risk}",
        "p_dare_t": "🌍 Dare: who beats the AI?", "p_dare_d": "Invite a friend to the World Round",
        "p_dare": "🌍 <b>Who calls the price better in 60 seconds: you, me or MINT AI?</b>\n\n"
                  "Every 5 minutes everyone gets the same pair and a real quote. No money, no risk, "
                  "just your call and the weekly table.",
        "btn_play": "🌍 Play a round", "btn_open": "🤖 Open MINT",
        "s_rank_t": "🏆 My place this week: #{rank}", "s_rank_d": "Show off your World Round result",
        "s_rank": "🏆 <b>I'm #{rank} in the MINT World Round</b>\n"
                  "Week {week}: {points} pts for calls on the real quote.\n\nCan you climb higher? 👇",
        "s_demo_t": "🎁 Demo, no deposit", "s_demo_d": "{welcome} Mints to start, no risk",
        "s_demo": "🎁 <b>MINT AUTOBOT demo, no deposit</b>\n\n"
                  "After sign-up you get {welcome} Mints: watch the autobot trade without putting anything in.\n{risk}",
        "s_group_t": "👥 A league for your chat", "s_group_d": "Add MINT to a group and compete as chats",
        "s_group": "👥 <b>MINT chat leagues</b>\n\nAdd the bot to a group chat and type /league: "
                   "members join a shared table and chats compete with each other.",
        "btn_add_group": "👥 Add to a group",
        "s_safe_t": "🛡 How to spot fakes", "s_safe_d": "The official bot and safety rules",
        "s_safe": "🛡 <b>The official MINT bot: @{bot}</b>\n\n"
                  "• Deposits and withdrawals only inside the bot, through the Binodex window.\n"
                  "• We never ask you to send money in DMs and never ask for passwords.\n"
                  "• Someone writes “from MINT” from another account? That's not us.",
        "s_faq_t": "❓ Frequent questions", "s_faq_d": "Sign-up, demo, deposit, withdrawal",
        "s_faq": "❓ <b>MINT AUTOBOT in short</b>\n\n"
                 "• Binodex sign-up right in the bot.\n• Demo: Mints to start, no deposit.\n"
                 "• Deposit and withdrawal through the Binodex window in the bot.\n"
                 "• The full FAQ is in the bot's main menu.\n{risk}",
        "nothing_t": "Nothing found", "nothing_d": "Try: round, pairs, otc, eur, top, posts, sections",
    },
}


def tr(key: str, lang: str | None = None, **kw) -> str:
    code = lang_of(lang)
    kw.setdefault("risk", RISK[code])
    return TEXTS[code][key].format(**kw)
