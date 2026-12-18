"""Advanced inline menu: in any chat a user types @<bot> and sends a ready card.

Ported from the Trump Curves inline menu (velvet-house-concierge, src/bot/inline.ts):
• Results are a readable list (article type): thumbnail, title, one line of detail.
  Cards with a picture still go out looking like a photo post: the image rides a
  large link preview above the text.
• A personal console sits above the results (the user's Mints and weekly rank, or
  the demo offer). It opens a category picker in the bot (?start=cats) whose buttons
  bring the user back to the chat with the inline field already filtered.
• Every button carries the sender's referral (?start=ref_<tg_id>).

Upgrades (docs/INLINE_MENU.md): live chart pictures and thumbnails per pair with a
timeframe («eur 5м»), price and change in the card, «🔄 Обновить» in the chat,
live MINT AI cards that settle themselves, favourites, recent pairs, plain-word
search («евро», «золото»), movers, sessions, league tables, personal stats and
invite cards, payout calculator («100 92»), digest, help, share counters
(/inlinestats) and popularity ordering.

MINT data only: real broker payouts and quotes, real standings. No profit claims.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (CallbackQuery, ChosenInlineResult, InlineKeyboardButton, InlineKeyboardMarkup,
                           InlineQuery, InlineQueryResultArticle, InlineQueryResultPhoto, InlineQueryResultsButton,
                           InputTextMessageContent, LinkPreviewOptions, Message)

from bot.config import settings
from bot.inline_menu import extras, quotes
from bot.inline_menu import store as istore
from bot.inline_menu.texts import raw, tr
from bot.league.texts import lang_of

logger = logging.getLogger(__name__)
router = Router(name="mint_inline_menu")

START_PARAM = "cats"       # ?start=cats → the category picker
PAGE = 20                  # pairs per page of inline results
HOME_PAIRS = 6             # pairs on the empty query
MAX_RESULTS = 50           # Telegram's cap per answer
TOP_PAYOUT = 90            # «топ» = broker payout ≥ 90 %
PREFETCH = 8               # live price in the card text when this few pairs are found
AI_CARDS = 3               # MINT AI calls offered for one query
_PAIRS_TTL = 60.0

def games() -> bool:
    """Раунды, Живой зал, лиги и прогнозы MINT AI — надстройки (MINT_EXTRAS_ENABLED). ШЕФ 09.12:
    inline-меню остаётся в формате исходного MINT — пары, выплаты, посты, разделы — без раундов."""
    return settings.mint_extras_enabled


_GAME_CATS = frozenset({"hall", "round", "ai", "board", "vs", "leagues", "stats"})

CATEGORIES = (("cat_hall", "зал", "hall"), ("cat_round", "раунд", "round"), ("cat_pairs", "пары", "pairs"),
              ("cat_posts", "посты", "posts"), ("cat_menu", "разделы", "sections"))

# Category words, matched as word prefixes. Order matters: the first match wins.
_CAT_WORDS: dict[str, tuple[str, ...]] = {
    "hall": ("зал", "hall", "арен", "arena"),
    "round": ("раунд", "round"),
    "ai": ("ии", "ai", "аи", "сигнал", "signal", "прогноз", "forecast"),
    "board": ("топ10", "top10", "таблиц", "лидер", "leader", "board"),
    "pairs": ("пар", "pair", "выплат", "payout", "актив", "asset"),
    "posts": ("пост", "post", "реклам", "promo"),
    "menu": ("раздел", "меню", "menu", "section"),
    "fav": ("избран", "fav", "⭐"),
    "recent": ("недав", "recent", "истор", "history"),
    "sessions": ("сесси", "session", "биржи", "рынки", "market"),
    "vs": ("люди", "human", "vs"),
    "leagues": ("лиг", "чаты", "groups", "league"),
    "stats": ("стат", "stats", "мои", "my"),
    "invite": ("приглас", "invite", "реф", "ref"),
    "digest": ("дайдж", "digest", "сводк", "обзор", "news"),
    "help": ("помощ", "help", "подсказ", "?"),
    "popular": ("попул", "popular", "хит", "hot"),
}
_FLAG_WORDS = {
    "top": ("топ", "top", "лучш", "best"),
    "otc": ("otc", "отс", "24/7"),
    "currency": ("валют", "fx", "forex", "currenc"),
    "crypto": ("крипт", "crypto", "coin"),
    "rising": ("раст", "рост", "gain", "rising", "🚀"),
    "falling": ("пада", "fall", "loser", "📉"),
}
# «@бот сделки» — the owner's trade posts (trade_posts.py). Checked before every other word,
# so «мои сделки» is not «мои» (stats).
_TRADE_WORDS = ("сделк", "сдел", "trade")
_TRADE_FILLER = ("мои", "моя", "мою", "my", "last", "последн")

_TIMEFRAMES = {"1м": "1m", "1m": "1m", "м1": "1m", "5м": "5m", "5m": "5m", "м5": "5m", "15м": "15m", "15m": "15m",
               "м15": "15m", "1ч": "1h", "1h": "1h", "ч1": "1h", "час": "1h", "h1": "1h"}
# 12. Plain words → symbol fragments.
_ALIASES = (("евро", "eur"), ("euro", "eur"), ("доллар", "usd"), ("бакс", "usd"), ("dollar", "usd"),
            ("фунт", "gbp"), ("pound", "gbp"), ("иен", "jpy"), ("йен", "jpy"), ("yen", "jpy"),
            ("франк", "chf"), ("franc", "chf"), ("юан", "cny"), ("yuan", "cny"), ("рубл", "rub"),
            ("канад", "cad"), ("австрал", "aud"), ("новозел", "nzd"), ("биткоин", "btc"), ("битк", "btc"),
            ("bitcoin", "btc"), ("эфир", "eth"), ("ether", "eth"), ("лайткоин", "ltc"), ("рипл", "xrp"),
            ("солан", "sol"), ("золот", "xau"), ("gold", "xau"), ("серебр", "xag"), ("silver", "xag"))


# ─────────────────────────── query ───────────────────────────

@dataclass
class Intent:
    category: str | None = None
    rest: str = ""                       # words after «зал»: the hall's name
    top: bool = False
    otc: bool = False
    kind: str | None = None              # currency | crypto
    rising: bool = False
    falling: bool = False
    interval: str = "1m"
    words: list[str] = field(default_factory=list)   # symbol fragments
    calc: tuple[Decimal, int | None] | None = None

    @property
    def empty(self) -> bool:
        return not (self.category or self.pair_filter or self.calc)

    @property
    def pair_filter(self) -> bool:
        return bool(self.top or self.otc or self.kind or self.words or self.rising or self.falling)


def _norm(s: str) -> str:
    return s.lower().replace("ё", "е").strip()


def _alias(w: str) -> str:
    return next((frag for stem, frag in _ALIASES if w.startswith(stem)), w)


def parse_query(query: str) -> Intent:
    it = Intent()
    calc = extras.parse_calc(query)
    if calc:
        it.calc, it.category = calc, "calc"
        return it
    words = query.split()
    plain = [w.strip(",.;:!") for w in _norm(query).split()]
    if any(w.startswith(_TRADE_WORDS) for w in plain):
        it.category = "trades"
        for w in plain:
            if w and not w.startswith(_TRADE_WORDS) and not w.startswith(_TRADE_FILLER):
                frag = "".join(ch for ch in _alias(w) if ch.isalnum())
                if frag:
                    it.words.append(frag)
        return it
    if words and _norm(words[0]).startswith(_CAT_WORDS["hall"]):
        it.category, it.rest = "hall", " ".join(words[1:])
        return it
    for raw_w in _norm(query).split():
        w = raw_w.strip(",.;:!")
        if not w:
            continue
        if w in _TIMEFRAMES:
            it.interval = _TIMEFRAMES[w]
            continue
        cat = next((c for c, stems in _CAT_WORDS.items() if w.startswith(stems)), None)
        if cat and it.category is None:
            it.category = cat
            continue
        flag = next((f for f, stems in _FLAG_WORDS.items() if w.startswith(stems)), None)
        if flag in ("top", "otc", "rising", "falling"):
            setattr(it, flag, True)
        elif flag in ("currency", "crypto"):
            it.kind = flag
        else:
            frag = "".join(ch for ch in _alias(w) if ch.isalnum())
            if frag:
                it.words.append(frag)
    if it.pair_filter and it.category in (None, "pairs"):
        it.category = "pairs"
    return it


# ─────────────────────────── pairs ───────────────────────────

def pretty(pair: dict[str, Any]) -> str:
    from bot.league.service import pretty_symbol
    return pretty_symbol(pair)


def payout_of(pair: dict[str, Any]) -> int:
    try:
        return int(float(pair.get("payout") or 0))
    except (TypeError, ValueError):
        return 0


def tradable(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Open pairs with a payout, best payout first (ties by symbol)."""
    ok = [p for p in pairs if p.get("id") is not None and payout_of(p) > 0
          and p.get("scheduled_until", 0) in (0, None)]
    return sorted(ok, key=lambda p: (-payout_of(p), pretty(p)))


def _hay(p: dict[str, Any]) -> str:
    return "".join(ch for ch in pretty(p).lower() if ch.isalnum())


def pick_pairs(pairs: list[dict[str, Any]], it: Intent) -> list[dict[str, Any]]:
    out = []
    for p in pairs:
        if it.top and payout_of(p) < TOP_PAYOUT:
            continue
        if it.otc and not p.get("is_otc"):
            continue
        if it.kind and str(p.get("type") or "") != it.kind:
            continue
        if any(w not in _hay(p) for w in it.words):
            continue
        out.append(p)
    return out


_pairs_cache: tuple[float, list[dict[str, Any]]] = (0.0, [])


async def load_pairs() -> list[dict[str, Any]]:
    """Broker pairs, cached for a minute (every keystroke is an inline query)."""
    global _pairs_cache
    stamp, cached = _pairs_cache
    if cached and time.monotonic() - stamp < _PAIRS_TTL:
        return cached
    from bot.league.service import _api
    from bot.services.broker_api import BrokerError
    try:
        async with await _api() as api:
            pairs = tradable(await api.pairs_binary())
    except (BrokerError, OSError, ValueError, KeyError) as exc:
        logger.warning("inline pairs failed: %s", exc)
        return cached
    _pairs_cache = (time.monotonic(), pairs)
    return pairs


def by_ids(pairs: list[dict[str, Any]], ids: list[str]) -> list[dict[str, Any]]:
    index = {str(p["id"]): p for p in pairs}
    return [index[i] for i in ids if i in index]


# ─────────────────────────── building cards ───────────────────────────

@dataclass
class Ctx:
    tg_id: int
    lang: str
    bot: str                 # bot username
    img_base: str = ""       # https host serving pictures, or "" (text cards)
    first_name: str = ""

    @property
    def bot_url(self) -> str:
        return (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{self.bot}"

    @property
    def ref(self) -> str:
        return f"{self.bot_url}?start=ref_{self.tg_id}"

    def img(self, name: str) -> str:
        return f"{self.img_base}/inline-cards/{name}.jpg" if self.img_base else ""

    def chart(self, pair_id: Any, interval: str, thumb: bool = False, now: float | None = None) -> str:
        """1–3. The pair's live chart picture; ?v= changes every minute so Telegram re-fetches it."""
        from bot.autopilot import core as autopilot
        if not self.img_base or not autopilot.enabled("charts"):
            return ""
        v = int((time.time() if now is None else now) // 60)
        return (f"{self.img_base}/inline-chart/{pair_id}.jpg?i={interval}&l={self.lang}&v={v}"
                + ("&s=t" if thumb else ""))


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def card(rid: str, title: str, desc: str, text: str, kb: InlineKeyboardMarkup | None,
         img: str = "", thumb: str = "") -> InlineQueryResultArticle:
    """Always an article, so the dropdown reads as a list. With a picture the
    message still looks like a photo post: a large preview above the text."""
    preview = (LinkPreviewOptions(url=img, prefer_large_media=True, show_above_text=True)
               if img else LinkPreviewOptions(is_disabled=True))
    thumb = thumb or img
    return InlineQueryResultArticle(
        id=rid[:64], title=title, description=desc,
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML",
                                                      link_preview_options=preview),
        reply_markup=kb, **({"thumbnail_url": thumb} if thumb else {}))


def _kind(pair: dict[str, Any], lang: str) -> str:
    k = str(pair.get("type") or "")
    return tr(f"kind_{k}" if k in ("currency", "crypto", "commodity", "stock", "index") else "kind_other", lang)


def _signed(ch: Decimal | None) -> str:
    return "—" if ch is None else f"{'+' if ch >= 0 else ''}{ch}"


def pair_text(p: dict[str, Any], x: Ctx, interval: str, snap: dict | None) -> tuple[str, str]:
    """(title, message text) of a pair card; with a fresh quote both show price and change (4)."""
    sym, pay = pretty(p), payout_of(p)
    if snap:
        tf = raw("tf", x.lang).get(interval, interval)
        return (tr("pair_title_live", x.lang, symbol=sym, price=snap["last"], change=_signed(snap["change"]), payout=pay),
                tr("pair_card_live", x.lang, symbol=sym, price=snap["last"], change=_signed(snap["change"]), tf=tf,
                   payout=pay))
    return tr("pair_title", x.lang, symbol=sym, payout=pay), tr("pair_card", x.lang, symbol=sym, payout=pay)


def pair_kb(p: dict[str, Any], x: Ctx, interval: str) -> InlineKeyboardMarkup:
    ai_word = "ии" if x.lang == "ru" else "ai"
    return _kb([InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)],
               [InlineKeyboardButton(text=tr("btn_refresh", x.lang), callback_data=f"ip:r:{p['id']}:{interval}:{x.tg_id}"),
                InlineKeyboardButton(text=tr("btn_fav", x.lang), callback_data=f"ip:f:{p['id']}"),
                InlineKeyboardButton(text=tr("btn_ai", x.lang),
                                     switch_inline_query_current_chat=f"{ai_word} {_hay(p)}")],
               [InlineKeyboardButton(text=tr("btn_more_pairs", x.lang), switch_inline_query_current_chat="пары")])


def pair_card(p: dict[str, Any], x: Ctx, interval: str = "1m", snap: dict | None = None) -> InlineQueryResultArticle:
    if snap is None:
        snap = quotes.snapshot(quotes.peek(str(p["id"]), interval))
    title, text = pair_text(p, x, interval, snap)
    suffix = "" if interval == "1m" else f":{interval}"
    return card(f"p:{p['id']}{suffix}", title, tr("pair_desc", x.lang, kind=_kind(p, x.lang)), text,
                pair_kb(p, x, interval), x.chart(p["id"], interval) or x.img("in-market"),
                x.chart(p["id"], interval, thumb=True))


async def pair_cards(pairs: list[dict[str, Any]], x: Ctx, interval: str = "1m") -> list[InlineQueryResultArticle]:
    """Cards for a short list get a fresh quote; long lists use what is cached this minute."""
    snaps = await quotes.snapshots([str(p["id"]) for p in pairs], interval) if len(pairs) <= PREFETCH else {}
    return [pair_card(p, x, interval, snaps.get(str(p["id"]))) for p in pairs]


def filter_cards(pairs: list[dict[str, Any]], x: Ctx) -> list[InlineQueryResultArticle]:
    """Ready sets the receiver keeps browsing inline in their own chat."""
    defs = (("top", "qf_top", "топ", Intent(top=True)), ("otc", "qf_otc", "otc", Intent(otc=True)),
            ("fx", "qf_fx", "валюты", Intent(kind="currency")), ("crypto", "qf_crypto", "крипто", Intent(kind="crypto")))
    out = []
    for key, label_key, word, it in defs:
        found = pick_pairs(pairs, it)
        if len(found) < 2:
            continue
        label = tr(label_key, x.lang)
        lines = "\n".join(f"• {pretty(p)} · {payout_of(p)}%" for p in found[:8])
        kb = _kb([InlineKeyboardButton(text=tr("btn_show", x.lang), switch_inline_query_current_chat=word)],
                 [InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)])
        out.append(card(f"qf:{key}", f"{label} · {len(found)}", tr("qf_desc", x.lang),
                        tr("qf_card", x.lang, label=label, lines=lines), kb,
                        x.chart(found[0]["id"], "1m") or x.img("in-market")))
    return out


def post_cards(x: Ctx) -> list[InlineQueryResultArticle]:
    open_btn = [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]
    return [
        card("post:short", tr("p_short_t", x.lang), tr("p_short_d", x.lang),
             tr("p_short", x.lang, welcome=_welcome()), _kb(open_btn), x.img("in-market")),
        card("post:how", tr("p_how_t", x.lang), tr("p_how_d", x.lang),
             tr("p_how", x.lang), _kb(open_btn), x.img("level-1")),
    ] + ([] if not games() else [
        card("post:dare", tr("p_dare_t", x.lang), tr("p_dare_d", x.lang), tr("p_dare", x.lang),
             _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), switch_inline_query_current_chat="раунд")],
                 open_btn), x.img("level-3")),
    ])


async def section_cards(x: Ctx, pairs: list[dict[str, Any]] | None = None) -> list[InlineQueryResultArticle]:
    from bot.league import store
    open_btn = [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]
    out: list[InlineQueryResultArticle] = []
    week = store.week_key()
    rank, row = await store.standing(week, x.tg_id) if games() else (None, None)
    if rank and row:
        out.append(card("s:rank", tr("s_rank_t", x.lang, rank=rank), tr("s_rank_d", x.lang),
                        tr("s_rank", x.lang, rank=rank, week=week, points=row["points"]),
                        _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), url=x.ref)]), x.img("level-5")))
    out += ([await extras.me_card(x)] if games() else []) + [await extras.invite_card(x)]
    out.append(card("s:demo", tr("s_demo_t", x.lang), tr("s_demo_d", x.lang, welcome=_welcome()),
                    tr("s_demo", x.lang, welcome=_welcome()), _kb(open_btn), x.img("level-2")))
    if games():
        out += [await extras.top_card(x), await extras.vs_card(x), await extras.leagues_card(x)]
    out.append(extras.sessions_card(x))
    if pairs:
        out.append(await extras.digest_card(x, pairs))
    if games():
        out.append(
        card("s:group", tr("s_group_t", x.lang), tr("s_group_d", x.lang), tr("s_group", x.lang),
             _kb([InlineKeyboardButton(text=tr("btn_add_group", x.lang), url=f"https://t.me/{x.bot}?startgroup=league")],
                 open_btn), x.img("level-4")))
    out += [
        extras.help_card(x),
        card("s:faq", tr("s_faq_t", x.lang), tr("s_faq_d", x.lang), tr("s_faq", x.lang), _kb(open_btn)),
        card("s:safe", tr("s_safe_t", x.lang), tr("s_safe_d", x.lang), tr("s_safe", x.lang, bot=x.bot),
             _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=f"https://t.me/{x.bot}")])),
    ]
    return out


async def hall_cards(x: Ctx, rest: str = "") -> list[InlineQueryResultArticle]:
    from bot.autopilot import core as autopilot
    from bot.floor.handlers import board_article, hall_article
    if not games() or not autopilot.enabled("hall"):
        return []
    return [await hall_article(x.tg_id, x.first_name, rest, x.lang), await board_article(x.lang, x.bot)]


async def round_cards(x: Ctx) -> list[InlineQueryResultArticle]:
    from bot.autopilot import core as autopilot
    from bot.league.handlers import round_article
    if not games() or not autopilot.enabled("round"):
        return []
    item = await round_article(x.lang)
    return [item] if item is not None else []


async def ai_cards(pairs: list[dict[str, Any]], it: Intent, x: Ctx) -> list[InlineQueryResultArticle]:
    from bot.autopilot import core as autopilot
    from bot.inline_menu import live_ai
    if not games() or not autopilot.enabled("ai_cards"):
        return []
    found = pick_pairs(pairs, it) if it.pair_filter else [p for p in pairs if p.get("type") == "currency"] or pairs
    return [await live_ai.article(p, x.tg_id, x.lang, x.bot) for p in found[:AI_CARDS]]


async def _owner(tg_id: int) -> bool:
    from bot.autopilot import core as autopilot
    try:
        return await autopilot.is_owner(tg_id)
    except Exception:  # noqa: BLE001 — no answer about rights = no rights
        logger.exception("inline owner check failed")
        return False


async def trade_cards(x: Ctx, words: list[str] | None = None) -> list[InlineQueryResultArticle | InlineQueryResultPhoto]:
    """Owner/admin trade cards. Demo numbers may only be sent with an attached, marked photo."""
    from bot.inline_menu import trade_posts as tp
    from bot.services import channel_results as results
    from bot.services.channel_posts import keyboard
    lang = tp.lang_of_post(x.lang)
    trades = await tp.profitable(words)
    if not trades:
        return [_empty("t-none", "trades_none_t", "trades_none_d", x)]
    names = await results.asset_names(sorted({t.asset_id for t in trades if t.asset_id is not None}))
    items = [(t, results.pretty(t.asset_id, names)) for t in trades]
    real_items = [(t, asset) for t, asset in items if not t.is_demo]
    texts = await tp.words_for(real_items, lang) if real_items else {}
    kb = keyboard("series", lang) if real_items else None
    kb = kb if kb and kb.inline_keyboard else None
    out = []
    for t, asset in items:
        if t.is_demo:
            name = tp.card_name(t.id, lang, demo_photo=True)
            if not x.img_base.startswith("https://") or not name:
                continue
            photo = f"{x.img_base}/inline-trade-demo/{name}"
            # No input_message_content: Telegram must send the photo, not a
            # text article whose optional preview can disappear.
            out.append(InlineQueryResultPhoto(
                id=f"t:{t.id}", photo_url=photo, thumbnail_url=photo,
                title=tp.title(t, asset, lang), description=tp.description(t, lang),
                caption=tp.demo_photo_caption(t, asset, lang), parse_mode="HTML",
                reply_markup=_kb([InlineKeyboardButton(
                    text="Открыть бота" if lang == "ru" else "Open the bot", url=x.bot_url)]),
            ))
            continue
        name = tp.card_name(t.id, lang)
        img = f"{x.img_base}/inline-trade/{name}" if x.img_base and name else ""
        hook, cta = texts[t.id]
        text = tp.post_text(t, asset, lang, hook, cta)
        out.append(card(f"t:{t.id}", tp.title(t, asset, lang), tp.description(t, lang), text, kb, img,
                        thumb=x.img("in-market")))
    return out or [_empty("t-none", "trades_none_t", "trades_none_d", x)]


def _empty(rid: str, title_key: str, desc_key: str, x: Ctx) -> InlineQueryResultArticle:
    return card(rid, tr(title_key, x.lang), tr(desc_key, x.lang), tr("help_card", x.lang, bot=x.bot),
                _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))


def _page(items: list, start: int, size: int) -> tuple[list, str]:
    page = items[start:start + size]
    return page, (str(start + size) if start + size < len(items) else "")


def _unique(items: list[InlineQueryResultArticle | InlineQueryResultPhoto]) -> list[InlineQueryResultArticle | InlineQueryResultPhoto]:
    seen, out = set(), []
    for r in items:
        if r.id not in seen:
            seen.add(r.id)
            out.append(r)
    return out


async def build_results(query: str, offset: str, x: Ctx) -> tuple[list[InlineQueryResultArticle | InlineQueryResultPhoto], str]:
    """Every result for one query: the home list, a category, or found pairs (paged)."""
    it = parse_query(query)
    try:
        start = max(0, int(offset or 0))
    except ValueError:
        start = 0
    if start > 0 and it.category not in (None, "pairs"):
        return [], ""
    res, nxt = await _build(it, start, x)
    return _unique(res)[:MAX_RESULTS], nxt


async def _build(it: Intent, start: int, x: Ctx) -> tuple[list[InlineQueryResultArticle | InlineQueryResultPhoto], str]:
    if it.category == "trades":
        if await _owner(x.tg_id):
            return await trade_cards(x, it.words), ""
        it.category = "menu"           # not an admin: «сделки» opens the ordinary sections
    simple = {"hall": lambda: hall_cards(x, it.rest), "round": lambda: round_cards(x),
              "board": lambda: _one(extras.top_card(x)), "vs": lambda: _one(extras.vs_card(x)),
              "leagues": lambda: _one(extras.leagues_card(x)), "stats": lambda: _one(extras.me_card(x)),
              "invite": lambda: _one(extras.invite_card(x))}
    if it.category in _GAME_CATS and not games():
        it.category = "menu"          # «раунд», «зал», «топ»… без надстроек → обычные разделы MINT
    if it.category in simple:
        return await simple[it.category](), ""
    if it.category == "posts":
        return await extras.by_popularity(post_cards(x)), ""
    if it.category == "sessions":
        return [extras.sessions_card(x)], ""
    if it.category == "help":
        return [extras.help_card(x)], ""

    pairs = await load_pairs()
    if it.category == "calc":
        stake, payout = it.calc
        if payout is None:
            payout = payout_of(pairs[0]) if pairs else None
        return ([extras.calc_card(x, stake, payout)] if payout else []), ""
    if it.category == "menu":
        return await extras.by_popularity(await section_cards(x, pairs)), ""
    if it.category == "popular":
        return await extras.by_popularity(post_cards(x) + await section_cards(x, pairs)), ""
    if it.category == "digest":
        return [await extras.digest_card(x, pairs)], ""
    if it.category == "ai":
        return await ai_cards(pairs, it, x), ""
    if it.category == "fav":
        favs = by_ids(pairs, await istore.favs(x.tg_id))
        return (await pair_cards(favs, x, it.interval) or [_empty("fav-empty", "fav_empty_t", "fav_empty_d", x)]), ""
    if it.category == "recent":
        rec = by_ids(pairs, await istore.recent(x.tg_id))
        return (await pair_cards(rec, x, it.interval) or [_empty("recent-empty", "recent_empty_t", "recent_empty_d", x)]), ""

    if it.category == "pairs":
        if it.rising or it.falling:
            return (await extras.mover_cards(x, pick_pairs(pairs, it), rising=it.rising))[:MAX_RESULTS], ""
        found = pick_pairs(pairs, it)
        if start == 0 and it.words and 0 < len(found) <= 3:
            await istore.touch_recent(x.tg_id, str(found[0]["id"]))       # 11. a precise search is remembered
        if start == 0 and len(found) <= PREFETCH:
            page, nxt = await pair_cards(found, x, it.interval), ""
        else:
            page, nxt = _page([pair_card(p, x, it.interval) for p in found], start, PAGE)
        if start == 0 and not it.pair_filter:
            page = filter_cards(pairs, x) + page
        if start == 0 and not found:
            page = [card("nothing", tr("nothing_t", x.lang), tr("nothing_d", x.lang),
                         tr("p_short", x.lang, welcome=_welcome()),
                         _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))] + post_cards(x)
        return page, nxt

    # Empty query. Later pages are just more pairs, so every pair is reachable by scrolling.
    if start > 0:
        return _page([pair_card(p, x) for p in pairs], start, PAGE)
    favs = by_ids(pairs, await istore.favs(x.tg_id))
    rec = [p for p in by_ids(pairs, await istore.recent(x.tg_id)) if p not in favs]
    home = (await hall_cards(x))[:1]          # the Live Hall leads the menu
    home += await round_cards(x)
    home += filter_cards(pairs, x)
    home += [pair_card(p, x) for p in favs + rec]                          # 10–11
    home += [pair_card(p, x) for p in pairs[:HOME_PAIRS] if p not in favs and p not in rec]
    home += await extras.by_popularity(post_cards(x) + await section_cards(x))   # 25 (no digest: it fetches 12 quotes)
    return home, (str(HOME_PAIRS) if len(pairs) > HOME_PAIRS else "")


async def _one(coro) -> list:
    return [await coro]


def _welcome() -> int:
    from bot.services.levels import WELCOME_MINTS
    return WELCOME_MINTS


async def console_text(tg_id: int, lang: str) -> str:
    """The personal button above the results."""
    from bot.db.database import get_lead
    from bot.league import store
    lead = await get_lead(tg_id) or {}
    if lead.get("access_token_enc") or lead.get("binodex_user_id"):
        rank, _ = await store.standing(store.week_key(), tg_id) if games() else (None, None)
        tokens = int(lead.get("tokens") or 0)
        return tr("console_rank", lang, tokens=tokens, rank=rank) if rank else tr("console_reg", lang, tokens=tokens)
    return tr("console_new", lang, welcome=_welcome())


def picker(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    """The bot's reply to ?start=cats: each category re-opens the inline field in a chat the user picks."""
    ru = lang_of(lang) == "ru"
    rows = [[InlineKeyboardButton(text=tr(key, lang), switch_inline_query=ru_word if ru else en_word)]
            for key, ru_word, en_word in CATEGORIES if games() or key not in ("cat_hall", "cat_round")]
    rows.append([InlineKeyboardButton(text=tr("btn_home", lang), callback_data="trade:start")])
    return tr("picker", lang), InlineKeyboardMarkup(inline_keyboard=rows)


def _img_base() -> str:
    base = (settings.webapp_base or "").rstrip("/")
    return base if base.startswith("https://") else ""


# ─────────────────────────── handlers ───────────────────────────

@router.inline_query()
async def on_inline(query: InlineQuery) -> None:
    lang = lang_of(query.from_user.language_code)
    me = await query.bot.me()
    x = Ctx(tg_id=query.from_user.id, lang=lang, bot=me.username or "", img_base=_img_base(),
            first_name=query.from_user.first_name or "")
    results: list[InlineQueryResultArticle | InlineQueryResultPhoto] = []
    nxt = ""
    try:
        results, nxt = await build_results(query.query or "", query.offset or "", x)
    except Exception:  # noqa: BLE001 — a failed build still answers with the console button
        logger.exception("inline menu build failed")
    try:
        button_text = await console_text(query.from_user.id, lang)
    except Exception:  # noqa: BLE001
        button_text = tr("console_pick", lang)
    fresh = any(r.id.startswith(("hall:", "ai:", "t:")) for r in results)   # t: AI text may arrive a moment later   # single-use or minute-bound cards
    await query.answer(results, cache_time=0 if fresh else 10, is_personal=True, next_offset=nxt,
                       button=InlineQueryResultsButton(text=button_text, start_parameter=START_PARAM))


@router.chosen_inline_result()
async def on_chosen(chosen: ChosenInlineResult) -> None:
    """24. Count what is actually sent (needs /setinlinefeedback); remember pairs and AI cards."""
    rid = chosen.result_id or ""
    try:
        await istore.count_share(rid)
        if rid.startswith("p:"):
            await istore.touch_recent(chosen.from_user.id, rid[2:].split(":")[0])
        elif rid.startswith("ai:") and chosen.inline_message_id:
            await istore.remember_msg(rid[3:], chosen.inline_message_id, chosen.from_user.id,
                                      lang_of(chosen.from_user.language_code))
    except Exception:  # noqa: BLE001 — counters must never break sending
        logger.exception("inline chosen bookkeeping failed")


@router.callback_query(F.data.startswith("ip:f:"))
async def on_fav(cb: CallbackQuery) -> None:
    """10. ⭐ on a pair card: the presser's own favourites."""
    pid = cb.data.split(":", 2)[2]
    lang = lang_of(cb.from_user.language_code)
    pair = next((p for p in await load_pairs() if str(p["id"]) == pid), None)
    if pair is None:
        await cb.answer()
        return
    on = await istore.toggle_fav(cb.from_user.id, pid)
    await cb.answer(tr("fav_on" if on else "fav_off", lang, symbol=pretty(pair)), show_alert=on)


@router.callback_query(F.data.startswith("ip:r:"))
async def on_refresh(cb: CallbackQuery) -> None:
    """5. «🔄 Обновить» re-draws the pair card (price, change, chart) right in the chat."""
    parts = cb.data.split(":")
    if len(parts) != 5 or parts[3] not in quotes.INTERVALS:
        await cb.answer()
        return
    _, _, pid, interval, sender = parts
    pair = next((p for p in await load_pairs() if str(p["id"]) == pid), None)
    if pair is None:
        await cb.answer()
        return
    me = await cb.bot.me()
    x = Ctx(tg_id=int(sender) if sender.isdigit() else cb.from_user.id, lang=lang_of(cb.from_user.language_code),
            bot=me.username or "", img_base=_img_base())
    snap = quotes.snapshot(await quotes.candles(pid, interval))
    _, text = pair_text(pair, x, interval, snap)
    url = x.chart(pid, interval)
    if url:
        url += f"&r={int(time.time())}"
    preview = (LinkPreviewOptions(url=url, prefer_large_media=True, show_above_text=True)
               if url else LinkPreviewOptions(is_disabled=True))
    await cb.answer(tr("refreshed", x.lang))
    kw = {"inline_message_id": cb.inline_message_id} if cb.inline_message_id else \
        {"chat_id": cb.message.chat.id, "message_id": cb.message.message_id} if cb.message else None
    if kw is None:
        return
    try:
        await cb.bot.edit_message_text(text=text, reply_markup=pair_kb(pair, x, interval), parse_mode="HTML",
                                       link_preview_options=preview, **kw)
    except Exception as exc:  # noqa: BLE001 — "not modified" or a deleted card
        logger.info("pair refresh edit failed: %s", exc)


@router.callback_query(F.data.startswith("ia:"))
async def on_ai(cb: CallbackQuery) -> None:
    from bot.inline_menu import live_ai
    await live_ai.on_callback(cb)


@router.message(Command("inlinestats"))
async def on_stats(message: Message) -> None:
    """24. Which inline cards people actually send (admins only)."""
    from bot.autopilot import core as autopilot
    if not await autopilot.is_owner(message.from_user.id):
        return
    lang = lang_of(message.from_user.language_code)
    rows = await istore.share_stats(7)
    lines = "\n".join(f"{n:>5} · {kind}" for kind, n in rows)
    await message.answer(tr("stats_title", lang, lines=f"<pre>{lines}</pre>") if rows else tr("stats_empty", lang))


@router.message(CommandStart(deep_link=True, magic=F.args == START_PARAM), F.chat.type == "private")
async def on_start_cats(message: Message, command: CommandObject) -> None:
    from bot.db.database import ensure_lead
    from bot.i18n import detect_lang
    await ensure_lead(message.from_user.id, detect_lang(message.from_user.language_code))
    text, kb = picker(message.from_user.language_code or "")
    await message.answer(text, reply_markup=kb)


# ─────────────────────────── 1–3. the pair chart picture ───────────────────────────

_charts: dict[tuple, bytes] = {}


async def chart_jpeg(pair_id: str, interval: str, lang: str, thumb: bool, now: float | None = None) -> bytes | None:
    import asyncio
    from bot.inline_menu.chart import render
    now = time.time() if now is None else now
    from bot.autopilot import core as autopilot
    pair = next((p for p in await load_pairs() if str(p["id"]) == pair_id), None)
    if pair is None or not autopilot.enabled("charts"):
        return None
    key = (pair_id, interval, lang, thumb, int(now // 60))
    if key in _charts:
        return _charts[key]
    rows = await quotes.candles(pair_id, interval)
    tf = raw("tf", lang).get(interval, interval)
    jpeg = await asyncio.to_thread(render, pretty(pair), rows, chip=tr("chart_chip", lang, p=payout_of(pair)),
                                   badge=interval, footer=tr("chart_foot", lang), change_label=tf,
                                   thumb=thumb, now=now)
    if len(_charts) >= 256:
        _charts.clear()
    _charts[key] = jpeg
    return jpeg


async def handle_chart(request):
    from aiohttp import web
    name = request.match_info.get("name", "")
    pid = name[:-4] if name.endswith(".jpg") else name
    interval = request.query.get("i", "1m")
    if not pid.isdigit() or len(pid) > 12 or interval not in quotes.INTERVALS:
        raise web.HTTPNotFound()
    jpeg = await chart_jpeg(pid, interval, "ru" if request.query.get("l") == "ru" else "en",
                            request.query.get("s") == "t")
    if jpeg is None:
        raise web.HTTPNotFound()
    return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=60"})


async def handle_trade_card(request):
    """The card picture of one trade post: only names the bot signed (trade_posts.card_name)."""
    from aiohttp import web

    from bot.inline_menu import trade_posts as tp
    got = tp.parse_name(request.match_info.get("name", ""))
    if got is None:
        raise web.HTTPNotFound()
    try:
        jpeg = await tp.card_jpeg(*got)
    except Exception:  # noqa: BLE001 — a broken render is a missing picture, not a crash
        logger.exception("trade card render failed")
        jpeg = None
    if jpeg is None:
        raise web.HTTPNotFound()
    return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


async def handle_demo_trade_card(request):
    """Serve only the signed demo-specific JPEG; never return an unmarked variant."""
    from aiohttp import web

    from bot.inline_menu import trade_posts as tp
    got = tp.parse_name(request.match_info.get("name", ""), demo_photo=True)
    if got is None:
        raise web.HTTPNotFound()
    try:
        jpeg = await tp.card_jpeg(*got, demo_photo=True)
    except Exception as exc:  # noqa: BLE001 — no image means no photo post
        logger.warning("demo inline photo unavailable (%s)", type(exc).__name__)
        raise web.HTTPNotFound() from None
    if jpeg is None:
        raise web.HTTPNotFound()
    return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


def register_routes(app) -> None:
    app.router.add_get("/inline-chart/{name}", handle_chart)
    app.router.add_get("/inline-trade/{name}", handle_trade_card)
    app.router.add_get("/inline-trade-demo/{name}", handle_demo_trade_card)
