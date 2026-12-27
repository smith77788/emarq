"""Livelier wording for result posts: a hook line and a call to try the bot around the SAME facts.

The figures stay exactly as the caption built them from the chosen trades (net, counts, win rate,
the «выбранные сделки: N из M» note, the risk line). Only two lines change from variant to variant:

* a hook on top (no digits: a number in it could disagree with the card), and
* the «👇 …» call to try the bot on demo.

Both come from the AI (same provider as Profit Studio / inline trade posts) when it answers in time
and passes the checks of ``trade_posts.clean_line`` (no digits, links, promises of income, «гарантия»,
«без риска», deposits …); otherwise from the fixed pools below. A red result never gets a fire hook.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import secrets

logger = logging.getLogger(__name__)

RESULT_KINDS = ("series", "today", "daystats", "daytrades", "weekstats")
AI_WAIT_S = 8.0
_POSITIVE = re.compile(r"\+\$\d")

HOOKS = {
    ("ru", True): (
        "Вот это заход! Смотри, как закрылась серия 🔥",
        "Рынок дал момент, и бот его не упустил 🚀",
        "Сделки закрыты, итог на экране ⚡",
        "Без лишних слов: результат говорит сам 💥",
        "Точно в цель! Разбираем по сделкам 🎯",
        "Вот как выглядит хорошая сессия 🔥",
        "Цифры прямо из истории счёта, смотри сам 👀",
    ),
    ("ru", False): (
        "Честный итог: показываем и такие дни 📊",
        "Не каждый день зелёный, и мы это не прячем 📊",
        "Как есть, без фильтров: итог сессии 🧾",
    ),
    ("en", True): (
        "What a run! See how this series closed 🔥",
        "The market gave a moment, and the bot took it 🚀",
        "Trades closed, the result is on the screen ⚡",
        "No fluff: the result speaks for itself 💥",
        "Right on target! Trade by trade 🎯",
        "This is what a good session looks like 🔥",
        "Straight from the account's history, see for yourself 👀",
    ),
    ("en", False): (
        "An honest result: we show days like this too 📊",
        "Not every day is green, and we don't hide it 📊",
        "As it is, no filters: the session's result 🧾",
    ),
}
CTAS = {
    "ru": ("Посмотри, как бот торгует, на демо, без депозита",
           "Запусти бота на демо и проверь сам",
           "Хочешь увидеть его в деле? Демо-режим, без вложений",
           "Попробуй MINT на демо и реши сам",
           "Открой демо и посмотри, как он ведёт сделки"),
    "en": ("Watch the bot trade on demo, no deposit needed",
           "Run the bot on demo and check it yourself",
           "Want to see it in action? Demo mode, nothing to put in",
           "Try MINT on demo and decide for yourself",
           "Open the demo and watch how it handles trades"),
}


def positive(caption: str) -> bool:
    """The result caption shows a net above zero (``+$…``)."""
    return bool(_POSITIVE.search(caption or ""))


def compose(base: str, hook: str | None, cta: str | None) -> str:
    """``base`` with the hook on top and its «👇 …» line replaced (or added before the help quote /
    risk line). Every other line, all figures included, stays as it is."""
    lines = (base or "").split("\n")
    if cta:
        new = "👇 " + html.escape(cta, quote=False)
        at = next((i for i, ln in enumerate(lines) if ln.startswith("👇")), None)
        if at is not None:
            lines[at] = new
        else:
            stop = next((i for i, ln in enumerate(lines) if ln.startswith("<blockquote>")), None)
            if stop is None:
                stop = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("<i>")), len(lines))
            while stop > 0 and not lines[stop - 1].strip():
                stop -= 1
            lines[stop:stop] = ["", new]
    if hook:
        lines = ["<b>" + html.escape(hook, quote=False) + "</b>", ""] + lines
    return "\n".join(lines)


def _prompt(kind: str, lang: str, up: bool, n: int) -> str:
    what = {"series": ("серия сделок", "a series of trades"), "daytrades": ("все сделки дня", "all trades of a day"),
            "weekstats": ("итог недели", "a week's result")}.get(kind, ("итог дня", "a day's result"))
    if lang == "ru":
        res = "закрылась в плюс" if up else "закрылась в минус (пишем честно, без огня и без утешений)"
        return (f"Ты пишешь для Telegram-канала трейдинг-бота MINT. Тема поста: {what[0]}, {res}. "
                f"Цифры уже есть в посте. Дай {n} разных варианта, живо и цепляюще, с 1 эмодзи:\n"
                "hook — заголовок 4–10 слов;\ncta — призыв 5–14 слов попробовать бота MINT на демо.\n"
                "Запрещено: любые цифры, суммы, проценты, ссылки; обещания дохода, заработка или прибыли; "
                "слова «гарантия», «пассивный», «каждый день», «депозит», «пополни», «без риска»; "
                "выдуманные числа людей; утверждения, что бот заработает за человека.\n"
                'Верни только JSON: {"variants": [{"hook": "...", "cta": "..."}]}')
    res = "closed in profit" if up else "closed at a loss (say it plainly, no fire, no excuses)"
    return (f"You write for the Telegram channel of the MINT trading bot. The post is about {what[1]} that {res}. "
            f"The figures are already in the post. Give {n} different variants, lively and catchy, 1 emoji:\n"
            "hook: a 4-10 word headline;\ncta: a 5-14 word call to try the MINT bot on demo.\n"
            "Forbidden: any digits, amounts, percents, links; promises of income, earnings or profit; the words "
            "guarantee, passive, every day, deposit, risk-free; invented user counts; claims the bot will earn "
            "for the reader.\n"
            'Return only JSON: {"variants": [{"hook": "...", "cta": "..."}]}')


def parse(raw: str | None, up: bool) -> list[tuple[str, str]]:
    from bot.inline_menu.trade_posts import clean_line
    try:
        data = json.loads(raw or "")
    except (ValueError, TypeError):
        return []
    items = data.get("variants") if isinstance(data, dict) else None
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        hook, cta = clean_line(it.get("hook"), 12, 90), clean_line(it.get("cta"), 15, 120)
        if hook and cta and (up or "🔥" not in hook):
            out.append((hook, cta))
    return out


async def _ai(kind: str, lang: str, up: bool, n: int, wait_s: float) -> list[tuple[str, str]]:
    from bot.inline_menu.trade_posts import _ask_llm
    try:
        raw = await asyncio.wait_for(_ask_llm(_prompt(kind, lang, up, n)), timeout=wait_s)
    except Exception as exc:  # noqa: BLE001 — slow or failing AI → fixed wording
        logger.info("caption variants AI failed: %s", type(exc).__name__)
        return []
    return parse(raw, up)


def _fixed(lang: str, up: bool, n: int, avoid: set[str]) -> list[tuple[str, str]]:
    hooks = [h for h in HOOKS[(lang, up)] if h not in avoid] or list(HOOKS[(lang, up)])
    ctas = list(CTAS[lang])
    rnd = secrets.SystemRandom()
    rnd.shuffle(hooks)
    rnd.shuffle(ctas)
    return [(hooks[i % len(hooks)], ctas[i % len(ctas)]) for i in range(n)]


async def variants(base: str, kind: str, lang: str, n: int = 3, *, keep_base: bool = True,
                   wait_s: float = AI_WAIT_S, avoid: tuple[str, ...] = ()) -> list[str]:
    """Up to ``n`` captions: the base caption first (``keep_base``), then reworded ones."""
    lang = "ru" if lang == "ru" else "en"
    if kind not in RESULT_KINDS or not base:
        return [base]
    up = positive(base)
    want = n - (1 if keep_base else 0)
    pairs = (await _ai(kind, lang, up, want, wait_s))[:want] if want > 0 else []
    seen = set(avoid) | {h for h, _c in pairs}
    pairs += _fixed(lang, up, want - len(pairs), seen) if want > len(pairs) else []
    out = [base] if keep_base else []
    for hook, cta in pairs:
        text = compose(base, hook, cta)
        if text not in out and text not in avoid:
            out.append(text)
    return out or [base]
