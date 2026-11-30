"""Live Hall copy (ru for CIS locales, en elsewhere). Points only, no profit promises."""
from __future__ import annotations

from bot.league.texts import lang_of

TEXTS = {
    "ru": {
        "inline_title": "🏟 Живой зал: {name}",
        "inline_desc": "Сообщение-приложение: весь чат торгует командой против MINT AI и других чатов",
        "draft": "🏟 <b>Живой зал · {name}</b>\n\n"
                 "Этот чат станет командой. Каждые 90 секунд у всех залов мира одна пара и реальная котировка: "
                 "голосуйте ⬆️ или ⬇️, решает большинство. Против вас MINT AI и тысячи других чатов.\n\n"
                 "Без денег и без риска: только очки зала.",
        "btn_start": "▶️ Запустить зал",
        "btn_resume": "▶️ Продолжить",
        "btn_up": "⬆️ Вверх · {n}", "btn_down": "⬇️ Вниз · {n}",
        "btn_challenge": "⚔️ Вызвать другой чат", "btn_open": "🤖 MINT",
        "head": "🏟 <b>Живой зал · {name}</b>",
        "pair": "{symbol} · <code>{price}</code>",
        "pair_noprice": "{symbol} · котировка обновляется…",
        "vote": "🗳 Голосование: <b>{left} сек</b>\n⬆️ {up} · ⬇️ {down} → {verdict}",
        "verdict_up": "зал идёт <b>ВВЕРХ</b>", "verdict_down": "зал идёт <b>ВНИЗ</b>",
        "verdict_tie": "ничья, нужен ещё голос", "verdict_none": "ждём первый голос",
        "ai_hidden": "🤖 MINT AI раскроет прогноз на старте",
        "run": "🔒 Зал вошёл <b>{arrow}</b> по <code>{entry}</code> · итог через <b>{left} сек</b>\n🤖 MINT AI: {ai}",
        "run_skip": "⏳ Раунд идёт без зала (не было решения) · итог через {left} сек\n🤖 MINT AI: {ai}",
        "res_win": "✅ <b>Зал угадал!</b> {entry} → {exit}",
        "res_loss": "❌ Зал ошибся: {entry} → {exit}",
        "res_draw": "➖ Цена не изменилась: {entry}",
        "res_void": "⚪ Раунд не засчитан: нет котировки",
        "res_tie": "🤝 Прошлый раунд: голоса разделились поровну",
        "ai_right": "MINT AI угадал", "ai_wrong": "MINT AI ошибся",
        "score": "━━━━━━━━━━\n🏆 Неделя зала: <b>{w}–{l}</b>{streak} · обыграли ИИ: {beat}",
        "streak": " · серия 🔥{n}",
        "world": "🌍 Место в мире: <b>#{rank}</b> из {total}",
        "world_none": "🌍 В мировую таблицу зал попадёт после первого раунда",
        "ai_week": "🤖 MINT AI за неделю: {w}–{l}",
        "idle": "⏸ Зал на паузе: три раунда без голосов. Нажмите «Продолжить», чтобы вернуться в игру.",
        "full": "Сейчас открыто максимум живых залов. Попробуйте через минуту.",
        "voted": "Голос принят: {arrow}",
        "late": "Голосование этого раунда закрыто, следующий через {left} сек",
        "board_title": "🌍 <b>Мировая таблица живых залов</b> · неделя {week}",
        "board_row": "{i} {name} — {w}–{l}",
        "board_empty": "Пока ни одного сыгранного раунда. Запусти первый зал: напиши @{bot} зал в любом чате.",
        "board_ai": "\n🤖 MINT AI: {w}–{l}",
        "board_inline_t": "🌍 Мировая таблица залов", "board_inline_d": "Какие чаты сейчас лучшие в мире",
    },
    "en": {
        "inline_title": "🏟 Live Hall: {name}",
        "inline_desc": "A message that is an app: the whole chat trades as a team vs MINT AI and other chats",
        "draft": "🏟 <b>Live Hall · {name}</b>\n\n"
                 "This chat becomes a team. Every 90 seconds every hall in the world gets the same pair and a real quote: "
                 "vote ⬆️ or ⬇️, the majority decides. You play against MINT AI and thousands of other chats.\n\n"
                 "No money, no risk: hall points only.",
        "btn_start": "▶️ Start the hall",
        "btn_resume": "▶️ Resume",
        "btn_up": "⬆️ Up · {n}", "btn_down": "⬇️ Down · {n}",
        "btn_challenge": "⚔️ Challenge another chat", "btn_open": "🤖 MINT",
        "head": "🏟 <b>Live Hall · {name}</b>",
        "pair": "{symbol} · <code>{price}</code>",
        "pair_noprice": "{symbol} · quote updating…",
        "vote": "🗳 Voting: <b>{left}s</b>\n⬆️ {up} · ⬇️ {down} → {verdict}",
        "verdict_up": "the hall goes <b>UP</b>", "verdict_down": "the hall goes <b>DOWN</b>",
        "verdict_tie": "a tie, one more vote needed", "verdict_none": "waiting for the first vote",
        "ai_hidden": "🤖 MINT AI reveals its call at the start",
        "run": "🔒 The hall went <b>{arrow}</b> at <code>{entry}</code> · result in <b>{left}s</b>\n🤖 MINT AI: {ai}",
        "run_skip": "⏳ This round runs without the hall (no decision) · result in {left}s\n🤖 MINT AI: {ai}",
        "res_win": "✅ <b>The hall called it!</b> {entry} → {exit}",
        "res_loss": "❌ The hall missed: {entry} → {exit}",
        "res_draw": "➖ The price did not move: {entry}",
        "res_void": "⚪ Round not counted: no quote",
        "res_tie": "🤝 Last round: the votes split evenly",
        "ai_right": "MINT AI called it", "ai_wrong": "MINT AI missed",
        "score": "━━━━━━━━━━\n🏆 Hall week: <b>{w}–{l}</b>{streak} · beat the AI: {beat}",
        "streak": " · streak 🔥{n}",
        "world": "🌍 World rank: <b>#{rank}</b> of {total}",
        "world_none": "🌍 The hall enters the world table after its first round",
        "ai_week": "🤖 MINT AI this week: {w}–{l}",
        "idle": "⏸ The hall is paused: three rounds without votes. Tap “Resume” to play again.",
        "full": "The maximum number of live halls is open right now. Try again in a minute.",
        "voted": "Vote counted: {arrow}",
        "late": "Voting for this round is closed, next one in {left}s",
        "board_title": "🌍 <b>World table of Live Halls</b> · week {week}",
        "board_row": "{i} {name} — {w}–{l}",
        "board_empty": "No rounds played yet. Start the first hall: type @{bot} hall in any chat.",
        "board_ai": "\n🤖 MINT AI: {w}–{l}",
        "board_inline_t": "🌍 World table of halls", "board_inline_d": "Which chats are the best in the world now",
    },
}

ARROWS = {"up": "⬆️", "down": "⬇️"}
WORDS = {"ru": {"up": "ВВЕРХ", "down": "ВНИЗ"}, "en": {"up": "UP", "down": "DOWN"}}


def tr(key: str, lang: str | None = None, **kw) -> str:
    return TEXTS[lang_of(lang)][key].format(**kw)


def arrow_word(direction: str, lang: str | None) -> str:
    return f"{ARROWS[direction]} {WORDS[lang_of(lang)][direction]}"
