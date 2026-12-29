"""Captions for channel posts, written in the form of the reference posts.

The owner's reference posts (MINT AUTOBOT / MINT TRADE community / the official BinoDex
channel) share one form: a bold first line with the result («🔥🔥🔥 +$1 350. 5 сделок.»),
two or three short lines, an empty line, a CTA line with 👇, buttons under the post.
Promo posts put the code between arrows («➡️➡️ MINT50 ⬅️⬅️») or in a bold headline, and the
official format ends with a «Website | iOS app | Android App» links row.

This module keeps that form and changes only what the agreed limits rule out. Every figure
comes from a ``Summary`` built from Broker API trades; nothing here invents a number.
Not written, whatever the references do:

* that the bot will earn money for the reader, or that a deposit will make money
  («Пополни счёт — и бот начнёт зарабатывать для тебя» → «Посмотри, как он торгует, на демо»);
* projected income tables («with $500 you'll make +$1000 a week»);
* counters that do not come from data («414 человек уже торгуют на реале»);
* a persona («Hey, my name is Leo Vega…»), a personal gift or a countdown timer.

A promo post is built only from the code, bonus and terms the owner put in config, and its
deadline only from the configured end date. Pure stdlib: no aiogram, no settings.

Captions are written with ordinary emoji. ``premium()`` swaps the ones that have a Binodex premium
(custom) emoji in ``bot.premium_emoji`` for ``<tg-emoji>`` tags, keeping the ordinary emoji inside
as the fallback; the sender keeps the plain text to resend if Telegram refuses the custom ones.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from bot import premium_emoji as pe
from bot.services import reference_copy
from bot.services.result_model import CENT, Summary

FIRE = "🔥🔥🔥"
MINUS = "−"
MONTHS_RU = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
             "сентября", "октября", "ноября", "декабря")
MONTHS_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

RISK = {
    "ru": "<i>Прошлые результаты не гарантируют будущих. Можно потерять депозит.</i>",
    "en": "<i>Past results don't guarantee future ones. You can lose your deposit.</i>",
}


def _lang(lang: str) -> str:
    return "ru" if lang == "ru" else "en"


# ─────────────────────────── numbers ───────────────────────────

def money(x: Decimal, lang: str = "en", sign: bool = False) -> str:
    """'+$1 350' / '+$712.50' (ru) and '+$1,350' / '+$712.50' (en): cents only when there are any."""
    q = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    body = f"{abs(q):,.2f}"
    if body.endswith(".00"):
        body = body[:-3]
    if _lang(lang) == "ru":
        body = body.replace(",", " ")
    pre = ("+" if q > 0 else MINUS if q < 0 else "") if sign else (MINUS if q < 0 else "")
    return f"{pre}${body}"


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    n100, n10 = n % 100, n % 10
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return few
    return many


def trades_word(n: int, lang: str) -> str:
    if _lang(lang) == "ru":
        return f"{n} {plural_ru(n, 'сделка', 'сделки', 'сделок')}"
    return f"{n} trade{'s' if n != 1 else ''}"


def day_label(d: date, lang: str) -> str:
    return f"{d.day} {MONTHS_RU[d.month - 1]}" if _lang(lang) == "ru" else f"{MONTHS_EN[d.month - 1]} {d.day}"


def _day(s: Summary) -> date | None:
    return date.fromisoformat(s.day) if s.day else None


def _counts(s: Summary, lang: str) -> str:
    """'13 сделок · 9 в плюс · 3 в минус · 1 возврат' — losses always shown, even 0."""
    if _lang(lang) == "ru":
        out = f"{trades_word(s.n, lang)} · {s.wins} в плюс · {s.losses} в минус"
        if s.refunds:
            out += f" · {s.refunds} {plural_ru(s.refunds, 'возврат', 'возврата', 'возвратов')}"
        return out
    out = f"{trades_word(s.n, lang)} · {s.wins} won · {s.losses} lost"
    return out + (f" · {s.refunds} refunded" if s.refunds else "")


def _head(s: Summary) -> str:
    """Fire only for a result above zero: a red day is not dressed up."""
    return f"{FIRE} " if s.net > 0 else ""


# ─────────────────────────── result posts ───────────────────────────

def series_caption(s: Summary, lang: str = "en", shown: int = 3, *, demo_note: bool = False) -> str:
    """Reference: «🔥🔥🔥 +$1 350. 5 сделок. Ноль ошибок. / Бот зарабатывал, пока ты листал ленту. /
    Серию собрал сам — от входа до закрытия. // 👇 Пополни счёт — и бот начнёт зарабатывать для тебя.»

    ``shown`` is how many trades the card draws in full: when a series is longer, the caption
    does not claim that every trade is on the picture (the card's bottom line has the totals).

    A demo series says nothing about the demo in the text: the card carries the big «Демо-счёт»
    badge. ``demo_note=True`` (a card style without that badge) adds one short «Демо-счёт.» line."""
    lang = _lang(lang)
    asset = html.escape(s.asset or "")
    net = money(s.net, lang, sign=True)
    whole = s.n <= shown
    if lang == "ru":
        tail = "Ни одного минуса." if not s.losses else f"Минусов: {s.losses}."
        lines = [f"{_head(s)}<b>{net}. {trades_word(s.n, lang).capitalize()}. {tail}</b>",
                 f"{asset}, {s.wins} из {s.n} в плюс."]
        if s.recovered:
            lines.append("Первая ушла в минус, серия закрылась в плюс.")
        if s.refunds:
            lines.append(f"Возвратов: {s.refunds} (ставка вернулась, ±0).")
        acc = "" if s.demo else " на реальном счёте"
        lines.append(f"Серия бота{acc} — от входа до закрытия"
                     + (", минусы тоже на картинке." if whole and s.losses else "."))
        lines += _demo_note(s, lang, demo_note)
        cta = ("👇 Хочешь попробовать? Запускай бота и смотри свою статистику." if s.demo
               else "👇 Хочешь попробовать? Запусти автотрейд на демо. Готов к реальному счёту — внеси депозит.")
        lines += ["", cta]
    else:
        tail = "Zero losses." if not s.losses else f"{s.losses} lost."
        lines = [f"{_head(s)}<b>{net}. {trades_word(s.n, lang).capitalize()}. {tail}</b>",
                 f"{asset}, {s.wins} of {s.n} in profit."]
        if s.recovered:
            lines.append("The first one lost, the series still closed in profit.")
        if s.refunds:
            lines.append(f"Refunds: {s.refunds} (stake returned, ±0).")
        acc = "" if s.demo else " on our real account"
        lines.append(f"The bot's series{acc}, entry to close"
                     + (", losses on the card too." if whole and s.losses else "."))
        lines += _demo_note(s, lang, demo_note)
        cta = "Want in? Open MINT and try the setup 👇" if s.demo else "Want in? Start with the demo 👇"
        lines += ["", cta]
    return _with_risk(lines, lang)


def series_edition(s: Summary, lang: str, shown: int, *, edition: int, demo_note: bool = False,
                   include_footer: bool = True) -> str:
    lang = _lang(lang)
    ru = lang == "ru"
    heading, detail, cta = reference_copy.edition_blocks(
        edition, reference_copy.SERIES_HEADS[lang], reference_copy.HISTORY_LINES[lang],
        reference_copy.RESULT_CTA[lang],
    )
    asset = html.escape(s.asset) if s.asset else ("серия" if ru else "the session")
    headline = heading.format(net=money(s.net, lang, sign=True), asset=asset,
                              trades=trades_word(s.n, lang).capitalize(), wins=s.wins, total=s.n)
    if s.n > shown:
        detail = (f"На карточке последние {shown} из {s.n}. Итог по всей серии." if ru
                  else f"The card shows the latest {shown} of {s.n}. Net covers the full run.")
    lines = [f"{_head(s)}<b>{headline}</b>", _counts(s, lang), detail]
    if s.recovered:
        lines.append("Первая ушла в минус, серия закрылась в плюс." if ru
                     else "The first trade lost. The run still closed in profit.")
    lines += _demo_note(s, lang, demo_note)
    if not include_footer:
        return "\n".join(lines)
    if s.demo:
        cta = "Хочешь попробовать? Запускай MINT." if ru else "Want in? Open MINT and try the setup."
    else:
        cta += " Готов к реальному счёту? Внеси депозит." if ru else " Ready to go live? Make a deposit."
    return _with_risk([*lines, "", f"👇 {cta}"], lang)


def stats_edition(s: Summary, lang: str, *, edition: int, help_line: bool, demo_note: bool = False,
                  include_footer: bool = True) -> str:
    lang = _lang(lang)
    d = _day(s)
    period = html.escape(day_label(d, lang) if d else s.period)
    headings = reference_copy.STATS_HEADS[lang]
    calls = reference_copy.CONTACT_CTA[lang] if help_line else reference_copy.RESULT_CTA[lang]
    heading, cta = reference_copy.edition_blocks(edition, headings, calls)
    headline = heading.format(net=money(s.net, lang, sign=True), period=period,
                              trades=trades_word(s.n, lang).capitalize())
    lines = [f"{_head(s)}<b>{headline}</b>", _counts(s, lang), *_demo_note(s, lang, demo_note)]
    if not include_footer:
        return "\n".join(lines)
    lines += ["", f"<blockquote>{cta} 👇</blockquote>" if help_line else f"👇 {cta}"]
    return _with_risk(lines, lang)


def _demo_note(s: Summary, lang: str, wanted: bool) -> list[str]:
    """The one short demo line, only for a card style that has no big «Демо-счёт» badge."""
    if not (s.demo and wanted):
        return []
    return ["Демо-счёт." if lang == "ru" else "Demo account."]


def _with_risk(lines: list[str], lang: str) -> str:
    return "\n".join(lines + ["", RISK[lang]])


def stats_caption(s: Summary, lang: str = "en", *, week: bool = False, help_line: bool = False,
                  demo_note: bool = False) -> str:
    """Reference: «My trading stats for this week 🔥 // Profit: +$8,947» + a quote block
    «If something's not working - don't be shy, just DM me…». The persona («me») becomes «us»."""
    lang = _lang(lang)
    d = _day(s)
    when = s.period if (week or not d) else day_label(d, lang)
    fire = " 🔥" if s.net > 0 else ""
    if lang == "ru":
        title = f"Статистика бота за {'неделю ' if week else ''}{when}{fire}"
        lines = [title, "", f"<b>Профит: {money(s.net, lang, sign=True)}</b>", _counts(s, lang),
                 f"Прибыльных: {s.win_rate}% · объём: {money(s.volume, lang)}", *_demo_note(s, lang, demo_note)]
        if help_line:
            line = ("Запускай бота и присылай свою статистику 👇" if week
                    else "Хочешь подключиться? Напиши, помогу с настройкой 👇")
            lines += ["", f"<blockquote>{line}</blockquote>"]
    else:
        title = f"Bot stats for {'the week ' if week else ''}{when}{fire}"
        lines = [title, "", f"<b>Profit: {money(s.net, lang, sign=True)}</b>", _counts(s, lang),
                 f"Win rate: {s.win_rate}% · volume: {money(s.volume, lang)}", *_demo_note(s, lang, demo_note)]
        if help_line:
            lines += ["", "<blockquote>Want in? Text me to get connected 👇</blockquote>"]
    return _with_risk(lines, lang)


def table_caption(s: Summary, lang: str = "en", shown: int = 15, *, demo_note: bool = False) -> str:
    lang = _lang(lang)
    d = _day(s)
    when = day_label(d, lang) if d else s.period
    if lang == "ru":
        lines = [f"📊 <b>Все сделки бота за {when}: {money(s.net, lang, sign=True)}</b>", _counts(s, lang),
                 "Каждая строка — сделка со счёта, минусы тоже."]
        if s.n > shown:
            lines.append(f"На картинке последние {shown}, итог — по всем {s.n}.")
    else:
        lines = [f"📊 <b>Every bot trade of {when}: {money(s.net, lang, sign=True)}</b>", _counts(s, lang),
                 "Each row is a trade from the account, losses too."]
        if s.n > shown:
            lines.append(f"The image shows the latest {shown}; the total covers all {s.n}.")
    lines += _demo_note(s, lang, demo_note)
    return _with_risk(lines, lang)


# ─────────────────────────── promo posts ───────────────────────────

@dataclass(frozen=True)
class Promo:
    """A promo code exactly as the owner configured it (CHANNEL_PROMO_*)."""
    code: str
    percent: int
    terms: str                       # the owner's own short summary of the real terms
    until: date | None = None        # last day the code works; None → no date is written
    min_deposit: Decimal | None = None
    max_bonus: Decimal | None = None

    def active(self, today: date) -> bool:
        return bool(self.code and self.percent > 0 and self.terms) and (self.until is None or today <= self.until)


@dataclass(frozen=True)
class Links:
    website: str = ""
    ios: str = ""
    android: str = ""


def links_row(links: Links, lang: str = "en") -> str:
    """Official format: «🌍 Website 📱 iOS app 🤖 Android App» — only links that are configured."""
    items = [("🌍", "Website" if lang != "ru" else "Сайт", links.website),
             ("📱", "iOS app", links.ios), ("🤖", "Android App", links.android)]
    parts = [f'{icon} <a href="{html.escape(url, quote=True)}">{name}</a>' for icon, name, url in items if url]
    return "  ".join(parts)


def _example(p: Promo, lang: str) -> str:
    """«Deposit $100 - get $150» from the configured percent; respects min deposit and cap."""
    base = max(Decimal(100), p.min_deposit or Decimal(0))
    bonus = (base * p.percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    if p.max_bonus is not None:
        bonus = min(bonus, p.max_bonus)
    if lang == "ru":
        return f"Вносишь 💲{money(base, lang)[1:]} — на балансе 💲{money(base + bonus, lang)[1:]} (бонус {money(bonus, lang)})"
    return f"Deposit 💲{money(base, lang)[1:]} - get 💲{money(base + bonus, lang)[1:]} ({money(bonus, lang)} bonus)"


def _until(p: Promo, lang: str) -> str:
    if p.until is None:
        return ""
    return (f"Действует до {day_label(p.until, lang)} включительно." if lang == "ru"
            else f"Valid until {day_label(p.until, lang)}, inclusive.")


def deposit_offer_line(lang, code, percent, minimum=None, cap=None):
    """Describe the actual bonus in one sentence, including configured limits."""
    if _lang(lang) == "ru":
        amount = f" от {money(minimum, lang)}" if minimum else ""
        maximum = f" — до {money(cap, lang)} бонуса" if cap else ""
        return f"Пополните счёт{amount} с промокодом {code} и получите +{percent}% сверху{maximum}."
    amount = f" {money(minimum, lang)} or more" if minimum else ""
    maximum = f", up to {money(cap, lang)} in bonus funds" if cap else ""
    return f"Deposit{amount} with promo code {code} and get +{percent}% on top{maximum}."


def promo_caption(p: Promo, lang: str = "en", links: Links | None = None, style: str = "community",
                  *, include_risk: bool = True) -> str:
    """Two reference forms.

    community: «➡️➡️ MINT50 ⬅️⬅️ / AN EXCLUSIVE PROMO CODE FOR MY PARTNERS ☑️⭐ / …»
    official:  «🎁 New bonus just dropped! / BIN75 - Get +75% on your deposit. / … / Website iOS Android»
    """
    lang = _lang(lang)
    code = f"<code>{html.escape(p.code)}</code>"
    cap = f" (до {money(p.max_bonus, lang)})" if lang == "ru" and p.max_bonus else (
        f" (up to {money(p.max_bonus, lang)})" if p.max_bonus else "")
    terms = html.escape(p.terms.strip())
    until = _until(p, lang)
    if style == "official":
        if lang == "ru":
            headline = f"🎁 Удвойте депозит с {html.escape(p.code)}" if p.percent == 100 else f"🎁 Новый бонус: +{p.percent}% к депозиту"
            copy = f"Нажмите на {code}, чтобы скопировать код 👇"
        else:
            headline = f"🎁 Double your deposit with {html.escape(p.code)}" if p.percent == 100 else f"🎁 New bonus: +{p.percent}% on your deposit"
            copy = f"Tap {code} to copy the code 👇"
        lead = deposit_offer_line(lang, code, p.percent, p.min_deposit, p.max_bonus)
        lines = [headline, "", lead, "", until, terms, "", copy]
    else:
        if lang == "ru":
            lines = [f"➡️➡️ {code} ⬅️⬅️", "", "<b>ПРОМОКОД ДЛЯ НАШЕГО КОМЬЮНИТИ</b> ✅⭐", "",
                     f"+{p.percent}% к депозиту{cap}.", _example(p, lang), "", terms, until, "",
                     "Нажми на код, чтобы скопировать 👇"]
        else:
            lines = [f"➡️➡️ {code} ⬅️⬅️", "", "<b>A PROMO CODE FOR OUR COMMUNITY</b> ✅⭐", "",
                     f"+{p.percent}% on your deposit{cap}.", _example(p, lang), "", terms, until, "",
                     "Tap the code to copy it 👇"]
    row = links_row(links, lang) if links else ""
    out = "\n".join(line for i, line in enumerate(lines) if line or (i and lines[i - 1]))
    out = out.replace("\n\n\n", "\n\n").strip()
    if row:
        out += "\n\n" + row
    return out + "\n\n" + RISK[lang] if include_risk else out


# ─────────────────────────── button labels ───────────────────────────
# Labels shared by community posts and the tracked editorial campaigns.
COMMUNITY_CTA = {
    "ru": {
        "start": "🟢 ПОЕХАЛИ", "join": "📝 РЕГИСТРАЦИЯ", "copy": "💎 ПОВТОРИТЬ НАСТРОЙКИ",
        "mirror": "📊 КОПИРОВАТЬ СДЕЛКИ", "fund": "💰 Внести депозит", "contact": "Написать мне",
    },
    "en": {
        "start": "🟢 LET'S GO", "join": "📝 SIGN ME UP", "copy": "💎 COPY MY SETUP",
        "mirror": "📊 MIRROR MY TRADES", "fund": "💰 MAKE A DEPOSIT", "contact": "MESSAGE ME",
    },
}

BUTTONS = {
    "ru": {"demo": "🚀 Запустить АВТОТРЕЙД ДЕМО", "deposit": COMMUNITY_CTA["ru"]["fund"],
           "join": COMMUNITY_CTA["ru"]["join"], "help": COMMUNITY_CTA["ru"]["contact"], "bonus": "🎁 Активировать бонус"},
    "en": {"demo": COMMUNITY_CTA["en"]["start"], "deposit": COMMUNITY_CTA["en"]["fund"],
           "join": COMMUNITY_CTA["en"]["join"], "help": COMMUNITY_CTA["en"]["contact"], "bonus": "🎁 ACTIVATE BONUS"},
}

def button(key: str, lang: str = "en") -> str:
    return BUTTONS[_lang(lang)][key]


# kind → [(button key, style)] in order; a button whose link isn't configured is dropped by the caller.
LAYOUT = {
    "series": (("demo", "danger"), ("deposit", "primary")),
    "daytrades": (("demo", "danger"), ("deposit", "primary")),
    "daystats": (("demo", "danger"), ("deposit", "primary"), ("help", "primary")),
    "weekstats": (("demo", "danger"), ("deposit", "primary"), ("help", "primary")),
    "promo": (("bonus", "success"),),
}


def buttons_for(kind: str, lang: str, available: set[str]) -> list[tuple[str, str, str | None]]:
    """[(key, label, style)] for ``kind``, keeping only buttons whose target link exists."""
    lang = _lang(lang)
    rows = []
    for key, style in LAYOUT.get(kind, ()):
        if key == "help" and kind == "weekstats" and lang == "ru":
            if "platform" in available:
                rows.append(("platform", "JOIN US", "success"))
            continue
        if key in available:
            if key == "demo" and lang == "en":
                style = "success"
                label = "🟢 I'M IN" if kind == "weekstats" else button(key, lang)
            else:
                label = button(key, lang)
            rows.append((key, label, style))
    return rows


# ─────────────────────────── premium (custom) emoji ───────────────────────────
# Ordinary glyph → Binodex premium emoji id from ``bot.premium_emoji`` (ids the owner sent the bot;
# the registry is the allow-list, ``pe.emoji`` refuses anything else). Glyphs with no premium twin
# in the registry (➡️ ⬅️ 💲 ☀️ ☕) stay ordinary.
PREMIUM: dict[str, str] = {
    "🔥": pe.FIRE, "👇": pe.FINGER_DOWN, "🚀": pe.ROCKET, "💰": pe.MONEY, "🎁": pe.GIFT,
    "💎": pe.DIAMOND, "✅": pe.CHECK, "⭐": pe.STAR, "📱": pe.PHONE, "🤖": pe.ROBOT,
    "📨": pe.INCOMING_ENVELOPE, "🌍": pe.GLOBE, "📊": pe.CHART_BARS, "📈": pe.CHART_UP,
    "⚡": pe.BOLT, "👋": pe.HAND_WAVE, "🟢": pe.GREEN, "💸": pe.MONEY_WINGS, "🧠": pe.BRAIN, "🎮": pe.GAME,
}


def _glyph_pattern(*, brand_only=False):
    glyphs = set(pe.brand_glyphs()) if brand_only else set(PREMIUM) | set(pe.brand_glyphs())
    # Do not split a joined emoji, a regional indicator flag or a skin-tone sequence.
    glyphs = {g for g in glyphs if not (len(g) == 1 and "\U0001f1e6" <= g <= "\U0001f1ff")}
    if not glyphs:
        return None
    return re.compile(r"(?<!\u200d)(" + "|".join(re.escape(g) for g in sorted(glyphs, key=lambda g: (-len(g), g)))
                      + r")(?:\ufe0f)?(?![\ufe0f\ufe0e\u200d\u20e3\U0001f3fb-\U0001f3ff])")



def brand_spans(text: str):
    """Verified set glyphs and their exact positions in plain text, not HTML."""
    pattern = _glyph_pattern(brand_only=True)
    if pattern is None or any(link in text.lower() for link in ("https://", "http://", "tg://")):
        return
    for match in pattern.finditer(text):
        if icon := pe.brand_id_for_glyph(match.group(0)):
            yield match.start(), match.end(), icon


def _wrap_glyph(match):
    glyph = match.group(0)
    legacy = PREMIUM.get(match.group(1))
    if legacy:
        icon = pe.brand_icon(legacy, glyph)
        if icon != legacy:
            return f'<tg-emoji emoji-id="{icon}">{glyph}</tg-emoji>'
        return pe.emoji(legacy, glyph)
    return pe.brand_emoji(glyph) or glyph


_TAG = re.compile(r'''(<(?:[^<>"']|"[^"]*"|'[^']*')*>)''')


def premium(text: str, *, brand_only: bool = False) -> str:
    """Telegram HTML with every known glyph wrapped in ``<tg-emoji>`` (fallback = the glyph itself).

    Only text between tags is touched: never a tag, an attribute or the inside of ``<code>`` / an
    existing ``<tg-emoji>``. Clients that can't show custom emoji show the glyph, so the post reads
    the same either way."""
    pattern = _glyph_pattern(brand_only=brand_only)
    if pattern is None:
        return text
    out: list[str] = []
    skip = 0
    parts = _TAG.split(text)
    for index, part in enumerate(parts):
        if part.startswith("<") and part.endswith(">"):
            name = part[1:].split(None, 1)[0].rstrip(">").lower() if len(part) > 2 else ""
            if name == "tg-emoji" and not skip and brand_only and index + 2 < len(parts):
                # Existing trusted product emoji may switch to the matching logo
                # set, but neither an unknown id nor a role-specific icon is altered.
                tag = re.fullmatch(r'<tg-emoji emoji-id="([0-9]+)">', part)
                if tag and parts[index + 2] == "</tg-emoji>":
                    icon = pe.brand_icon(tag.group(1), parts[index + 1])
                    if icon != tag.group(1):
                        part = f'<tg-emoji emoji-id="{icon}">'
            if name in ("code", "tg-emoji", "pre", "a"):
                skip += 1
            elif name in ("/code", "/tg-emoji", "/pre", "/a"):
                skip = max(0, skip - 1)
            out.append(part)
        elif skip or not part:
            out.append(part)
        else:
            out.append(pattern.sub(lambda m: (pe.brand_emoji(m.group(0)) or m.group(0))
                                   if brand_only else _wrap_glyph(m), part))
    return "".join(out)


def split_icon(label: str, *, brand_only: bool = False) -> tuple[str, str | None]:
    """Button label → (label, premium icon id). «🚀 START» → («START», ROCKET id); no twin → (label, None).

    Telegram draws ``icon_custom_emoji_id`` in front of the text, so the glyph leaves the label."""
    pattern = _glyph_pattern(brand_only=brand_only)
    m = pattern.match(label) if pattern else None
    if not m:
        return label, None
    legacy = PREMIUM.get(m.group(1))
    icon = (pe.brand_icon(legacy, m.group(0)) if legacy and not brand_only
            else pe.brand_id_for_glyph(m.group(0)))
    return (label[m.end():].lstrip(), icon) if icon else (label, None)
