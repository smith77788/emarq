"""Advanced inline menu: in any chat a user types @<bot> and sends a ready card.

Ported from the Trump Curves inline menu (velvet-house-concierge, src/bot/inline.ts):
• Results are a readable list (article type): thumbnail, title, one line of detail.
  Cards with a picture still go out looking like a photo post: the image rides a
  large link preview above the text.
• A personal console sits above the results (the user's Mints, or the demo offer).
  It opens a category picker in the bot (?start=cats) whose buttons bring the user
  back to the chat with the inline field already filtered. Nothing is sent until
  the user taps a ready card.
• The query understands words: «раунд», «пары», «посты», «разделы», and pair
  filters «топ», «otc», «валюты», «крипто» or any symbol fragment («eur», «btc»).
  Filters combine: «otc eur».
• Quick-filter cards: a ready set (top payouts, OTC, …) the receiver can keep
  browsing in their own chat (switch_inline_query_current_chat).
• Every button carries the sender's referral (?start=ref_<tg_id>).
• Pairs are paged on scroll through next_offset.

MINT data only: real broker payouts, real World Round standings. No profit claims.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, InlineQuery,
                           InlineQueryResultArticle, InlineQueryResultsButton,
                           InputTextMessageContent, LinkPreviewOptions, Message)

from bot.config import settings
from bot.inline_menu.texts import tr
from bot.league.texts import lang_of

logger = logging.getLogger(__name__)
router = Router(name="mint_inline_menu")

START_PARAM = "cats"       # ?start=cats → the category picker
PAGE = 20                  # pairs per page of inline results
HOME_PAIRS = 6             # pairs on the empty query
MAX_RESULTS = 50           # Telegram's cap per answer
TOP_PAYOUT = 90            # «топ» = broker payout ≥ 90 %
_PAIRS_TTL = 60.0

CATEGORIES = (("cat_hall", "зал", "hall"), ("cat_round", "раунд", "round"), ("cat_pairs", "пары", "pairs"),
              ("cat_posts", "посты", "posts"), ("cat_menu", "разделы", "sections"))

_CAT_WORDS = {
    "hall": ("зал", "hall", "арен", "arena"),
    "round": ("раунд", "round", "прогноз", "лига", "league"),
    "pairs": ("пар", "pair", "выплат", "payout", "актив", "asset"),
    "posts": ("пост", "post", "реклам", "promo"),
    "menu": ("раздел", "меню", "menu", "section"),
}
_FLAG_WORDS = {
    "top": ("топ", "top", "лучш", "best"),
    "otc": ("otc", "отс", "24/7"),
    "currency": ("валют", "fx", "forex", "currenc"),
    "crypto": ("крипт", "crypto", "coin"),
}


# ─────────────────────────── query ───────────────────────────

@dataclass
class Intent:
    category: str | None = None          # hall | round | pairs | posts | menu
    rest: str = ""                       # words after «зал»: the hall's name
    top: bool = False
    otc: bool = False
    kind: str | None = None              # currency | crypto
    words: list[str] = field(default_factory=list)   # free symbol fragments

    @property
    def empty(self) -> bool:
        return not (self.category or self.top or self.otc or self.kind or self.words)

    @property
    def pair_filter(self) -> bool:
        return bool(self.top or self.otc or self.kind or self.words)


def _norm(s: str) -> str:
    return s.lower().replace("ё", "е").strip()


def parse_query(query: str) -> Intent:
    it = Intent()
    words = query.split()
    if words and _norm(words[0]).startswith(_CAT_WORDS["hall"]):
        it.category, it.rest = "hall", " ".join(words[1:])
        return it
    for raw in _norm(query).split():
        w = raw.strip(",.;:!?")
        if not w:
            continue
        cat = next((c for c, stems in _CAT_WORDS.items() if w.startswith(stems)), None)
        if cat and it.category is None:
            it.category = cat
            continue
        if w.startswith(_FLAG_WORDS["top"]):
            it.top = True
        elif w.startswith(_FLAG_WORDS["otc"]):
            it.otc = True
        elif w.startswith(_FLAG_WORDS["currency"]):
            it.kind = "currency"
        elif w.startswith(_FLAG_WORDS["crypto"]):
            it.kind = "crypto"
        else:
            frag = "".join(ch for ch in w if ch.isalnum())
            if frag:
                it.words.append(frag)
    if it.pair_filter and it.category is None:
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


def pick_pairs(pairs: list[dict[str, Any]], it: Intent) -> list[dict[str, Any]]:
    out = []
    for p in pairs:
        if it.top and payout_of(p) < TOP_PAYOUT:
            continue
        if it.otc and not p.get("is_otc"):
            continue
        if it.kind and str(p.get("type") or "") != it.kind:
            continue
        hay = "".join(ch for ch in pretty(p).lower() if ch.isalnum())
        if any(w not in hay for w in it.words):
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


# ─────────────────────────── building cards ───────────────────────────

@dataclass
class Ctx:
    tg_id: int
    lang: str
    bot: str                 # bot username
    img_base: str = ""       # https host serving /inline-cards/, or "" (text cards)
    first_name: str = ""

    @property
    def bot_url(self) -> str:
        return (settings.bot_public_url or "").rstrip("/") or f"https://t.me/{self.bot}"

    @property
    def ref(self) -> str:
        return f"{self.bot_url}?start=ref_{self.tg_id}"

    def img(self, name: str) -> str:
        return f"{self.img_base}/inline-cards/{name}.jpg" if self.img_base else ""


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


def card(rid: str, title: str, desc: str, text: str, kb: InlineKeyboardMarkup | None,
         img: str = "") -> InlineQueryResultArticle:
    """Always an article, so the dropdown reads as a list. With a picture the
    message still looks like a photo post: a large preview above the text."""
    preview = (LinkPreviewOptions(url=img, prefer_large_media=True, show_above_text=True)
               if img else LinkPreviewOptions(is_disabled=True))
    return InlineQueryResultArticle(
        id=rid[:64], title=title, description=desc,
        input_message_content=InputTextMessageContent(message_text=text, parse_mode="HTML",
                                                      link_preview_options=preview),
        reply_markup=kb, **({"thumbnail_url": img} if img else {}))


def _kind(pair: dict[str, Any], lang: str) -> str:
    k = str(pair.get("type") or "")
    return tr(f"kind_{k}" if k in ("currency", "crypto", "commodity", "stock", "index") else "kind_other", lang)


def pair_card(p: dict[str, Any], x: Ctx) -> InlineQueryResultArticle:
    sym, pay = pretty(p), payout_of(p)
    kb = _kb([InlineKeyboardButton(text=tr("btn_try", x.lang), url=x.ref)],
             [InlineKeyboardButton(text=tr("btn_more_pairs", x.lang), switch_inline_query_current_chat="пары")])
    return card(f"p:{p['id']}", tr("pair_title", x.lang, symbol=sym, payout=pay),
                tr("pair_desc", x.lang, kind=_kind(p, x.lang)),
                tr("pair_card", x.lang, symbol=sym, payout=pay), kb, x.img("in-market"))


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
                        tr("qf_card", x.lang, label=label, lines=lines), kb, x.img("in-market")))
    return out


def post_cards(x: Ctx) -> list[InlineQueryResultArticle]:
    from bot.services.levels import WELCOME_MINTS
    open_btn = [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]
    return [
        card("post:short", tr("p_short_t", x.lang), tr("p_short_d", x.lang),
             tr("p_short", x.lang, welcome=WELCOME_MINTS), _kb(open_btn), x.img("in-market")),
        card("post:how", tr("p_how_t", x.lang), tr("p_how_d", x.lang),
             tr("p_how", x.lang), _kb(open_btn), x.img("level-1")),
        card("post:dare", tr("p_dare_t", x.lang), tr("p_dare_d", x.lang), tr("p_dare", x.lang),
             _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), switch_inline_query_current_chat="раунд")],
                 open_btn), x.img("level-3")),
    ]


async def section_cards(x: Ctx) -> list[InlineQueryResultArticle]:
    from bot.league import store
    from bot.services.levels import WELCOME_MINTS
    open_btn = [InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]
    out: list[InlineQueryResultArticle] = []
    week = store.week_key()
    rank, row = await store.standing(week, x.tg_id)
    if rank and row:
        out.append(card("s:rank", tr("s_rank_t", x.lang, rank=rank), tr("s_rank_d", x.lang),
                        tr("s_rank", x.lang, rank=rank, week=week, points=row["points"]),
                        _kb([InlineKeyboardButton(text=tr("btn_play", x.lang), url=x.ref)]), x.img("level-5")))
    out += [
        card("s:demo", tr("s_demo_t", x.lang), tr("s_demo_d", x.lang, welcome=WELCOME_MINTS),
             tr("s_demo", x.lang, welcome=WELCOME_MINTS), _kb(open_btn), x.img("level-2")),
        card("s:group", tr("s_group_t", x.lang), tr("s_group_d", x.lang), tr("s_group", x.lang),
             _kb([InlineKeyboardButton(text=tr("btn_add_group", x.lang), url=f"https://t.me/{x.bot}?startgroup=league")],
                 open_btn), x.img("level-4")),
        card("s:faq", tr("s_faq_t", x.lang), tr("s_faq_d", x.lang), tr("s_faq", x.lang), _kb(open_btn)),
        card("s:safe", tr("s_safe_t", x.lang), tr("s_safe_d", x.lang), tr("s_safe", x.lang, bot=x.bot),
             _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=f"https://t.me/{x.bot}")])),
    ]
    return out


async def hall_cards(x: Ctx, rest: str = "") -> list[InlineQueryResultArticle]:
    from bot.floor.handlers import board_article, hall_article
    return [await hall_article(x.tg_id, x.first_name, rest, x.lang), await board_article(x.lang, x.bot)]


async def round_cards(x: Ctx) -> list[InlineQueryResultArticle]:
    from bot.league.handlers import round_article
    item = await round_article(x.lang)
    return [item] if item is not None else []


def _page(items: list, start: int, size: int) -> tuple[list, str]:
    page = items[start:start + size]
    return page, (str(start + size) if start + size < len(items) else "")


async def build_results(query: str, offset: str, x: Ctx) -> tuple[list[InlineQueryResultArticle], str]:
    """Every result for one query: the home list, a category, or found pairs (paged)."""
    it = parse_query(query)
    try:
        start = max(0, int(offset or 0))
    except ValueError:
        start = 0

    if it.category == "hall":
        return (await hall_cards(x, it.rest) if start == 0 else []), ""
    if it.category == "round":
        return (await round_cards(x) if start == 0 else []), ""
    if it.category == "posts":
        return (post_cards(x) if start == 0 else []), ""
    if it.category == "menu":
        return (await section_cards(x) if start == 0 else []), ""

    pairs = await load_pairs()
    if it.category == "pairs":
        found = pick_pairs(pairs, it)
        page, nxt = _page([pair_card(p, x) for p in found], start, PAGE)
        if start == 0 and not it.pair_filter:
            page = filter_cards(pairs, x) + page
        if start == 0 and not found:
            page = [card("nothing", tr("nothing_t", x.lang), tr("nothing_d", x.lang),
                         tr("p_short", x.lang, welcome=_welcome()),
                         _kb([InlineKeyboardButton(text=tr("btn_open", x.lang), url=x.ref)]))] + post_cards(x)
        return page[:MAX_RESULTS], nxt

    # Empty query. Later pages are just more pairs, so every pair is reachable by scrolling.
    cards = [pair_card(p, x) for p in pairs]
    if start > 0:
        return _page(cards, start, PAGE)
    home = (await hall_cards(x))[:1]          # the Live Hall leads the menu
    home += await round_cards(x)
    home += filter_cards(pairs, x)
    home += cards[:HOME_PAIRS]
    home += post_cards(x)
    home += await section_cards(x)
    return home[:MAX_RESULTS], (str(HOME_PAIRS) if len(cards) > HOME_PAIRS else "")


def _welcome() -> int:
    from bot.services.levels import WELCOME_MINTS
    return WELCOME_MINTS


async def console_text(tg_id: int, lang: str) -> str:
    """The personal button above the results."""
    from bot.db.database import get_lead
    lead = await get_lead(tg_id) or {}
    if lead.get("access_token_enc") or lead.get("binodex_user_id"):
        return tr("console_reg", lang, tokens=int(lead.get("tokens") or 0))
    return tr("console_new", lang, welcome=_welcome())


def picker(lang: str) -> tuple[str, InlineKeyboardMarkup]:
    """The bot's reply to ?start=cats: each category re-opens the inline field in a chat the user picks."""
    ru = lang_of(lang) == "ru"
    rows = [[InlineKeyboardButton(text=tr(key, lang), switch_inline_query=ru_word if ru else en_word)]
            for key, ru_word, en_word in CATEGORIES]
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
    results: list[InlineQueryResultArticle] = []
    nxt = ""
    try:
        results, nxt = await build_results(query.query or "", query.offset or "", x)
    except Exception:  # noqa: BLE001 — a failed build still answers with the console button
        logger.exception("inline menu build failed")
    try:
        button_text = await console_text(query.from_user.id, lang)
    except Exception:  # noqa: BLE001
        button_text = tr("console_pick", lang)
    fresh = any(r.id.startswith("hall:") for r in results)   # a hall draft is single-use
    await query.answer(results, cache_time=0 if fresh else 10, is_personal=True, next_offset=nxt,
                       button=InlineQueryResultsButton(text=button_text, start_parameter=START_PARAM))


@router.message(CommandStart(deep_link=True, magic=F.args == START_PARAM), F.chat.type == "private")
async def on_start_cats(message: Message, command: CommandObject) -> None:
    from bot.db.database import ensure_lead
    from bot.i18n import detect_lang
    await ensure_lead(message.from_user.id, detect_lang(message.from_user.language_code))
    text, kb = picker(message.from_user.language_code or "")
    await message.answer(text, reply_markup=kb)
