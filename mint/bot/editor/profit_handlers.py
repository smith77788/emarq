"""Private owner workflow: select own settled trade, preview, explicitly publish."""
import asyncio
import html
import time
import logging
import hashlib
import json

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from bot.admin_access import Staff, audit
from bot.editor import store, service
from bot.editor.profit_studio import Result, author_captions, next_caption
from bot.editor.profit_design import THEMES, render
from bot.editor.profit_series import example_entries, verified_entries, render_series, series_caption
from bot.services.broker_api import BrokerError
from bot.services.broker_api import BrokerApi

router = Router(name="profit_studio")
router.message.filter(F.chat.type == "private", Staff("owner"))
router.callback_query.filter(F.message.chat.type == "private", Staff("owner"))
_lock = asyncio.Lock()
log = logging.getLogger(__name__)


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=text, callback_data=data) for text, data in row]
        for row in rows
    ])


@router.message(Command("profit"))
async def home(message):
    await message.answer("AI Profit Studio · выбери свой счёт", reply_markup=keyboard([
        [("Реальный", "ps:list:real"), ("Демо", "ps:list:demo")],
        [("Серия REAL", "ps:series:real"), ("Серия DEMO", "ps:series:demo")],
        [("Свои суммы / пример", "ps:example")],
        [("Мои черновики", "ps:drafts"), ("История публикаций", "ps:history")],
    ]))


async def fetch_results(uid, mode, limit=20):
    from bot.services.auth import ensure_fresh_token
    token = await ensure_fresh_token(uid)
    if not token:
        raise ValueError("Account not connected")
    async with BrokerApi() as api:
        data = await api.trades(token, status="closed", is_demo="true" if mode == "demo" else "false", limit=limit)
        assets = {int(a["id"]): a for a in await api.pairs_binary()}
    out = []
    for row in (data if isinstance(data, list) else data.get("trades", [])):
        try:
            result = Result.from_broker(row, assets[int(row["asset_id"])])
            if result.demo == (mode == "demo"):
                out.append(result)
        except (ValueError, KeyError, TypeError, OverflowError):
            continue
    return out


async def show_series(message, entries, mode, theme):
    async with _lock:
        png = await asyncio.wait_for(asyncio.to_thread(render_series, entries, mode, theme), timeout=30)
    await message.answer_photo(BufferedInputFile(png,filename="profit-series.png"),
                               caption=series_caption(entries,mode),parse_mode=None)


@router.message(Command("profit_example"))
async def custom_example(message):
    text = (message.text or "").partition(" ")[2].strip()
    theme = "premium"
    if text.split(maxsplit=1) and text.split(maxsplit=1)[0] in THEMES:
        theme, _, text = text.partition(" ")
    try:
        entries = example_entries(text)
        await show_series(message, entries, "example", theme)
    except ValueError:
        await message.answer("Формат: /profit_example EUR/USD +150; BTC/USD +320\n"
                             "1–8 позиций, суммы в USD. Можно добавить стиль: gold, neon, minimal, terminal, light. "
                             "Карточка всегда отмечена как условный пример.")
    except Exception:
        log.exception("Example card rendering failed")
        await message.answer("Не удалось создать карточку.")


@router.message(Command("profit_series"))
async def custom_series(message):
    args = (message.text or "").split()
    try:
        if len(args)<3:
            raise ValueError("Missing arguments")
        mode, count = args[1], int(args[2])
        if mode not in {"real","demo"} or not 1<=count<=8:
            raise ValueError("Invalid selection")
        tail = args[3:]
        theme = tail.pop(0) if tail and tail[0] in THEMES else "premium"
        symbol = " ".join(tail) or None
        results = await fetch_results(message.from_user.id,mode,limit=100)
        entries = verified_entries(results,mode,symbol,count)
        await show_series(message,entries,mode,theme)
    except ValueError:
        await message.answer("Формат: /profit_series real 5 gold EUR/USD\n"
                             "Режим real/demo, 1–8 сделок, стиль и пара необязательны. "
                             "Проверяются последние 100 закрытых сделок. Если совпадений нет, карточка не создаётся.")
    except Exception:
        log.exception("Verified series rendering failed")
        await message.answer("Не удалось получить подтверждённые сделки. Проверь подключение счёта.")


@router.callback_query(F.data.startswith("ps:"))
async def action(cb):
    await cb.answer()
    uid = cb.from_user.id
    parts = cb.data.split(":")
    try:
        if parts == ["ps","example"]:
            await cb.message.answer("Введи пары и суммы одним сообщением:\n"
                                    "/profit_example EUR/USD +150; BTC/USD +320\n"
                                    "До 8 позиций. Это условный пример, не результат реальной торговли.")
        elif len(parts)==3 and parts[1]=="series" and parts[2] in {"real","demo"}:
            await cb.message.answer("Выбери количество последних закрытых сделок:",reply_markup=keyboard([
                [(str(n),f"ps:series:{parts[2]}:{n}") for n in (1,3,5,8)],
            ]))
        elif len(parts)==4 and parts[1]=="series" and parts[2] in {"real","demo"} and parts[3] in {"1","3","5","8"}:
            await cb.message.answer("Выбери стиль серии:",reply_markup=keyboard([
                [(spec[0],f"ps:series:{parts[2]}:{parts[3]}:{key}")] for key,spec in THEMES.items()
            ]))
        elif len(parts)==5 and parts[1]=="series" and parts[2] in {"real","demo"} and parts[3] in {"1","3","5","8"} and parts[4] in THEMES:
            entries = verified_entries(await fetch_results(uid,parts[2],limit=100),parts[2],count=int(parts[3]))
            await show_series(cb.message,entries,parts[2],parts[4])
        elif len(parts) == 2 and parts[1] in {"drafts", "history"}:
            cfg = await store.channel()
            if not cfg or cfg["owner_id"] != uid:
                await cb.message.answer("Подключи собственный канал.")
                return
            async with store.connection() as db:
                rows = await (await db.execute(
                    "SELECT id,body,media_id,status FROM editor_post WHERE chat_id=? AND category='profit' "
                    "AND status=? ORDER BY id DESC LIMIT 10",
                    (cfg["chat_id"], "draft" if parts[1]=="drafts" else "sent"))).fetchall()
            if not rows:
                await cb.message.answer("Пока нет записей.")
            for row in rows:
                markup = None
                if row["status"] == "draft":
                    rev = hashlib.sha256((row["body"]+row["media_id"]).encode()).hexdigest()[:16]
                    markup = keyboard([[("Следующий текст",f"ps:text:{row['id']}:{rev}")],
                                       [("Подтвердить публикацию",f"ps:send:{row['id']}:{rev}")],
                                       [("Удалить черновик",f"ps:cancel:{row['id']}:{rev}")]])
                await cb.message.answer_photo(row["media_id"],caption=row["body"],parse_mode="HTML",reply_markup=markup)
        elif len(parts) == 4 and parts[1] == "text":
            cfg = await store.channel()
            if not cfg or cfg["owner_id"] != uid:
                return
            pid = int(parts[2])
            async with _lock:
                async with store.connection() as db:
                    await db.execute("BEGIN IMMEDIATE")
                    row = await (await db.execute(
                        "SELECT p.body,p.media_id,d.trade_id FROM editor_post p JOIN profit_draft d "
                        "ON d.post_id=p.id AND d.chat_id=p.chat_id WHERE p.id=? AND p.chat_id=? "
                        "AND p.category='profit' AND p.status='draft'",(pid,cfg["chat_id"]))).fetchone()
                    if not row or hashlib.sha256((row[0]+row[1]).encode()).hexdigest()[:16] != parts[3]:
                        await cb.message.answer("Открой актуальный черновик.")
                        return
                    cached = await (await db.execute(
                        "SELECT variants,mode FROM profit_author_cache WHERE owner=? AND trade_id=?",
                        (uid,row["trade_id"]))).fetchall()
                    matches = [(json.loads(c[0]),c[1]) for c in cached if html.unescape(row["body"]) in json.loads(c[0])]
                    if len(matches) != 1:
                        await cb.message.answer("Варианты недоступны. Создай новый предпросмотр.")
                        return
                    variants, mode = matches[0]
                    body = next_caption(row["body"],variants)
                    escaped = html.escape(body)
                    revision = hashlib.sha256((escaped+row["media_id"]).encode()).hexdigest()[:16]
                    # Keep the exact existing Telegram photo, without calling broker, AI or renderer.
                    await db.execute("UPDATE editor_post SET body=? WHERE id=? AND status='draft'",(escaped,pid))
                    await db.commit()
                await cb.message.answer_photo(row["media_id"],caption=body,parse_mode=None,reply_markup=keyboard([
                    [("Следующий текст",f"ps:text:{pid}:{revision}")],
                    [("Другой дизайн",f"ps:style:{mode}:{row['trade_id']}")],
                    [("Опубликовать",f"ps:send:{pid}:{revision}")],
                    [("Удалить черновик",f"ps:cancel:{pid}:{revision}")],
                ]))
        elif len(parts) == 4 and parts[1] == "cancel":
            cfg = await store.channel()
            if not cfg or cfg["owner_id"] != uid:
                return
            async with _lock:
                async with store.connection() as db:
                    await db.execute("BEGIN IMMEDIATE")
                    row = await (await db.execute("SELECT body,media_id FROM editor_post WHERE id=? AND chat_id=? AND category='profit' AND status='draft'",(int(parts[2]),cfg["chat_id"]))).fetchone()
                    if not row or hashlib.sha256((row[0]+row[1]).encode()).hexdigest()[:16]!=parts[3]:
                        await cb.message.answer("Черновик уже изменён.")
                        return
                    await db.execute("UPDATE editor_post SET status='cancelled',error='operator_cancelled' WHERE id=?",(int(parts[2]),))
                    await db.execute("DELETE FROM profit_draft WHERE chat_id=? AND post_id=?",(cfg["chat_id"],int(parts[2])))
                    await db.commit()
                await audit(uid,"profit_cancelled",int(parts[2]))
                await cb.message.answer("Черновик удалён.")
        elif len(parts) == 3 and parts[1] == "list" and parts[2] in {"real", "demo"}:
            rows = await fetch_results(uid, parts[2])
            buttons = [[(f"{r.symbol} · {r.signed}", f"ps:style:{parts[2]}:{r.trade_id}")] for r in rows]
            await cb.message.answer("Последние закрытые сделки" if rows else "Нет закрытых сделок", reply_markup=keyboard(buttons) if rows else None)
        elif len(parts) == 4 and parts[1] == "style" and parts[2] in {"real", "demo"}:
            mode, trade_id = parts[2], int(parts[3])
            await cb.message.answer("Выбери оформление карточки", reply_markup=keyboard([
                [(spec[0], f"ps:preview:{mode}:{trade_id}:0:{name}")] for name,spec in THEMES.items()
            ]))
        elif len(parts) == 6 and parts[1] == "preview" and parts[2] in {"real", "demo"} and parts[5] in THEMES:
            mode, trade_id, variant, theme = parts[2], int(parts[3]), int(parts[4]) % 3, parts[5]
            async with _lock:
                results = await fetch_results(uid, mode)
                result = next((r for r in results if r.trade_id == trade_id), None)
                if result is None:
                    await cb.message.answer("Сделка не найдена среди последних 20.")
                    return
                rows = []
                try:
                    async with BrokerApi() as api:
                        end = int(result.closed.timestamp()) // 60 * 60
                        data = await api.chart(result.asset_id, interval="1m", limit=40, start_time=(end-40*60)*1000)
                        raw = data if isinstance(data,list) else data.get("candles",[])
                        rows = [row for row in raw if isinstance(row,(list,tuple)) and len(row)>=5
                                and 0 < float(row[0]) <= (end-60)*1000]
                except (BrokerError, ValueError, TypeError, KeyError):
                    log.info("Historical candles unavailable for result card")
                png = await asyncio.wait_for(asyncio.to_thread(render,result,theme,rows), timeout=30)
                async with store.connection() as db:
                    await db.execute("CREATE TABLE IF NOT EXISTS profit_author_cache (owner INTEGER NOT NULL, trade_id INTEGER NOT NULL, mode TEXT NOT NULL, variants TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(owner,trade_id,mode))")
                    await db.commit()
                    cached = await (await db.execute("SELECT variants FROM profit_author_cache WHERE owner=? AND trade_id=? AND mode=?", (uid,trade_id,mode))).fetchone()
                    recent = await (await db.execute("SELECT variants FROM profit_author_cache WHERE owner=? ORDER BY created_at DESC LIMIT 100", (uid,))).fetchall()
                variants = json.loads(cached[0]) if cached else await author_captions(result, history=[v for row in recent for v in json.loads(row[0])][:100])
                if not cached:
                    async with store.connection() as db:
                        await db.execute("INSERT OR IGNORE INTO profit_author_cache VALUES(?,?,?,?,?)",(uid,trade_id,mode,json.dumps(variants,ensure_ascii=False),int(time.time())))
                        await db.commit()
                body = variants[variant]
                preview = await cb.message.answer_photo(BufferedInputFile(png, filename="profit.png"), caption=body, parse_mode=None)
                cfg = await store.channel()
                if not cfg or cfg["owner_id"] != uid:
                    await cb.message.answer("Для публикации подключи собственный канал.")
                    return
                async with store.connection() as db:
                    await db.execute("BEGIN IMMEDIATE")
                    await db.execute("CREATE TABLE IF NOT EXISTS profit_draft (chat_id INTEGER, trade_id INTEGER, post_id INTEGER NOT NULL, PRIMARY KEY(chat_id,trade_id))")
                    old = await (await db.execute("SELECT post_id FROM profit_draft WHERE chat_id=? AND trade_id=?", (cfg["chat_id"], trade_id))).fetchone()
                    if old:
                        pid = old[0]
                        changed = await db.execute("UPDATE editor_post SET body=?,media_id=? WHERE id=? AND chat_id=? AND status='draft'", (html.escape(body),preview.photo[-1].file_id,pid,cfg["chat_id"]))
                        if not changed.rowcount:
                            await cb.message.answer("Для этой сделки публикация уже обработана.")
                            return
                    else:
                        stamp = int(time.time())
                        while await (await db.execute("SELECT 1 FROM editor_post WHERE chat_id=? AND due_at=?", (cfg["chat_id"],stamp))).fetchone():
                            stamp += 1
                        cur = await db.execute("INSERT INTO editor_post(chat_id,body,category,due_at,status,created_at,media_type,media_id) VALUES(?,?,?,?,'draft',?,'photo',?)", (cfg["chat_id"],html.escape(body),"profit",stamp,int(time.time()),preview.photo[-1].file_id))
                        pid = cur.lastrowid
                        await db.execute("INSERT INTO profit_draft VALUES(?,?,?)",(cfg["chat_id"],trade_id,pid))
                    await db.commit()
                await audit(uid,"profit_draft",pid)
                revision = hashlib.sha256((html.escape(body)+preview.photo[-1].file_id).encode()).hexdigest()[:16]
                await cb.message.answer("Черновик сохранён. Подтверди отправку в канал.",reply_markup=keyboard([
                    [("Следующий текст",f"ps:text:{pid}:{revision}")],
                    [("Другой дизайн",f"ps:style:{mode}:{trade_id}")],
                    [("Опубликовать",f"ps:send:{pid}:{revision}")],
                    [("Назад",f"ps:list:{mode}")],
                ]))
        elif len(parts) == 4 and parts[1] == "send":
            pid = int(parts[2])
            cfg = await store.channel()
            if not cfg or cfg["owner_id"] != uid:
                return
            async with _lock:
                async with store.connection() as db:
                    row = await (await db.execute("SELECT body,media_id FROM editor_post WHERE id=? AND chat_id=? AND category='profit' AND status='draft'",(pid,cfg["chat_id"]))).fetchone()
                if not row or hashlib.sha256((row[0]+row[1]).encode()).hexdigest()[:16] != parts[3]:
                    await cb.message.answer("Черновик изменён или уже обработан. Открой актуальный предпросмотр.")
                    return
                await audit(uid,"profit_publish_requested",pid)
                sent = await service.deliver(cb.bot,pid,profit_revision=parts[3],profit_owner=uid)
                await cb.message.answer("Опубликовано" if sent else "Не отправлено. Проверь состояние редактора и очередь.")
    except Exception:
        log.exception("Profit studio operation failed")
        await cb.message.answer("Не удалось выполнить операцию. Проверь подключение счёта, API и настройки редактора.")
