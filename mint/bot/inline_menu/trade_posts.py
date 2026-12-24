"""«@бот сделки»: the owner picks one of the account's own closed trades and sends a hot post.

King, 17.12.2026: in any chat or channel the owner types «@<bot> сделки», sees the latest
profitable trades of the account the channel posts come from (CHANNEL_RESULTS_BUIDS, account
kind CHANNEL_RESULTS_DEMO) and taps one. The chat gets the trade's card, an energetic text and
the channel buttons. Typed in a channel, that is the publication.

Owner and admins only (``autopilot.is_owner``): nobody else can post trades on the bot's behalf.

Honest by construction:
• every number comes from the stored trade (pair, direction, stake, result, return, time);
• the AI writes only the words around them (a hook and a call to try the bot) and is checked:
  no digits, no earning promises, no invented counts. A rejected or slow answer → fixed wording;
• a demo trade's card carries the big «Демо-счёт» badge, so the text says nothing about the demo
  (owner's rule, as in channel posts). Without that card (no https picture host, or the desk card
  style) the text gets one short «Демо-счёт.» line instead;
• the risk line closes every post.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import json
import logging
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from bot.services.channel_copy import RISK, money
from bot.services.result_model import KYIV, Trade, duration

logger = logging.getLogger(__name__)

LIST_DAYS = 30            # trades closed within this window are offered
LIST_MAX = 20             # newest profitable trades in the list
AI_WAIT_S = 3.5           # an inline answer can't wait longer; slower texts land in the cache for the next query
AI_MAX_CACHE = 512

DIR = {"ru": {"up": "вверх ⬆️", "down": "вниз ⬇️"}, "en": {"up": "UP ⬆️", "down": "DOWN ⬇️"}}
MONTHS = {"ru": ("янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"),
          "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")}

# Fixed wording: used when no AI is configured, it is slow, or its answer fails the checks.
HOOKS = {
    "ru": ("Вот это вход! Чистая сделка от начала до конца 🔥",
           "Рынок дал момент, и сделка закрылась в плюс 🚀",
           "Точно в цель! Смотрим, как это было ⚡"),
    "en": ("What an entry! A clean trade from open to close 🔥",
           "The market gave a moment, and the trade closed green 🚀",
           "Right on target! Here's how it went ⚡"),
}
CTAS = {
    "ru": ("Хочешь посмотреть, как торгует бот? Запусти его на демо, без депозита",
           "Проверь бота сам: демо-режим, без вложений",
           "Посмотри MINT в деле на демо и реши сам"),
    "en": ("Want to see how the bot trades? Run it on demo, no deposit needed",
           "Check the bot yourself: demo mode, nothing to put in",
           "Watch MINT on demo and decide for yourself"),
}

# Words that make a promise, claim income or invent a crowd. Lower-case stems, both languages.
BANNED = ("заработ", "доход", "гарант", "пассивн", "без риск", "безриск", "автоматическ", "пополн", "депозит",
          "богат", "миллион", "тысяч", "сотни", "каждый день", "ежеднев", "обеща", "удво", "лёгкие деньги",
          "легкие деньги", "лёгких денег", "легких денег", "халяв", "профит каждый", "прибыль каждый",
          "сам заработ", "для тебя торгует и",
          "earn", "income", "guarant", "passive", "risk-free", "risk free", "no risk", "automatic", "deposit",
          "rich", "million", "thousand", "hundreds", "every day", "daily", "promis", "double", "easy money",
          "free money")
_BAD_CHARS = re.compile(r"[0-9<>&$%@#/\\|*_`~=+\[\]{}]|http|www\.|t\.me", re.I)


def lang_of_post(lang: str | None) -> str:
    return "ru" if (lang or "").lower().startswith("ru") else "en"


def clean_line(line: Any, lo: int, hi: int) -> str | None:
    """One AI line, or None when it breaks a rule (numbers, links, markup, promises, length)."""
    if not isinstance(line, str):
        return None
    s = " ".join(line.split())
    if not lo <= len(s) <= hi or _BAD_CHARS.search(s):
        return None
    low = s.lower()
    if any(stem in low for stem in BANNED):
        return None
    return s


def fixed_words(t: Trade, lang: str) -> tuple[str, str]:
    i = t.id % 3
    return HOOKS[lang][i], CTAS[lang][i]


def when(ts: int, lang: str) -> str:
    d = datetime.fromtimestamp(ts, KYIV)
    return f"{d.day} {MONTHS[lang][d.month - 1]}, {d:%H:%M}"


def title(t: Trade, asset: str, lang: str) -> str:
    """The list line: pair, direction arrow and the net result."""
    arrow = "⬆️" if t.action == "up" else "⬇️" if t.action == "down" else ""
    return f"{asset} {arrow} {money(t.profit, lang, sign=True)}".replace("  ", " ")


def description(t: Trade, lang: str) -> str:
    stake = ("Ставка " if lang == "ru" else "Stake ") + money(t.amount, lang)
    return f"{stake} · {when(t.close_ts, lang)} · {duration(t.duration_s, lang)}"


def facts(t: Trade, asset: str, lang: str) -> str:
    """The trade itself: every number from the stored row."""
    side = DIR[lang].get(t.action, html.escape(t.action or ""))
    stake, res = money(t.amount, lang), money(t.profit, lang, sign=True)
    if lang == "ru":
        return (f"📊 <b>{html.escape(asset)} · {side}</b>\n"
                f"💵 Ставка {stake} → <b>{res}</b> ({t.pct:+d}%)\n"
                f"⏱ {duration(t.duration_s, lang)} · закрыта {when(t.close_ts, lang)} (Киев)")
    return (f"📊 <b>{html.escape(asset)} · {side}</b>\n"
            f"💵 Stake {stake} → <b>{res}</b> ({t.pct:+d}%)\n"
            f"⏱ {duration(t.duration_s, lang)} · closed {when(t.close_ts, lang)} (Kyiv)")


def post_text(t: Trade, asset: str, lang: str, hook: str, cta: str) -> str:
    """Text articles are kept for non-demo trades only."""
    if t.is_demo:
        raise ValueError("demo trades require an attached image")
    lines = [f"<b>{html.escape(hook, quote=False)}</b>", "", facts(t, asset, lang),
             "", f"👇 {html.escape(cta, quote=False)}", "", RISK[lang]]
    return "\n".join(lines)


def demo_photo_caption(t: Trade, asset: str, lang: str) -> str:
    """Factual caption; the attached, dedicated image carries the account type."""
    if not t.is_demo:
        raise ValueError("demo photo accepts demo trades only")
    return facts(t, asset, lang) + "\n\n" + RISK[lang]


# ─────────────────────────── AI wording ───────────────────────────

_cache: dict[tuple[int, str], tuple[str, str]] = {}
_inflight: dict[tuple[int, str], asyncio.Task] = {}


def _prompt(t: Trade, asset: str, lang: str) -> str:
    side = "вверх" if t.action == "up" else "вниз"
    if lang == "ru":
        return ("Ты пишешь для Telegram-канала трейдинг-бота MINT. Сделка по паре " + asset + " (" + side +
                ") закрылась в плюс. Напиши горячо и живо, с 1–2 эмодзи:\n"
                "hook — заголовок 4–10 слов про эту сделку;\n"
                "cta — призыв 5–14 слов попробовать бота MINT в демо-режиме.\n"
                "Запрещено: любые цифры, суммы, проценты, ссылки; обещания дохода или заработка; слова "
                "«гарантия», «пассивный», «каждый день», «депозит», «пополни»; выдуманные числа людей или "
                "статистика; утверждения, что бот заработает за человека.\n"
                'Верни только JSON: {"hook": "...", "cta": "..."}')
    side = "UP" if t.action == "up" else "DOWN"
    return ("You write for the Telegram channel of the MINT trading bot. A " + asset + " " + side +
            " trade closed in profit. Write it hot and lively, with 1-2 emoji:\n"
            "hook: a 4-10 word headline about this trade;\n"
            "cta: a 5-14 word call to try the MINT bot in demo mode.\n"
            "Forbidden: any digits, amounts, percents, links; promises of income or earnings; the words "
            "guarantee, passive, every day, deposit; invented user counts or stats; claims the bot "
            "will earn for the reader.\n"
            'Return only JSON: {"hook": "...", "cta": "..."}')


async def _ask_llm(prompt: str) -> str | None:
    """Same providers as Profit Studio: a private Ollama (PROFIT_STUDIO_OLLAMA_URL) or OpenAI
    (PROFIT_STUDIO_OPENAI_KEY, model PROFIT_STUDIO_MODEL). None when neither is configured."""
    key = os.getenv("PROFIT_STUDIO_OPENAI_KEY")
    local = os.getenv("PROFIT_STUDIO_OLLAMA_URL", "").rstrip("/")
    if not key and not local:
        return None
    import httpx
    async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=3), trust_env=False) as client:
        if local:
            r = await client.post(local + "/api/chat", json={
                "model": "qwen2.5:0.5b",          # same private model as Profit Studio
                "messages": [{"role": "user", "content": prompt}], "stream": False, "format": "json",
                "options": {"num_predict": 160, "temperature": 0.9}, "keep_alive": "5m"})
            r.raise_for_status()
            return r.json()["message"]["content"]
        r = await client.post("https://api.openai.com/v1/chat/completions",
                              headers={"Authorization": "Bearer " + key},
                              json={"model": os.getenv("PROFIT_STUDIO_MODEL", "gpt-4.1-mini"),
                                    "messages": [{"role": "user", "content": prompt}],
                                    "response_format": {"type": "json_object"}, "max_tokens": 200,
                                    "temperature": 0.9})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


def parse_ai(raw: str | None) -> tuple[str, str] | None:
    """The AI's JSON → (hook, cta) when both lines pass the checks."""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    hook, cta = clean_line(data.get("hook"), 12, 90), clean_line(data.get("cta"), 15, 120)
    return (hook, cta) if hook and cta else None


async def _author(t: Trade, asset: str, lang: str) -> tuple[str, str] | None:
    try:
        got = parse_ai(await _ask_llm(_prompt(t, asset, lang)))
    except Exception as exc:  # noqa: BLE001 — any provider failure → fixed wording
        logger.info("trade post AI failed: %s", exc)
        return None
    if got:
        if len(_cache) >= AI_MAX_CACHE:
            _cache.clear()
        _cache[(t.id, lang)] = got
    return got


async def words_for(items: list[tuple[Trade, str]], lang: str, wait_s: float = AI_WAIT_S) -> dict[int, tuple[str, str]]:
    """(hook, cta) per trade id. Cached AI text first; missing ones are asked in parallel and waited
    for at most ``wait_s``; what is still running keeps going and fills the cache for the next query."""
    out: dict[int, tuple[str, str]] = {}
    waiting: list[asyncio.Task] = []
    for t, asset in items:
        k = (t.id, lang)
        if k in _cache:
            out[t.id] = _cache[k]
            continue
        task = _inflight.get(k)
        if task is None or task.done():
            task = asyncio.ensure_future(_author(t, asset, lang))
            _inflight[k] = task
            task.add_done_callback(lambda _t, k=k: _inflight.pop(k, None))
        waiting.append(task)
    if waiting:
        await asyncio.wait(waiting, timeout=wait_s)
    for t, _ in items:
        out.setdefault(t.id, _cache.get((t.id, lang)) or fixed_words(t, lang))
    return out


# ─────────────────────────── trades and the card picture ───────────────────────────

async def profitable(words: list[str] | None = None, now: float | None = None) -> list[Trade]:
    """The newest profitable closed trades of the channel's source account, configured kind."""
    from bot.services import channel_results as results
    now_i = int(time.time() if now is None else now)
    rows = await results.recent(results.source_demo(), now_i - LIST_DAYS * 86400, now_i + 1, limit=200)
    wins = [t for t in rows if t.profit > 0]
    if words:
        names = await results.asset_names(sorted({t.asset_id for t in wins if t.asset_id is not None}))
        wins = [t for t in wins if all(w in results.pretty(t.asset_id, names).lower().replace("/", "") for w in words)]
    return wins[:LIST_MAX]


async def by_id(trade_id: int) -> Trade | None:
    """One profitable trade of the source account (any account kind), or None."""
    from bot.services import channel_results as results
    got = await results._query("id=? AND profit>0", (int(trade_id),), limit=1)
    return got[0] if got else None


def _key() -> bytes:
    from bot.config import settings
    seed = settings.telegram_bot_token or settings.token_encryption_secret
    return hashlib.sha256(("inline-trade-card:" + seed).encode()).digest() if seed else b""


def sign(trade_id: int, lang: str, *, demo_photo: bool = False) -> str:
    key = _key()
    scope = "demo-photo:" if demo_photo else ""
    return hmac.new(key, f"{scope}{int(trade_id)}:{lang}".encode(), hashlib.sha256).hexdigest()[:20] if key else ""


def card_name(trade_id: int, lang: str, *, demo_photo: bool = False) -> str:
    """File name of the card picture: unguessable, so the route only serves cards the bot offered."""
    sig = sign(trade_id, lang, demo_photo=demo_photo)
    return f"{int(trade_id)}-{lang}-{sig}.jpg" if sig else ""


def parse_name(name: str, *, demo_photo: bool = False) -> tuple[int, str] | None:
    m = re.fullmatch(r"(\d{1,15})-(ru|en)-([0-9a-f]{20})\.jpg", name or "")
    if not m:
        return None
    tid, lang, sig = int(m.group(1)), m.group(2), m.group(3)
    good = sign(tid, lang, demo_photo=demo_photo)
    return (tid, lang) if good and hmac.compare_digest(good, sig) else None


_pictures: dict[tuple[int, str, bool], bytes] = {}


async def card_jpeg(trade_id: int, lang: str, *, demo_photo: bool = False) -> bytes | None:
    """The mandatory photo may only use the app renderer's embedded demo badge."""
    k = (trade_id, lang, demo_photo)
    if not demo_photo and k in _pictures:
        return _pictures[k]
    t = await by_id(trade_id)
    if t is None or (demo_photo and not t.is_demo):
        return None
    if k in _pictures:
        return _pictures[k]
    from io import BytesIO

    from PIL import Image

    from bot.services import channel_results as results
    from bot.services.result_model import summarize
    names = await results.asset_names([t.asset_id] if t.asset_id is not None else [])
    s = summarize([t], asset=results.pretty(t.asset_id, names), demo=t.is_demo)

    def render_jpeg() -> bytes:
        # The temp directory belongs to the render thread, including on request cancellation.
        with tempfile.TemporaryDirectory(prefix="mint-inline-trade-") as directory:
            renderer = results.cards("app") if demo_photo else results.cards()
            path = renderer.render_series(s, Path(directory) / "card.png", lang, pairs=names)
            buf = BytesIO()
            with Image.open(path) as im:
                im.convert("RGB").save(buf, "JPEG", quality=90, optimize=True)
            return buf.getvalue()

    jpeg = await asyncio.to_thread(render_jpeg)
    if demo_photo and len(jpeg) > 5_000_000:
        return None
    if len(_pictures) >= 64:
        _pictures.clear()
    _pictures[k] = jpeg
    return jpeg
