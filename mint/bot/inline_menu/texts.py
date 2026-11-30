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


# ─────────────────────────── the 25 upgrades ───────────────────────────
TEXTS["ru"].update({
    # pair cards with a live chart
    "pair_card_live": "💱 <b>{symbol}</b> · <code>{price}</code> ({change}% {tf})\nВыплата брокера сейчас: <b>{payout}%</b>\n\n"
                      "MINT AUTOBOT сам анализирует эту пару (тренд, MACD, RSI) и входит в сделки за тебя. "
                      "Попробуй на демо, без депозита.\n{risk}",
    "pair_title_live": "{symbol} · {price} ({change}%) · выплата {payout}%",
    "btn_refresh": "🔄 Обновить", "btn_fav": "⭐", "btn_ai": "🤖 Прогноз ИИ",
    "fav_on": "⭐ {symbol} в избранном. Найдёте по запросу «избранное».", "fav_off": "Убрано из избранного: {symbol}",
    "refreshed": "График обновлён",
    "tf": {"1m": "за час", "5m": "за 5 ч", "15m": "за 15 ч", "1h": "за 60 ч"},
    "chart_chip": "Выплата {p}%", "chart_foot": "Реальная котировка Binodex",
    # MINT AI live card
    "ai_t": "🤖 Прогноз MINT AI: {symbol} {arrow}", "ai_d": "Живая карточка: через минуту сама покажет, угадал ли ИИ",
    "ai_head": "🤖 <b>MINT AI · {symbol}</b>\nПрогноз на 60 сек: <b>{arrow}</b>\nВход: <code>{entry}</code>{rsi}",
    "ai_rsi": " · RSI {rsi}",
    "ai_wait": "⏳ Итог в {at} (Киев) появится прямо здесь",
    "ai_win": "✅ <b>MINT AI угадал:</b> {entry} → {exit}", "ai_loss": "❌ <b>MINT AI ошибся:</b> {entry} → {exit}",
    "ai_draw": "➖ Цена не изменилась: {entry}", "ai_void": "⚪ Не засчитано: нет котировки",
    "ai_votes": "Чат: 👍 согласны {a} · 👎 против {b}",
    "ai_against_right": "Правы против ИИ: {b} 🎯",
    "ai_acc": "🎯 Точность MINT AI сегодня: {w} из {n}", "ai_acc_none": "🎯 Точность MINT AI сегодня: ещё нет итогов",
    "btn_agree": "👍 Согласен · {n}", "btn_against": "👎 Против · {n}", "btn_new_ai": "🤖 Новый прогноз",
    "ai_voted": "Голос принят", "ai_closed": "Прогноз уже закрыт",
    "ai_none_t": "MINT AI сейчас без сигнала", "ai_none_d": "Мало свечей или нет котировки. Попробуйте через минуту",
    "arrow_up": "⬆️ ВВЕРХ", "arrow_down": "⬇️ ВНИЗ",
    # movers, sessions
    "mv_up": "🚀 Растут за час", "mv_down": "📉 Падают за час",
    "mv_card": "<b>{label}</b>\n\n{lines}\n\nРеальные котировки Binodex, изменение за последний час.\n{risk}",
    "mv_desc": "Подборка по реальным котировкам · отправить в чат",
    "ses_t": "🕐 Какие биржи открыты сейчас", "ses_d": "Сидней, Токио, Лондон, Нью-Йорк · OTC 24/7",
    "ses_card": "🕐 <b>Торговые сессии сейчас</b>\n\n{lines}\n\n🌙 OTC-пары в MINT торгуются 24/7.",
    "ses_open": "🟢 {city}: открыта до {until}", "ses_closed": "⚪ {city}: закрыта, откроется {at}",
    "cities": {"sydney": "Сидней", "tokyo": "Токио", "london": "Лондон", "newyork": "Нью-Йорк"},
    "ses_time": "{hm} по Киеву",
    # league cards
    "top_t": "🏆 Топ-10 Мирового раунда", "top_d": "Таблица недели по реальным прогнозам",
    "top_card": "🏆 <b>Мировой раунд MINT · топ-10</b>\nНеделя {week}\n\n{lines}",
    "top_row": "{i} {name} — {points} из {resolved}", "top_empty": "Пока никто не сыграл. Будь первым 👇",
    "vs_t": "🤖 Люди против MINT AI", "vs_d": "Счёт за сегодня по реальной котировке",
    "vs_card": "🤖 <b>Люди против MINT AI · сегодня</b>\n\nЛюди: {h}\nMINT AI: {a}\n\nСможешь точнее ИИ? 👇",
    "vs_pct": "<b>{pct}%</b> верных ({n})", "vs_none": "ещё нет итогов",
    "lg_t": "👥 Лиги чатов", "lg_d": "Какие групповые чаты сильнее",
    "lg_card": "👥 <b>Лиги чатов MINT</b> · неделя {week}\n\n{lines}\n\nДобавь бота в свой чат и напиши /league.",
    "lg_row": "{i} {title} — {points} очк. · {members} уч.", "lg_empty": "Ни одной лиги в таблице. Твой чат может стать первым.",
    "me_t": "📊 Моя статистика", "me_d": "Прогнозы недели: точность и место",
    "me_card": "📊 <b>Моя неделя в Мировом раунде</b>\n\nВерных: <b>{points}</b> из {resolved} ({pct}%)\nМесто: #{rank}\nПрогнозов сегодня: {today}",
    "me_none": "📊 <b>Моя неделя в Мировом раунде</b>\n\nЕщё ни одного итога на этой неделе. Сыграй раунд 👇",
    "inv_t": "🎁 Моё приглашение", "inv_d": "Личная ссылка · приглашено {invited}, зарегистрировались {joined}",
    "inv_card": "🎁 <b>Приглашаю в MINT AUTOBOT</b>\n\nПо моей ссылке на старте {welcome} Минтов на демо, без депозита.\n{risk}",
    # calculator, digest, help, popular
    "calc_t": "🧮 ${stake} при выплате {payout}%", "calc_d": "Верный прогноз +${win} · неверный −${stake}",
    "calc_card": "🧮 <b>Калькулятор выплаты</b>\n\nСтавка: <b>${stake}</b> · выплата {payout}%\n"
                 "✅ Прогноз верный: <b>+${win}</b> (вернётся ${back})\n❌ Прогноз неверный: <b>−${stake}</b>\n\n"
                 "Выплата меньше 100%: чтобы выйти в плюс, нужно угадывать больше {be}% сделок.\n{risk}",
    "dg_t": "📰 Дайджест рынка", "dg_d": "Выплаты, движения за час, точность ИИ — одной карточкой",
    "dg_card": "📰 <b>Дайджест MINT · {hm}</b>\n\n<b>Топ выплат</b>\n{top}\n\n<b>За час</b>\n{moves}\n\n{ai}\n\n{risk}",
    "dg_nomoves": "Котировки обновляются",
    "help_t": "💡 Как пользоваться меню", "help_d": "Примеры запросов: зал, eur 5м, 100 92, избранное",
    "help_card": "💡 <b>@{bot} в любом чате</b>\n\n"
                 "• <code>@{bot} зал</code> — живой зал: чат торгует командой\n"
                 "• <code>@{bot} eur 5м</code> — график пары, таймфрейм 1м/5м/15м/1ч\n"
                 "• <code>@{bot} ии btc</code> — живой прогноз MINT AI\n"
                 "• <code>@{bot} евро</code>, <code>биткоин</code>, <code>золото</code> — поиск по-русски\n"
                 "• <code>@{bot} растут</code> / <code>падают</code> — движения за час\n"
                 "• <code>@{bot} 100 92</code> — калькулятор выплаты\n"
                 "• <code>@{bot} избранное</code>, <code>недавние</code>, <code>дайджест</code>, <code>сессии</code>",
    "pop_t": "🔥 Популярное", "pop_d": "Что чаще всего отправляют",
    "fav_empty_t": "⭐ Избранное пусто", "fav_empty_d": "Нажмите ⭐ на карточке пары, чтобы добавить",
    "recent_empty_t": "🕘 Недавних пар нет", "recent_empty_d": "Найдите пару: eur, btc, золото",
    "console_rank": "💎 {tokens} Минтов · #{rank} недели · мой MINT", "risk_line": "{risk}",
    "stats_title": "📈 <b>Отправки inline-карточек</b> · 7 дней\n\n{lines}",
    "stats_empty": "За 7 дней отправок не было. Включите /setinlinefeedback в @BotFather, чтобы считать их.",
})
TEXTS["en"].update({
    "pair_card_live": "💱 <b>{symbol}</b> · <code>{price}</code> ({change}% {tf})\nBroker payout right now: <b>{payout}%</b>\n\n"
                      "MINT AUTOBOT analyses this pair (trend, MACD, RSI) and enters trades for you. "
                      "Try it on demo, no deposit.\n{risk}",
    "pair_title_live": "{symbol} · {price} ({change}%) · payout {payout}%",
    "btn_refresh": "🔄 Refresh", "btn_fav": "⭐", "btn_ai": "🤖 AI call",
    "fav_on": "⭐ {symbol} saved. Find it with “favorites”.", "fav_off": "Removed from favorites: {symbol}",
    "refreshed": "Chart refreshed",
    "tf": {"1m": "1h", "5m": "5h", "15m": "15h", "1h": "60h"},
    "chart_chip": "Payout {p}%", "chart_foot": "Real Binodex quote",
    "ai_t": "🤖 MINT AI call: {symbol} {arrow}", "ai_d": "A live card: in a minute it shows whether the AI was right",
    "ai_head": "🤖 <b>MINT AI · {symbol}</b>\n60-second call: <b>{arrow}</b>\nEntry: <code>{entry}</code>{rsi}",
    "ai_rsi": " · RSI {rsi}",
    "ai_wait": "⏳ The result at {at} (Kyiv) appears right here",
    "ai_win": "✅ <b>MINT AI was right:</b> {entry} → {exit}", "ai_loss": "❌ <b>MINT AI was wrong:</b> {entry} → {exit}",
    "ai_draw": "➖ The price did not move: {entry}", "ai_void": "⚪ Not counted: no quote",
    "ai_votes": "Chat: 👍 agree {a} · 👎 against {b}",
    "ai_against_right": "Right against the AI: {b} 🎯",
    "ai_acc": "🎯 MINT AI accuracy today: {w} of {n}", "ai_acc_none": "🎯 MINT AI accuracy today: no results yet",
    "btn_agree": "👍 Agree · {n}", "btn_against": "👎 Against · {n}", "btn_new_ai": "🤖 New call",
    "ai_voted": "Vote counted", "ai_closed": "This call is closed",
    "ai_none_t": "MINT AI has no signal now", "ai_none_d": "Too few candles or no quote. Try again in a minute",
    "arrow_up": "⬆️ UP", "arrow_down": "⬇️ DOWN",
    "mv_up": "🚀 Rising this hour", "mv_down": "📉 Falling this hour",
    "mv_card": "<b>{label}</b>\n\n{lines}\n\nReal Binodex quotes, change over the last hour.\n{risk}",
    "mv_desc": "A set on real quotes · send to a chat",
    "ses_t": "🕐 Which markets are open now", "ses_d": "Sydney, Tokyo, London, New York · OTC 24/7",
    "ses_card": "🕐 <b>Trading sessions now</b>\n\n{lines}\n\n🌙 OTC pairs in MINT trade 24/7.",
    "ses_open": "🟢 {city}: open until {until}", "ses_closed": "⚪ {city}: closed, opens {at}",
    "cities": {"sydney": "Sydney", "tokyo": "Tokyo", "london": "London", "newyork": "New York"},
    "ses_time": "{hm} Kyiv time",
    "top_t": "🏆 World Round top 10", "top_d": "This week's table on real calls",
    "top_card": "🏆 <b>MINT World Round · top 10</b>\nWeek {week}\n\n{lines}",
    "top_row": "{i} {name} — {points} of {resolved}", "top_empty": "Nobody has played yet. Be the first 👇",
    "vs_t": "🤖 Humans vs MINT AI", "vs_d": "Today's score on the real quote",
    "vs_card": "🤖 <b>Humans vs MINT AI · today</b>\n\nHumans: {h}\nMINT AI: {a}\n\nCan you beat the AI? 👇",
    "vs_pct": "<b>{pct}%</b> right ({n})", "vs_none": "no results yet",
    "lg_t": "👥 Chat leagues", "lg_d": "Which group chats are stronger",
    "lg_card": "👥 <b>MINT chat leagues</b> · week {week}\n\n{lines}\n\nAdd the bot to your chat and type /league.",
    "lg_row": "{i} {title} — {points} pts · {members} members", "lg_empty": "No leagues in the table yet. Your chat can be first.",
    "me_t": "📊 My stats", "me_d": "This week's calls: accuracy and rank",
    "me_card": "📊 <b>My World Round week</b>\n\nRight: <b>{points}</b> of {resolved} ({pct}%)\nRank: #{rank}\nCalls today: {today}",
    "me_none": "📊 <b>My World Round week</b>\n\nNo results this week yet. Play a round 👇",
    "inv_t": "🎁 My invitation", "inv_d": "Personal link · invited {invited}, signed up {joined}",
    "inv_card": "🎁 <b>Join me on MINT AUTOBOT</b>\n\nThrough my link you start with {welcome} demo Mints, no deposit.\n{risk}",
    "calc_t": "🧮 ${stake} at {payout}% payout", "calc_d": "Right call +${win} · wrong call −${stake}",
    "calc_card": "🧮 <b>Payout calculator</b>\n\nStake: <b>${stake}</b> · payout {payout}%\n"
                 "✅ Right call: <b>+${win}</b> (you get ${back} back)\n❌ Wrong call: <b>−${stake}</b>\n\n"
                 "The payout is below 100%: to come out ahead you must be right on more than {be}% of trades.\n{risk}",
    "dg_t": "📰 Market digest", "dg_d": "Payouts, hourly moves, AI accuracy in one card",
    "dg_card": "📰 <b>MINT digest · {hm}</b>\n\n<b>Top payouts</b>\n{top}\n\n<b>This hour</b>\n{moves}\n\n{ai}\n\n{risk}",
    "dg_nomoves": "Quotes are updating",
    "help_t": "💡 How to use the menu", "help_d": "Examples: hall, eur 5m, 100 92, favorites",
    "help_card": "💡 <b>@{bot} in any chat</b>\n\n"
                 "• <code>@{bot} hall</code> — Live Hall: the chat trades as a team\n"
                 "• <code>@{bot} eur 5m</code> — pair chart, timeframe 1m/5m/15m/1h\n"
                 "• <code>@{bot} ai btc</code> — a live MINT AI call\n"
                 "• <code>@{bot} euro</code>, <code>bitcoin</code>, <code>gold</code> — plain-word search\n"
                 "• <code>@{bot} rising</code> / <code>falling</code> — hourly moves\n"
                 "• <code>@{bot} 100 92</code> — payout calculator\n"
                 "• <code>@{bot} favorites</code>, <code>recent</code>, <code>digest</code>, <code>sessions</code>",
    "pop_t": "🔥 Popular", "pop_d": "What gets sent most",
    "fav_empty_t": "⭐ No favorites yet", "fav_empty_d": "Tap ⭐ on a pair card to add one",
    "recent_empty_t": "🕘 No recent pairs", "recent_empty_d": "Find a pair: eur, btc, gold",
    "console_rank": "💎 {tokens} Mints · #{rank} this week · my MINT", "risk_line": "{risk}",
    "stats_title": "📈 <b>Inline card sends</b> · 7 days\n\n{lines}",
    "stats_empty": "No sends in 7 days. Turn on /setinlinefeedback in @BotFather to count them.",
})


def raw(key: str, lang: str | None = None):
    """A non-string entry (a dict of labels) for the user's language."""
    return TEXTS[lang_of(lang)][key]
