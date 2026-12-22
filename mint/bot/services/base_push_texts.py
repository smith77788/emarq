"""Промо-пуши ОСНОВЫ (ШЕФ 26.11.2026): «кружок + текст под ним» и т.п.

Каждый пуш — разовый на лида, идёт в очереди основы между резами (push_dispatch).
Формат: сначала кружок (video_note), сразу под ним текст + кнопки по положению лида
(«бить всем по теме», ШЕФ 26.11 — см. lead_state/keyboard):
  • не зарег, разминку не начинал → «Запустить уровень 1»        (wu:go:next)
  • не зарег, разминка ур. 1–2   → «Следующий уровень»          (wu:go:next)
  • не зарег, разминка ур. ≥3    → «Открыть полный доступ»      (wu:unlock → рега)
  • зарег, депа нет              → «Запустить АВТОТРЕЙД ДЕМО» (красная) + «Внести депозит» (синяя)
  • задепал                      → «Вернуться в автотрейд»      (trade:start)
Тексты ШЕФа 1-в-1 (RU), переводы — bot/i18n/base_push_locales.json (36 локалей).
Чтобы добавить пуш: файл кружка в bot/assets/base_push/, запись в PROMOS + текст в локалях.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.premium_emoji import POINT_UP, SALUTE, emoji

logger = logging.getLogger(__name__)

_ROOT = Path(__file__).resolve().parents[2]
_LOC_FILE = _ROOT / "bot" / "i18n" / "base_push_locales.json"
_FID_FILE = _ROOT / "var" / "base_push_file_ids.json"

# Порядок = порядок в основе. id → кружок (файл).
PROMOS: list[tuple[str, Path]] = [
    ("note1", _ROOT / "bot" / "assets" / "base_push" / "note_1.mp4"),   # выводы на BinoDex
]


def _load(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


_LOC = _load(_LOC_FILE)


def text(pid: str, lang: str) -> str | None:
    loc = _LOC.get(lang) or _LOC.get("en")
    tpl = (loc or {}).get("texts", {}).get(pid)
    if tpl is None:
        return None
    return tpl.format(up=emoji(POINT_UP, "👆"), salute=emoji(SALUTE, "🫡"))


def lead_state(c: dict) -> str:
    """Положение лида для CTA (ШЕФ 26.11 «включи логику»):
    wu0 — не зарег, тестовый прогон (разминку) не начинал; wu1 — идёт разминка (ур. 1–2);
    unlock — разминка пройдена до оффера (ур. ≥3) → открыть доступ = рега;
    reg — зарег без депа; depositor — задепал."""
    if c.get("depositor"):
        return "depositor"
    if c.get("registered"):
        return "reg"
    lvl = int(c.get("wu_level") or 0)
    return "wu0" if lvl <= 0 else ("wu1" if lvl < 3 else "unlock")


def keyboard(state: str, lang: str) -> InlineKeyboardMarkup:
    """CTA по положению лида: первая — красная, «по теме». Подписи — уже переведённые 36 локалей."""
    from bot.i18n import t
    from bot.premium_emoji import MONEY, ROCKET
    from bot.services import result_push_texts as rt
    from bot.warmup import wt

    def b(label: str, data: str, style: str, icon: str) -> list[InlineKeyboardButton]:
        return [InlineKeyboardButton(text=label, callback_data=data, style=style, icon_custom_emoji_id=icon)]

    if state == "wu0":       # тестовый прогон не начат → на старт разминки, НЕ на регу
        rows = [b(wt("btn_start_lvl1", lang), "wu:go:next", "danger", ROCKET)]
    elif state == "wu1":     # разминка идёт → следующий уровень
        rows = [b(wt("btn_next", lang), "wu:go:next", "danger", ROCKET)]
    elif state == "unlock":  # разминка пройдена до оффера → открыть доступ (рега через мини-апку)
        rows = [b(wt("btn_unlock", lang), "wu:unlock", "danger", ROCKET)]
    elif state == "reg":     # зарег без депа → автотрейд ДЕМО (красная) + депозит (синяя)
        dep_label, dep_data, _s, dep_icon = rt.button("reg_no_ftd", lang)
        rows = [b(t("btn_launch_demo", lang=lang), "demo:start", "danger", ROCKET),
                b(dep_label, dep_data, "primary", dep_icon or MONEY)]
    else:                    # задепал → вернуться в автотрейд
        label, data, _s, icon = rt.button("dormant", lang)
        rows = [b(label, data, "danger", icon)]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send(bot: Bot, tg_id: int, pid: str, lang: str, state: str) -> bool:
    """Кружок → текст с кнопкой. False — нет такого пуша/перевода (слот сжигается)."""
    src = dict(PROMOS).get(pid)
    body = text(pid, lang)
    if src is None or body is None:
        return False
    fids = _load(_FID_FILE)
    fid = fids.get(pid)
    msg = None
    if fid:
        try:
            msg = await bot.send_video_note(tg_id, fid)
        except TelegramBadRequest as exc:
            logger.info("base push %s file_id rejected, re-upload: %s", pid, exc)
    if msg is None and not src.is_file():
        # Кружка нет в сборке (в загруженном архиве MINT медиа не было) и file_id не сохранён:
        # раньше здесь падал FileNotFoundError, промо не помечалось отправленным, и лид
        # застревал на нём навсегда, а диспетчер уходил в паузу. Теперь уходит текст с кнопками.
        logger.warning("base push %s: %s нет на диске — уходит только текст", pid, src.name)
    elif msg is None:
        msg = await bot.send_video_note(tg_id, FSInputFile(str(src)), length=400)
        if msg.video_note:
            fids[pid] = msg.video_note.file_id
            try:
                _FID_FILE.write_text(json.dumps(fids), encoding="utf-8")
            except OSError as exc:
                logger.warning("base push file_id cache write failed: %s", exc)
    await bot.send_message(tg_id, body, parse_mode="HTML",
                           reply_markup=keyboard(state, lang))
    return True
