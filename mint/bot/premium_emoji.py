"""Premium emoji registry plus the owner-approved Binodex set.

Every id here was captured by the sniffer in bot/middleware/access_gate.py from
ШЕФ's admin account (var/custom_emoji_dump.jsonl, 2026-09-19 16:13 and 21:17).
Legacy ids remain approved. The owner also approved https://t.me/addemoji/binodex;
new ids are accepted only from Telegram’s verified custom emoji set receipt.

Telegram renders <tg-emoji emoji-id="…">fallback</tg-emoji> only in HTML
parse_mode. Clients that can't show the custom emoji fall back to the plain
character between the tags, so every call must pass a sensible fallback — the
text has to read correctly without a single custom emoji rendering.
"""

from __future__ import annotations

import asyncio
import logging
from io import BytesIO
import time
import unicodedata

from aiogram.exceptions import TelegramNetworkError, TelegramRetryAfter

logger = logging.getLogger(__name__)

# ШЕФ 2026-09-20: ОДНА ракета на весь продукт. Batch 1 привёз свою ракету
# (`5188481279963715781`), batch 2 — другую; два стиля в одном боте = халтура.
# Первая (batch 1) выпилена из реестра, значит `emoji()` её больше не пропустит
# и случайный возврат id в текст деградирует в обычный 🚀, а не во второй стиль.

# ── Batch 1 (16:13) — ШЕФ labelled each one with its intended job ──────────
DOWN = "5447183459602669338"        # 🔽 «вниз»
UP = "5449683594425410231"          # 🔼 «вверх»
CHART_SPIN = "5366222531504128151"  # 📊 «крутиться»
SCANNING = "5861877498517654958"    # 🔍 «сканирует»
CHECK = "5337006433084912502"       # ✅ «ставиться»
BOLT = "5258203794772085854"        # ⚡️ «бьет»
FIRE = "5424972470023104089"        # 🔥 «горит»
GOLD = "5301075711644153578"        # 🥇 «Голд»
SILVER = "5303516017572460859"      # 🥈 «Сильвер»
BRONZE = "5303470641242978062"      # 🥉 «бронз»
WRITING = "5350337715218949216"     # ✍️ «загрузка»

# ── Batch 2 (21:17) — sent without labels, named by their glyph ────────────
BOLT_ALT = "5431449001532594346"    # ⚡️
FIRE_ALT = "5420315771991497307"    # 🔥
BRAIN = "5237799019329105246"       # 🧠
TROPHY = "5409008750893734809"      # 🏆
ROCKET = "5445284980978621387"      # 🚀 — единственная ракета продукта
HOURGLASS = "5451646226975955576"   # ⌛️
BOOM = "5469785308386041323"        # 💥
GIFT = "5199749070830197566"        # 🎁
PARTY = "5436040291507247633"       # 🎉
CHART_BARS = "5431577498364158238"  # 📊
CHART_UP = "5373001317042101552"    # 📈
CHART_DOWN = "5361748661640372834"  # 📉
REFRESH = "5264727218734524899"     # 🔄
BALLOT = "5454096630372379732"      # ☑️
MEGAPHONE = "5469903029144657419"   # 📣
SPEAKING = "5370765563226236970"    # 🗣
ALIEN = "5370869711888194012"       # 👾
QUESTION = "5382187118216879236"    # ❓
MONEY = "5375296873982604963"       # 💰
BULB = "5472146462362048818"        # 💡

# ── Batch 3 (2026-09-20 12:07) — ШЕФ прислал пару кружков под исход сделки ──
RED = "5337017423906226569"         # 🔴 — LOSS
GREEN = "5339112148175959615"       # 🟢 — WIN

# ── Batch 4 (2026-09-21 16:21) — welcome-экран: приветствие, AI, тарифы ────
FINGER_DOWN = "5470177992950946662" # 👇 — указатель на кнопку
HAND_WAVE = "5472055112702629499"   # 👋 — приветствие
PERSON = "5373012449597335010"      # 👤 — профиль лида
PHONE = "5407025283456835913"       # 📱 — гайд «где найти PO ID»
DIAMOND = "5471952986970267163"     # 💎 — премиум-акцент
BACK_ARROW = "5440735760208637835"  # ◀️ — «назад»
ROBOT = "5372981976804366741"       # 🤖 — AI-бот

# ── Batch 5 (2026-09-22 15:39) — Screen 2 нижняя навигация ─────────────────
# ШЕФ прислал 🏠🪩⭐🎮📨📝 — приоритет 1 (кроме 🌐/📮/📋 которых нет в pack).
# 🪩 (disco ball) приехал на месте 🌐 (globe) — использовать НЕ будем, лежит
# в реестре fallback / если пригодится где-то.
HOUSE = "5465226866321268133"       # 🏠 — «Главное меню» на всех подэкранах
DISCO_BALL = "5375407018418904583"  # 🪩 — приехал вместо 🌐 (не подключаем)
STAR = "5435957248314579621"        # ⭐ — «Отзывы»
GAME = "5467583879948803288"        # 🎮 — «Демо торговля»
INCOMING_ENVELOPE = "5406631276042002796"  # 📨 — «Поделиться» (share sheet)
MEMO = "5334882760735598374"        # 📝 — был на «Скопировать ссылку», заменён LINK
GLOBE = "5399898266265475100"       # 🌍 — «Комьюнити» (2026-09-22)
LINK = "5375129357373165375"        # 🔗 — «Скопировать ссылку» (2026-09-22)
MONEY_WINGS = "5472030678633684592" # 💸 — «Как сделать депозит?» (2026-09-22)

# ── Batch 6 (2026-10-23 20:32) — ШЕФ прислал премиум-доллар для скрин-пушей ─
DOLLAR = "5409048419211682843"      # 💵 — «доллар», акцент денег в резах/пушах

# ── Batch 7 (2026-10-25 12:53) — head-акценты live-win карточки (ШЕФ) ───────
BOOM2 = "5276032951342088188"       # 💥 — начало строки «забрал профит»
CHART_UP2 = "5244837092042750681"   # 📈 — конец той же строки

# ── Batch 8 (2026-10-26 14:36) — пуш «вывод дня» (ШЕФ) ──────────────────────
MONEY_MOUTH = "5242551409232069476"  # 🤑 — акцент пуша истории выводов
CARD = "5281007837730841762"        # 💳 — тип оплаты «карта» в карточке депозита (ШЕФ 24.11)

# ── Batch 9 (2026-11-05 18:02) — DONE!-экран post-reg STARTER (ШЕФ) ─────────
DIAMOND2 = "5235630047959727475"     # 💎 — «Уровень: STARTER»
MONEY2 = "5224257782013769471"       # 💰 — «Демо-счет: $50,000»
FINGER_DOWN2 = "5231102735817918643" # 👇 — «Погнали тестировать»

# ── Batch 10 (2026-11-13) — ШЕФ: эмодзи монеты MINT, клеить ВСЕГДА к монете ─
MINT = "5427265776400771678"         # 🔥 — закреплённый эмодзи монеты Минт

# ── Batch 11 (2026-11-14) — ШЕФ: эмодзи для кнопки «Скопировать ссылку» ─────
COPY_LINK = "5426936842035439876"    # 🔥 — кнопка «Скопировать ссылку»

# ── Batch 12 (2026-11-20) — ШЕФ прислал стиль резалт-пушей (скрин результата) ─
HEART = "5195209135779521868"        # ❤️ — сигнатурный акцент резалт-пушей (×3 в шапке)
POINT_DOWN = "5305522282695768654"   # 👇 — CTA резалт-пушей «Включай автотрейд»

# ── Batch 13 (2026-11-20) — ШЕФ прислал ❌ для прогресс-бара калибровки ──────
CROSS = "5334878195185367136"        # ❌ — «не пройдено» в прогресс-баре калибровки
# 21.11.2026 — ШЕФ прислал в бота эталон кнопок (var/custom_emoji_dump.jsonl):
SLOT = "5235989279024373566"         # 🎰 — «Колесо Фортуны»
ZAP_TOPUP = "5425112825259401831"    # ⚡️ — «Пополнить и получить Минты»
# 22.11.2026 — ШЕФ прислал 2 пуша «подпишись на канал» (custom_emoji_dump.jsonl):
CHECK_CHANNEL = "5429501538806548545"  # ✅ — шапка пуша-канала №1
SMIRK = "5316764385362847093"          # 😏 — пуш-канала №2
# 26.11.2026 — ШЕФ прислал пуш «кружок + текст» про выводы (custom_emoji_dump.jsonl, mid 782276):
POINT_UP = "5469718869536940860"       # 👆 — «смотри кружок выше»
SALUTE = "5388640864924873161"         # 🫡 — «вместе с нашим комьюнити»

# id → the glyph it was sent as. Doubles as the allow-list: `emoji()` refuses
# anything not in here, so a hand-typed id can never reach a lead.
ALLOWED: dict[str, str] = {
    DOWN: "🔽", UP: "🔼", CHART_SPIN: "📊", SCANNING: "🔍", CHECK: "✅",
    BOLT: "⚡️", FIRE: "🔥", GOLD: "🥇", SILVER: "🥈",
    BRONZE: "🥉", WRITING: "✍️",
    BOLT_ALT: "⚡️", FIRE_ALT: "🔥", BRAIN: "🧠", TROPHY: "🏆",
    ROCKET: "🚀", HOURGLASS: "⌛️", BOOM: "💥", GIFT: "🎁", PARTY: "🎉",
    CHART_BARS: "📊", CHART_UP: "📈", CHART_DOWN: "📉", REFRESH: "🔄",
    BALLOT: "☑️", MEGAPHONE: "📣", SPEAKING: "🗣", ALIEN: "👾",
    QUESTION: "❓", MONEY: "💰", BULB: "💡",
    RED: "🔴", GREEN: "🟢",
    FINGER_DOWN: "👇", HAND_WAVE: "👋", PERSON: "👤", PHONE: "📱",
    DIAMOND: "💎", BACK_ARROW: "◀️", ROBOT: "🤖",
    HOUSE: "🏠", DISCO_BALL: "🪩", STAR: "⭐", GAME: "🎮",
    INCOMING_ENVELOPE: "📨", MEMO: "📝", GLOBE: "🌍", LINK: "🔗",
    MONEY_WINGS: "💸", DOLLAR: "💵",
    BOOM2: "💥", CHART_UP2: "📈",
    MONEY_MOUTH: "🤑", CARD: "💳",
    DIAMOND2: "💎", MONEY2: "💰", FINGER_DOWN2: "👇",
    MINT: "🔥", COPY_LINK: "🔥",
    HEART: "❤️", POINT_DOWN: "👇",
    CROSS: "❌",
    SLOT: "🎰", ZAP_TOPUP: "⚡️",
    CHECK_CHANNEL: "✅", SMIRK: "😏",
    POINT_UP: "👆", SALUTE: "🫡",
}


# The public set name is fixed by the owner, not supplied by a prompt or a lead.
BRAND_SET = "binodex"
_PACK_TTL = 6 * 3600
_RETRY_TTL = 300
_pack: dict[str, tuple[str, ...]] = {}
_refresh_after = 0.0
_refresh_lock = asyncio.Lock()

# The owner's 30 Dec screenshot shows the Binodex set in eight columns.
# The set actually associates only four generic fallback glyphs with its
# artwork. These are zero-based positions of clearly identifiable symbols
# in that pictured layout, NOT invented Telegram ids.
# When the generic metadata labels a different drawing, prefer the verified artwork.
_VISUAL_READ_TIMEOUT = 6.0
_VISUAL_LAYOUT_GLYPHS = frozenset({"⚡", "🔥", "❤", "💎"})
_VISUAL_PREFER = frozenset({"⚡", "🔥"})
_VISUAL_SLOTS = {
    32: ("check", ("✅", "✔", "☑")),             # row 5, user's reported case first
    6: ("chart", ("📈", "📊")),                    # row 1
    13: ("globe", ("🌍", "🌎", "🌏", "🌐")),
    37: ("rocket", ("🚀",)),
    24: ("speaker", ("📣", "📢")),              # row 4
    25: ("bolt", ("⚡",)),
    26: ("star", ("⭐",)),
    27: ("dollar", ("💲",)),
    29: ("link", ("🔗",)),
    30: ("bell", ("🔔",)),
    31: ("exclamation", ("❗",)),
    33: ("question", ("❓",)),
    34: ("fire", ("🔥",)),
    0: ("shield", ("🛡",)),
    1: ("medal", ("🏅",)),
    10: ("compass", ("🧭",)),
    17: ("key", ("🔑", "🗝")),
    23: ("window", ("🖥",)),
    28: ("unlocked", ("🔓",)),
    35: ("flag", ("🚩",)),
}


def _glyph(value: str) -> str:
    return value.replace("\ufe0f", "").replace("\ufe0e", "")


def _simple_emoji(value: object) -> bool:
    # Only single-symbol emoji (with an optional presentation selector). Never
    # accept arbitrary text, URLs, whole grapheme sequences or markup as a key.
    if not isinstance(value, str) or len(value) > 2 or len(_glyph(value)) != 1:
        return False
    char = _glyph(value)
    # Do not treat letterlike/copyright symbols as decorative merely because
    # Telegram associates them with an emoji; accept common symbol emoji ranges.
    code = ord(char)
    return (unicodedata.category(char) == "So" and (code >= 0x1F000
            or 0x2300 <= code <= 0x27FF or 0x2B00 <= code <= 0x2BFF
            or char in {_glyph(glyph) for glyph in ALLOWED.values()}))


def _sticker_icon(sticker) -> str | None:
    icon = getattr(sticker, "custom_emoji_id", None)
    if (getattr(sticker, "type", None) == "custom_emoji"
            and isinstance(icon, str) and icon.isascii() and icon.isdigit()
            and 1 <= len(icon) <= 20 and int(icon) != 0):
        return icon
    return None


def parse_brand_set(sticker_set) -> dict[str, tuple[str, ...]]:
    if (str(getattr(sticker_set, "name", "")).casefold() != BRAND_SET
            or getattr(sticker_set, "sticker_type", None) != "custom_emoji"):
        raise ValueError("unexpected custom emoji set receipt")
    stickers = getattr(sticker_set, "stickers", None)
    if not isinstance(stickers, (list, tuple)):
        raise ValueError("missing custom emoji set stickers")
    found: dict[str, list[str]] = {}
    for sticker in stickers:
        glyph = getattr(sticker, "emoji", None)
        icon = _sticker_icon(sticker)
        if not _simple_emoji(glyph) or icon is None:
            continue
        key = _glyph(glyph)
        if icon not in found.setdefault(key, []):
            found[key].append(icon)
    return {key: tuple(ids) for key, ids in found.items()}


async def _visual_aliases(bot, sticker_set, direct: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """Use screenshot positions only as candidate hints, not proof of identity.

    A reordering or replacement can have the same generic association labels.
    Each missing glyph requires a match to the owner's visual silhouette from
    the actual public Telegram thumbnail. No matching thumbnail: no alias.
    """
    stickers = sticker_set.stickers
    if (str(getattr(sticker_set, "title", "")).strip().casefold() != BRAND_SET
            or set(direct) != _VISUAL_LAYOUT_GLYPHS
            or not 40 <= len(stickers) <= 200
            or not callable(getattr(bot, "download", None))):
        return {}
    ids = tuple(_sticker_icon(sticker) for sticker in stickers)
    if any(icon is None for icon in ids) or len(set(ids)) != len(ids):
        return {}

    from bot.brand_visuals import confirmed_visual

    semaphore = asyncio.Semaphore(3)

    class BoundedBuffer(BytesIO):
        def write(self, data):
            if self.tell() + len(data) > 256 * 1024:
                raise ValueError("visual thumbnail exceeds size limit")
            return super().write(data)

    async def confirm(position, shape, glyphs):
        aliases = [glyph for glyph in glyphs if glyph not in direct or glyph in _VISUAL_PREFER]
        if not aliases:
            return {}
        try:
            sticker = stickers[position]
            thumb = getattr(sticker, "thumbnail", None)
            if thumb is None and not getattr(sticker, "is_animated", True) and not getattr(sticker, "is_video", True):
                thumb = sticker
            size = getattr(thumb, "file_size", None)
            if thumb is None or (size is not None and size > 256 * 1024):
                return {}
            async with semaphore:
                buffer = BoundedBuffer()
                await bot.download(thumb, destination=buffer, timeout=2)
            if confirmed_visual(buffer.getvalue(), shape):
                return {glyph: (ids[position],) for glyph in aliases}
        except Exception:
            # Public artwork read failed; never log credentials, file ids or
            # invent a visual correspondence. The exact metadata still works.
            return {}
        return {}

    tasks = [asyncio.create_task(confirm(position, shape, glyphs))
             for position, (shape, glyphs) in _VISUAL_SLOTS.items()]
    try:
        done, _ = await asyncio.wait(tasks, timeout=_VISUAL_READ_TIMEOUT)
        # A slow unrelated icon must not discard an already verified check.
        return {glyph: icons for task in done for glyph, icons in task.result().items()}
    finally:
        pending = [task for task in tasks if not task.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def refresh_brand_pack(bot) -> bool:
    """Read only the named Telegram set, once per TTL. A failed read leaves legacy behaviour intact."""
    global _pack, _refresh_after
    get_set = getattr(bot, "get_sticker_set", None)
    if not callable(get_set):
        return bool(_pack)
    if time.monotonic() < _refresh_after:
        return bool(_pack)
    async with _refresh_lock:
        if time.monotonic() < _refresh_after:
            return bool(_pack)
        try:
            receipt = await asyncio.wait_for(get_set(BRAND_SET), timeout=3.0)
            pack = parse_brand_set(receipt)
            if not pack:
                raise ValueError("no usable custom emoji in set")
        except (TimeoutError, TelegramNetworkError, TelegramRetryAfter):
            _refresh_after = time.monotonic() + _RETRY_TTL
            logger.warning("Binodex emoji set refresh delayed (cached: %s)", bool(_pack))
            return bool(_pack)
        except Exception:
            # Do not retain outdated pack ids, log Telegram tokens/URLs or fail a post.
            _pack = {}
            _refresh_after = time.monotonic() + _RETRY_TTL
            logger.warning("Binodex emoji set unavailable; using existing emoji")
            return False
        # Make exact Telegram associations available immediately; ordinary
        # concurrent sends never wait behind the optional artwork checks.
        _pack = pack
        _refresh_after = time.monotonic() + _PACK_TTL
        aliases = await _visual_aliases(bot, receipt, pack)
        _pack = pack | {glyph: icons + tuple(icon for icon in pack.get(glyph, ()) if icon not in icons)
                        for glyph, icons in aliases.items()}
        logger.info("Binodex emoji set verified: %d glyphs (%s); visual aliases=%d (%s)",
                    len(pack), " ".join(pack), len(aliases), " ".join(sorted(aliases)))
        return True


# These visuals are assigned to a specific product role, not merely a glyph.
_ROLE_SPECIFIC = frozenset({MINT, COPY_LINK, ZAP_TOPUP, CHECK_CHANNEL})


def brand_icon(emoji_id: str, fallback: str | None = None) -> str:
    """Prefer a verified set id with the same glyph; preserve explicit product-specific icons."""
    known = ALLOWED.get(emoji_id)
    if known is None or emoji_id in _ROLE_SPECIFIC:
        return emoji_id
    if fallback and _glyph(fallback) != _glyph(known):
        return emoji_id
    ids = _pack.get(_glyph(known), ())
    if not ids or emoji_id in ids:
        return emoji_id
    return ids[0]


def brand_glyphs() -> tuple[str, ...]:
    return tuple(_pack)


def brand_mark() -> tuple[str, str] | None:
    """A decorative mark from the verified pack, even when a template uses different glyphs."""
    if not _pack:
        return None
    for glyph in ("🟢", "💎", "⭐", "✨", "⚡", "🔥"):
        if glyph in _pack:
            return glyph, _pack[glyph][0]
    glyph, ids = next(iter(_pack.items()))
    return glyph, ids[0]


def verified_brand_ids() -> frozenset[str]:
    return frozenset(icon for ids in _pack.values() for icon in ids)


def brand_id_for_glyph(glyph: str) -> str | None:
    if not _simple_emoji(glyph):
        return None
    ids = _pack.get(_glyph(glyph), ())
    return ids[0] if ids else None


def brand_emoji(glyph: str) -> str | None:
    """A tag for a verified glyph in the approved set; None means no matching emoji."""
    icon = brand_id_for_glyph(glyph)
    return f'<tg-emoji emoji-id="{icon}">{glyph}</tg-emoji>' if icon else None


def emoji(emoji_id: str, fallback: str | None = None) -> str:
    """<tg-emoji> wrapper for one approved id.

    Unknown id → the plain fallback (or the empty string). Sending an id the
    bot has no right to would make Telegram drop the whole entity, so an
    unapproved id degrades to text instead of silently mangling the message.
    """
    known = ALLOWED.get(emoji_id)
    text = fallback or known or ""
    if known is None:
        return text
    return f'<tg-emoji emoji-id="{emoji_id}">{text}</tg-emoji>'
