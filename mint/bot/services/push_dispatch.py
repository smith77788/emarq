"""Диспетчер пушей MINT (ШЕФ 26.11.2026) — ЕДИНАЯ точка «основы» и событий.

Схема ШЕФа:
  1. ЦЕПОЧКА первой. Залип на шаге/зависании → 3 тематических пуша (+10м → +1ч → +4ч).
     Их шлют warm_push / stuck_push / calibration_push / dep_push — как раньше.
     Пока цепочка идёт — диспетчер лиду НИЧЕГО не шлёт.
  2. ОСНОВА. Через 4 ч после ЛЮБОГО последнего пуша (leads.last_push_at, его ставит
     каждый движок через db.note_push) — один пуш основы, дальше строго раз в 4 ч.
     Ночной тишины НЕТ (ШЕФ). Пачек не бывает: 1 пуш за зазор, пропущенное не копится.
  3. Что шлёт основа (pick):
       • колесо — ВНЕ ОЧЕРЕДИ, если колесо заряжено и Минты на исходе (≤ MINTS_LOW_MAX)
         или кончились (0); по 1 пушу на эпизод «мало» и на «ноль»;
       • резы (скрин дня) — не больше 2 в местные сутки, чередуются с разовыми:
         канал #1 → промо ШЕФа (base_push_texts.PROMOS, кружок+текст) → Лео-фидбек →
         канал #2 → следующие промо (канал — пока лид не в канале).
  4. ЗАДЕПАВШИЕ (любой деп, даже < $20): реал открыт → пока dep_push не отработал 3 пуша —
     ничего; деп < $20 (D0) → после цепочки D0. Потом основа: резы (сегмент dormant, ШЕФ
     26.11) + канал. Колеса и Лео — нет.

Вкл/выкл — флаг-файл var/push_dispatch.on (рестарт не нужен). Пока флаг стоит, старые
планировщики основы (result_push / wheel_push / wheel_announce / silent_push) молчат.
Каждый ушедший пуш пишется в push_log (kind) — видно поштучно, кому что ушло.
"""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import (TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError,
                                TelegramRetryAfter, TelegramServerError)
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from bot.db import database as db

logger = logging.getLogger(__name__)

FLAG = Path(__file__).resolve().parents[2] / "var" / "push_dispatch.on"
GAP_S = 4 * 3600            # зазор между пушами основы (и после конца цепочки)
RESULTS_PER_DAY = 2         # резов в местные сутки, не больше
LEO_AFTER_S = 86400         # Лео-фидбек — не раньше суток после старта
CHANNEL_PUSHES = 2          # пушей «подпишись на канал» всего
DEP_CHAIN = 3               # = dep_push.PUSHES: задепавшим основа только после их цепочки
_TICK_S = 60
# Нагрузка (ШЕФ 26.11: «чтоб запуск снова не положил бота»): ≤240 пушей/мин, пауза 0.1с между
# отправками + сама отправка ~0.3с → реально ~2.5/сек, далеко под лимитом Telegram (~30/сек).
# Симуляция суток на копии базы: пик вечернего окна ≈ 7.3k/час ≈ 2/сек — укладываемся.
_BATCH = 240
_SEND_DELAY = 0.1
BUSY_S = 15 * 60            # лид действовал < 15 мин назад — он в боте, пушем не влезаем
BREAKER_FAILS = 5           # столько сетевых ошибок подряд → Telegram лёг → пауза
BREAKER_PAUSE_S = 10 * 60
_pause_until = 0
RENDER_RETRY_S = 30 * 60    # картинка «итоги дня» не собралась (нет Chromium и т.п.) → резы молчат столько
_render_broken_until = 0
_render_alerted = False   # владелец уже знает, что картинка «итоги дня» не собирается; сброс — после удачной сборки
_UTC = timezone.utc
# Предохранитель считает только сбои связи с Telegram. Ошибка у нас (нет файла, не собралась
# картинка) — не «Telegram лёг»: раньше 5 таких подряд ставили на паузу ВЕСЬ диспетчер.
_OUTAGE_ERRORS = (TelegramNetworkError, TelegramServerError, asyncio.TimeoutError, ConnectionError)


class RenderUnavailable(RuntimeError):
    """Скрин «итоги дня» не собрался — рез сейчас не отправить."""


JITTER_S = 45 * 60          # ±45 мин: время пуша РАНДОМНОЕ (ШЕФ 26.11), не ровно по часам


def enabled() -> bool:
    return FLAG.exists()


def _hhmm(ts: int) -> str:
    return datetime.fromtimestamp(ts, ZoneInfo("Europe/Kyiv")).strftime("%H:%M")


def render_paused_until() -> int:
    return _render_broken_until


def paused_until() -> int:
    return _pause_until


ACTIVE_S = 86400            # лид действовал в боте < суток назад → АКТИВНЫЙ режим (раз в 4 ч)
CALM_WINDOWS = ((9, 12), (17, 21))   # СПОКОЙНЫЙ режим: 2 пуша/сутки — утро и вечер местного
CALM_MIN_GAP_S = 3 * 3600   # в спокойном — не ближе 3 ч к прошлому пушу (после цепочки тоже)


def calm_target(tg_id: int, local_now: datetime, w: int) -> datetime:
    """Рандомная минута внутри окна w (seed = лид+дата+окно) — у каждого лида своё время."""
    import random
    a, b = CALM_WINDOWS[w]
    off = random.Random(f"{tg_id}|{local_now.date().isoformat()}|{w}").randint(0, (b - a) * 60 - 1)
    return local_now.replace(hour=a, minute=0, second=0, microsecond=0) + timedelta(minutes=off)


def is_due(c: dict, now: int, local_now: datetime) -> bool:
    """Пора ли лиду пуш основы (ШЕФ 26.11):
    • АКТИВНЫЙ (был в боте < суток назад): раз в 4 ч ± 45 мин;
    • СПОКОЙНЫЙ (сутки тишины): 2 раза в сутки — рандомная минута в окне утра и вечера.
    Пропущенное окно не догоняется (бот лежал → ждём следующее), пачек не бывает."""
    last = c["last_push_at"]
    if now - c["last_act"] < ACTIVE_S:
        return now >= due_at(c["tg_id"], last)
    if now - last < CALM_MIN_GAP_S:
        return False
    for w, (_a, b) in enumerate(CALM_WINDOWS):
        tgt = calm_target(c["tg_id"], local_now, w)
        end = local_now.replace(hour=b, minute=0, second=0, microsecond=0)
        if tgt <= local_now < end and last < int(tgt.timestamp()):
            return True
    return False


def due_at(tg_id: int, last_push_at: int, gap_s: int = GAP_S) -> int:
    """Когда лиду следующий пуш основы: зазор ± случайный сдвиг. Seed = (лид, прошлый пуш) —
    у каждого лида своё время, стабильно между тиками/рестартами, меняется от пуша к пушу."""
    import random
    return last_push_at + gap_s + random.Random(f"{tg_id}|{last_push_at}").randint(-JITTER_S, JITTER_S)


def pick(c: dict, local_day: str, now: int, cooldown_s: int, low_max: int,
         allow_result: bool = True) -> str | None:
    """Что слать лиду сейчас (или None). Чистая функция — проверяется симулятором.
    allow_result=False — картинка резов сейчас не собирается: шлём разовые пункты без них."""
    dep = c["depositor"]
    if c["unlocked"] and c["dep_idx"] < DEP_CHAIN:
        return None                                   # закон: задепал → тишина, пока не отработал dep_push
    # D0 (деп < $20, реал не открыт): dep_push их не ведёт — после цепочки D0 сразу основа
    if not dep and c["has_token"]:
        charged = c["wheel_last_at"] == 0 or now - c["wheel_last_at"] >= cooldown_s
        state = "zero" if c["tokens"] <= 0 else ("low" if c["tokens"] <= low_max else None)
        if charged and state and c["wheel_flag"] != state:
            return f"wheel:{state}"
    results_today = c["base_results"] if c["base_day"] == local_day else 0
    onetime: list[str] = []
    if not c["joined"] and c["chan_n"] == 0:
        onetime.append("channel")
    from bot.services.base_push_texts import PROMOS
    if c.get("promo_n", 0) < len(PROMOS):
        onetime.append("promo")                       # промо ШЕФа (кружок + текст) — всем, по теме
    if not dep and c["silent_at"] == 0 and now - c["created"] >= LEO_AFTER_S:
        onetime.append("leo")
    if not c["joined"] and c["chan_n"] == 1:
        onetime.append("channel")
    can_result = allow_result and results_today < RESULTS_PER_DAY  # ШЕФ 26.11: резы и задепавшим (dormant)
    if c["base_last"] == "result" and onetime:
        return onetime[0]
    if can_result:
        return "result"
    return onetime[0] if onetime else None


async def _alert_render(broken: bool, detail: str = "") -> None:
    """Сказать владельцу один раз, что картинка «итоги дня» перестала собираться, и один раз, что снова собирается.

    Раньше поломка была видна только в /pushdiag: пуши с итогами молча вставали на паузу снова и снова.
    """
    global _render_alerted
    if broken == _render_alerted:
        return
    _render_alerted = broken
    try:
        from bot.autopilot import core
        if broken:
            text = (f"Картинка «итоги дня» не собирается, пуши с итогами встают на паузу по {RENDER_RETRY_S // 60} мин, "
                    f"лиды пока получают другие пуши.\nПричина: <code>{html.escape(detail[:300])}</code>\n"
                    "Подробности: /pushdiag")
            await core.alert("render-broken", text)
        else:
            await core.alert("render-ok", "Картинка «итоги дня» снова собирается, пуши с итогами идут.")
    except Exception as exc:  # noqa: BLE001 — оповещение не должно ронять рассылку
        logger.warning("push dispatch: render alert failed: %s", exc)


# ── отправители ────────────────────────────────────────────────────────────────
_result_cache: dict[tuple[str, str, int], dict] = {}
_channel_fid: dict[int, str] = {}


async def _send_result(bot: Bot, c: dict, tz_name: str, local_now: datetime) -> None:
    from bot.services import result_push as rp
    from bot.services import result_push_texts as texts
    from bot.services.result_shot_mobile import render
    slot = 0 if local_now.hour < 15 else 1
    day = local_now.date()
    key = (tz_name, day.isoformat(), slot)
    ent = _result_cache.get(key)
    if ent is None:
        for k in [k for k in _result_cache if k[1] != day.isoformat()]:
            _result_cache.pop(k, None)               # вчерашние скрины не держим
        img = rp._IMG.with_name(f"result_shot_push_{tz_name.replace('/', '_')}_{slot}.png")
        try:
            path, pair, cyc, total = await asyncio.to_thread(
                render, str(img), seed=int(day.strftime("%Y%m%d")), slot=slot,
                as_of=local_now.replace(tzinfo=None))
        except Exception as exc:  # noqa: BLE001 — Chromium/шрифты: проблема у нас, не у Telegram
            raise RenderUnavailable(f"{type(exc).__name__}: {exc}") from exc
        ent = {"path": path, "pair": pair, "cyc": cyc, "total": total, "fid": None}
        _result_cache[key] = ent
        if _render_alerted:
            await _alert_render(False)
    # кнопки и хвост — по стадии лида (ШЕФ 26.11): не прошёл прогон → на прогон, не на регу;
    # зарег без депа → демо-автотрейд + депозит; задепал → вернуться в автотрейд
    from bot.services import base_push_texts as bp
    state = bp.lead_state(c)
    segment = {"depositor": "dormant", "reg": "reg_no_ftd", "unlock": "unreg"}.get(state, "unreg_wu")
    cap = texts.caption(ent["pair"], ent["cyc"], ent["total"], segment, slot=slot, day=day, lang=c["lang"])
    msg = await bot.send_photo(c["tg_id"], ent["fid"] or FSInputFile(ent["path"]), caption=cap,
                               parse_mode="HTML", reply_markup=bp.keyboard(state, c["lang"]))
    ent["fid"] = ent["fid"] or msg.photo[-1].file_id


async def _send_channel(bot: Bot, c: dict, idx: int) -> bool:
    from bot.services import channel_push_texts as ch
    from bot.services.warm_push import _mgr_url
    p = ch.push(idx, lang=c["lang"]) or ch.push(idx, lang="en")
    if p is None:
        return False
    rows = []
    for label, url_key, style, icon in p["btns"]:
        url = ch.channel_url() if url_key == "channel" else _mgr_url()
        rows.append([InlineKeyboardButton(text=label, url=url, style=style, icon_custom_emoji_id=icon)])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    if idx not in _channel_fid and not Path(p["photo"]).is_file():
        # картинки нет в сборке → тот же текст с кнопками, без фото (а не вечная ошибка отправки)
        logger.warning("channel push %s: %s нет на диске — уходит текстом", idx, p["photo"])
        await bot.send_message(c["tg_id"], p["text"], parse_mode="HTML", reply_markup=kb)
        return True
    photo = _channel_fid.get(idx) or FSInputFile(str(p["photo"]))
    msg = await bot.send_photo(c["tg_id"], photo, caption=p["text"], parse_mode="HTML", reply_markup=kb)
    _channel_fid.setdefault(idx, msg.photo[-1].file_id)
    return True


async def _deliver(bot: Bot, c: dict, kind: str, tz_name: str, local_now: datetime, now: int) -> bool:
    """Отправить kind лиду. True — ушло (диспетчер ставит отметки)."""
    tg = c["tg_id"]
    if kind == "result":
        await _send_result(bot, c, tz_name, local_now)
        return True
    if kind == "channel":
        ok = await _send_channel(bot, c, c["chan_n"] + 1)
        await db.set_lead_fields(tg, chan_push_n=c["chan_n"] + 1)   # нет перевода — слот сожжён
        return ok
    if kind == "promo":
        from bot.services import base_push_texts as bp
        pid = bp.PROMOS[c["promo_n"]][0]
        ok = await bp.send(bot, tg, pid, c["lang"], state=bp.lead_state(c))
        # отметка ПОСЛЕ отправки: сеть упала — промо не теряется, повтор в след. тик;
        # ok=False (нет текста/перевода) — слот тоже сжигаем, иначе вечный повтор
        await db.set_lead_fields(tg, promo_n=c["promo_n"] + 1)
        return ok
    if kind == "leo":
        from bot.services import silent_push
        return await silent_push._one(bot, tg, c["lang"])          # сам ставит silent_push_at
    if kind.startswith("wheel:"):
        from bot.services import wheel, wheel_push
        await wheel_push.send(bot, tg, c["lang"], c["wheel_last_at"] // wheel.COOLDOWN_SEC)
        await db.set_lead_fields(tg, wheel_mint_flag=kind.split(":", 1)[1])
        return True
    return False


async def _tick(bot: Bot) -> int:
    if not enabled():
        return 0
    from bot import warmup
    from bot.services import warm_push_texts as wtx
    from bot.services import wheel
    from bot.services.lead_timezone import resolve_tz_name
    now = int(time.time())
    try:
        live = wtx.LIVE_STEPS | (wtx.W_STEPS if warmup.LIVE else frozenset())
        in_chain = await db.chain_active_ids(live, wtx.CHAIN_PUSHES) | await db.stuck_active_ids()
        # без жёсткого лимита: ночные таймзоны не должны «съесть» окно и заморить дневных
        rows = await db.base_candidates(GAP_S - JITTER_S, 200_000)
    except Exception as exc:  # noqa: BLE001 — без фильтра цепочек не шлём вовсе
        logger.warning("push dispatch: candidates failed, skip tick: %s", exc)
        return 0
    global _pause_until, _render_broken_until
    if now < _pause_until:
        return 0
    from bot.services import push_health
    from bot.services import trading_engine as te
    busy = warmup.running()
    now_utc = datetime.now(_UTC)
    sent = 0
    fails = 0
    for c in rows:
        if sent >= _BATCH:
            break
        tg = c["tg_id"]
        if tg in in_chain or tg in busy or te.is_running(tg):
            continue                                  # цепочка / идёт уровень разминки / идёт сессия
        if now - c["last_act"] < BUSY_S:
            continue                                  # лид прямо сейчас в боте — не влезаем пушем
        tz_name = resolve_tz_name(c["lang"], c["country"])
        try:
            tz = ZoneInfo(tz_name)
        except Exception:  # noqa: BLE001
            tz, tz_name = ZoneInfo("UTC"), "UTC"
        # ночной тишины НЕТ (ШЕФ 23.11 и 26.11: «ночь к ебеням») — пачек утром не бывает:
        # диспетчер шлёт строго 1 пуш за зазор, пропущенное не копится
        local_now = now_utc.astimezone(tz)
        if not is_due(c, now, local_now):
            continue                                  # рандомное время лида ещё не наступило
        # эпизод Минтов закончился (пополнил) → колесо снова может сработать
        if c["wheel_flag"] and c["tokens"] > db.MINTS_LOW_MAX:
            await db.set_lead_fields(tg, wheel_mint_flag=None)
            c["wheel_flag"] = None
        day = local_now.date().isoformat()
        kind = pick(c, day, now, wheel.COOLDOWN_SEC, db.MINTS_LOW_MAX,
                    allow_result=time.time() >= _render_broken_until)
        if kind is None:
            continue
        try:
            ok = await _deliver(bot, c, kind, tz_name, local_now, now)
        except RenderUnavailable as exc:
            _render_broken_until = int(time.time()) + RENDER_RETRY_S
            logger.error("push dispatch: картинка «итоги дня» не собирается, резы на паузе %d мин: %s",
                         RENDER_RETRY_S // 60, exc)
            push_health.note_error("push_dispatch", f"result: картинка не собралась: {exc}")
            push_health.note("push_dispatch", "render", f"резы на паузе до {_hhmm(_render_broken_until)}")
            await _alert_render(True, str(exc))
            kind = pick(c, day, now, wheel.COOLDOWN_SEC, db.MINTS_LOW_MAX, allow_result=False)
            if kind is None:
                continue
            try:
                ok = await _deliver(bot, c, kind, tz_name, local_now, now)
            except Exception as exc2:  # noqa: BLE001
                logger.warning("push dispatch tg=%s kind=%s failed: %s", tg, kind, exc2)
                push_health.note_error("push_dispatch", f"{kind}: {type(exc2).__name__}: {exc2}")
                continue
        except TelegramRetryAfter as exc:
            logger.warning("push dispatch flood control, sleep %ss", exc.retry_after)
            await asyncio.sleep(exc.retry_after + 1)
            break
        except TelegramForbiddenError:
            await db.mark_blocked(tg)
            continue
        except TelegramBadRequest as exc:
            if "chat not found" in str(exc).lower() or "deactivated" in str(exc).lower():
                await db.mark_blocked(tg)             # удалён / нет чата — как блок
            else:
                logger.warning("push dispatch tg=%s kind=%s bad request: %s", tg, kind, exc)
                push_health.note_error("push_dispatch", f"{kind}: {exc}")
            continue
        except _OUTAGE_ERRORS as exc:  # сеть/502/таймаут: предохранитель
            fails += 1
            logger.warning("push dispatch tg=%s kind=%s failed (%d подряд): %s", tg, kind, fails, exc)
            push_health.note_error("push_dispatch", f"{kind}: {type(exc).__name__}: {exc}")
            if fails >= BREAKER_FAILS:
                # Telegram лёг (как 25.11 ночью: 502 Bad Gateway) — не долбим, пауза
                _pause_until = int(time.time()) + BREAKER_PAUSE_S
                logger.error("push dispatch: %d ошибок подряд — пауза %d мин", fails, BREAKER_PAUSE_S // 60)
                push_health.note("push_dispatch", "breaker",
                                 f"{fails} сбоев связи подряд, пауза до {_hhmm(_pause_until)}")
                break
            continue
        except Exception as exc:  # noqa: BLE001 — ошибка у нас (файл, текст): этому лиду, не всем
            logger.warning("push dispatch tg=%s kind=%s failed: %s", tg, kind, exc)
            push_health.note_error("push_dispatch", f"{kind}: {type(exc).__name__}: {exc}")
            continue
        fails = 0
        if not ok:
            continue
        base = "result" if kind == "result" else kind.split(":", 1)[0]
        results = (c["base_results"] if c["base_day"] == day else 0) + (kind == "result")
        await db.set_base(tg, base, day, results)
        await db.note_push(tg, f"base:{kind}")
        sent += 1
        await asyncio.sleep(_SEND_DELAY)
    if sent:
        logger.info("push dispatch tick: sent %d (candidates %d)", sent, len(rows))
    return sent


async def scheduler_loop(bot: Bot) -> None:
    from bot.services import runtime_flags
    while True:
        try:
            await runtime_flags.guarded(_tick, bot)  # стоп-кран из админки
        except Exception as exc:  # noqa: BLE001
            logger.error("push dispatch tick failed: %s", exc)
        await asyncio.sleep(_TICK_S)
