"""Owner-scoped visual composer. Exact persisted snapshots, explicit delivery."""
import asyncio
import base64
import html
import hashlib
import json
import logging
import secrets
import time
from urllib.parse import urlsplit

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from bot import admin_access
from bot.editor import store
from bot.editor.profit_design import THEMES, render
from bot.editor.profit_handlers import fetch_results
from bot.services import post_edit
from bot.editor.profit_series import example_entries, verified_entries, render_series, series_caption
from bot.editor.profit_studio import author_captions
from bot.editor.terminal_reports import FORMATS, render_report, report_captions, period_report, period_captions
from bot.editor.report_period import fetch_period
from bot.editor import manual_visual
from bot.editor import binodex_studio
from bot.editor.content import ARTICLES
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services import admin_ops, runtime_flags

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS profit_web_draft (
 id TEXT PRIMARY KEY, owner INTEGER NOT NULL, mode TEXT NOT NULL, image BLOB NOT NULL,
 captions TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'draft',
 revision TEXT, text TEXT, button_text TEXT, button_url TEXT, target INTEGER,
 target_name TEXT, message_id INTEGER, error TEXT
);
"""
_render_slots = asyncio.Semaphore(2)


async def init(db):
    await db.executescript(SCHEMA)


async def recover():
    async with store.connection() as db:
        await init(db)
        await db.execute("UPDATE profit_web_draft SET status=\'uncertain\',error=\'restart during delivery\' WHERE status=\'sending\'")
        await db.commit()


def fail(message):
    return {"error": message}


def _binodex_demo(body):
    account = body.get("account", "real")
    if account not in ("real", "demo"):
        raise ValueError("Выбери счёт: реальный или демо.")
    return account == "demo"


def valid_button(text, url):
    if bool(text) != bool(url) or len(text)>64 or len(url)>2048:
        raise ValueError("Укажи подпись и ссылку кнопки (до 64 и 2048 символов).")
    if url:
        p = urlsplit(url)
        if p.scheme!="https" or not p.hostname or p.username or p.password or any(c.isspace() or ord(c)<32 for c in url):
            raise ValueError("Нужна корректная HTTPS-ссылка.")


async def target_for(bot, uid, value):
    if value=="self":
        return uid, "Личный чат с ботом"
    cfg = await store.channel()
    if value=="channel":
        if not cfg or cfg["owner_id"]!=uid:
            raise ValueError("Сначала подключи канал.")
        value = str(cfg["chat_id"])
    value = str(value).strip()
    if not (value.startswith("@") or value.lstrip("-").isdigit()) or len(value)>80:
        raise ValueError("Укажи @username или Telegram ID чата.")
    chat = await bot.get_chat(int(value) if value.lstrip("-").isdigit() else value)
    if chat.type not in {"channel","group","supergroup"}:
        raise ValueError("Для личной доставки используй «Себе в бот». Другим ботам отправлять нельзя.")
    member = await bot.get_chat_member(chat.id,uid)
    if member.status not in {"creator","administrator"}:
        raise ValueError("Ты должен управлять этим чатом.")
    me = await bot.get_me()
    bm = await bot.get_chat_member(chat.id,me.id)
    if bm.status not in {"creator","administrator","member"} or (
            chat.type=="channel" and bm.status!="creator" and not getattr(bm,"can_post_messages",False)):
        raise ValueError("У бота нет прав публикации в чате.")
    return chat.id, chat.title or str(chat.id)


async def _send_binodex(bot, target, row, parsed, kb):
    """Binodex card: caption with Binodex premium emoji and the channel post's buttons (unless the
    owner set their own button); if Telegram refuses custom emoji here, the same post with plain emoji."""
    from bot.services.channel_copy import premium as with_premium
    from bot.services.channel_posts import premium_on
    kind,lang=parsed[0],parsed[1]
    variants=[]
    if premium_on():
        variants.append((with_premium(row["text"]),kb or binodex_studio.keyboard(kind,lang,True)))
    variants.append((row["text"],kb or binodex_studio.keyboard(kind,lang,False)))
    for i,(text,markup) in enumerate(variants):
        try:
            return await bot.send_photo(target,BufferedInputFile(row["image"],filename="binodex.png"),caption=text,
                                        parse_mode="HTML",reply_markup=markup)
        except TelegramBadRequest:
            if i==len(variants)-1:
                raise
    raise RuntimeError("unreachable")


async def handle(action, uid, body):
    if not await admin_access.allowed(uid,"owner"):
        return fail("Только владелец.")
    try:
        if action=="profit_config":
            from bot.config import settings
            cfg=await store.channel()
            from bot.services.track_url import with_ref
            platform=with_ref(str(settings.broker_platform_url).strip())
            try:
                valid_button("Платформа",platform)
            except ValueError:
                platform=""
            try:   # the autopost chats (CHANNEL_POSTS_TARGETS / autopilot channel): one tap to choose
                from bot.services import channel_posts
                own=str(cfg["chat_id"]) if cfg and cfg["owner_id"]==uid else None
                post_targets=[{"id":str(c),"title":f"{c} · канал автопостов ({lg})"}
                              for c,lg,_tag in channel_posts.targets() if str(c)!=own]
            except Exception:  # noqa: BLE001 — a list for the menu must not cost the screen
                post_targets=[]
            return {"targets":post_targets,
                    "binodex":{"kinds":[{"id":k,"title":v} for k,v in binodex_studio.KINDS.items()],
                               "status":await binodex_studio.status(),
                               "style":binodex_studio.results.card_style()},
                    "platform_url":platform,"manual_formats":[{"id":k,"title":v[0]} for k,v in manual_visual.FORMATS.items()], "pairs":list(manual_visual.PAIRS), "formats":[{"id":k,"title":v} for k,v in FORMATS.items()], "themes":[{"id":k,"title":v[0]} for k,v in THEMES.items()],
                    "channel":cfg["title"] if cfg and cfg["owner_id"]==uid else None,
                    "templates":[{"title":a.title,"text":a.title+"\n\n"+a.body} for a in ARTICLES]}
        if action=="profit_capture":
            from bot.editor.source_capture import decode_capture, CAPTIONS
            async with _render_slots:
                png=await asyncio.to_thread(decode_capture,body.get("image"))
            did=secrets.token_hex(16)
            async with store.connection() as db:
                await init(db)
                await db.execute("INSERT INTO profit_web_draft(id,owner,mode,image,captions,created) VALUES(?,?,?,?,?,?)",
                                 (did,uid,"capture",png,json.dumps(CAPTIONS,ensure_ascii=False),int(time.time())))
                await db.commit()
            return {"id":did,"mode":"capture","image":base64.b64encode(png).decode(),"captions":CAPTIONS}
        if action=="profit_history":
            async with store.connection() as db:
                await init(db)
                rows=await (await db.execute("SELECT id,mode,created,status,target_name,message_id,substr(COALESCE(text,''),1,120) AS preview FROM profit_web_draft WHERE owner=? ORDER BY created DESC,rowid DESC LIMIT 50",(uid,))).fetchall()
            return {"items":[dict(r) for r in rows]}
        if action=="profit_trades":
            mode=body.get("mode")
            if mode not in {"real","demo"}:
                raise ValueError("Выбери счёт.")
            rows=await fetch_results(uid,mode,limit=100)
            return {"items":[{"id":str(r.trade_id),"symbol":r.symbol,"profit":r.signed,
                              "closed":r.closed.isoformat()} for r in rows]}
        if action=="profit_bx_trades":
            # Сделки счёта-источника для выбора в карточку Binodex: реальные или демо, по дням Киева.
            try:
                return await binodex_studio.trade_list(_binodex_demo(body),str(body.get("range","today")),
                                                       date_from=body.get("from"),date_to=body.get("to"))
            except ValueError as exc:
                return fail(str(exc))
        if action=="profit_generate" and body.get("mode")=="binodex":
            kind,language,sample=body.get("kind"),body.get("language","ru"),body.get("sample") is True
            style=binodex_studio.results.card_style(body.get("style"))
            trade_ids=None if sample else body.get("trade_ids")
            if not sample and "trade_ids" in body and not isinstance(trade_ids,list):
                return fail("Не понял, какие сделки выбраны — обнови список.")
            try:
                demo=_binodex_demo(body)
                fresh=body.get("fresh") is True            # «Другой вариант текста»: only new wordings
                avoid=tuple(c for c in body.get("avoid",[]) if isinstance(c,str))[:12] if fresh and isinstance(body.get("avoid"),list) else ()
                manual=body.get("manual","")
                if not isinstance(manual,str):
                    raise ValueError("Некорректные ручные данные.")
                async with _render_slots:
                    png,captions=await binodex_studio.build_variants(kind,language,sample,demo=demo,style=style,
                                                                     trade_ids=trade_ids,keep_base=not fresh,
                                                                     avoid=avoid,manual=manual)
            except ValueError as exc:
                return fail(str(exc))
            except Exception:
                logger.exception("binodex card %s failed",kind)
                return fail("Карточка не собралась из-за ошибки на сервере. Попробуй ещё раз; если повторится — пришли скрин.")
            mode=binodex_studio.mode_of(kind,language,sample,demo,style)
            did=secrets.token_hex(16)
            async with store.connection() as db:
                await init(db)
                await db.execute("INSERT INTO profit_web_draft(id,owner,mode,image,captions,created) VALUES(?,?,?,?,?,?)",
                                 (did,uid,mode,png,json.dumps(captions,ensure_ascii=False),int(time.time())))
                if fresh and isinstance(body.get("replace"),str):   # the draft these wordings replace
                    await db.execute("UPDATE profit_web_draft SET status='cancelled',image=X'' WHERE id=? AND owner=? AND status='draft'",
                                     (body["replace"],uid))
                await db.commit()
            return {"id":did,"mode":mode,"image":base64.b64encode(png).decode(),"captions":captions}
        if action=="profit_generate":
            mode,theme=body.get("mode"),body.get("theme")
            layout=body.get("layout","classic")
            period=body.get("period","selected")
            if period not in {"selected","today","7d","30d"}:
                raise ValueError("Выбери период.")
            if period!="selected" and (mode not in {"real","demo"} or layout not in {"stats_mobile","stats_desktop"}):
                raise ValueError("Период доступен для статистики REAL/DEMO.")
            if layout not in {"classic",*FORMATS}:
                raise ValueError("Выбери формат отчёта.")
            if mode not in {"real","demo","example","text"} or theme not in THEMES:
                raise ValueError("Выбери режим и дизайн.")
            async with _render_slots:
                if mode=="example":
                    manual_layout=body.get("manual_layout")
                    if manual_layout is None:
                        entries=example_entries(str(body.get("entries",""))[:1000])
                        png=await asyncio.to_thread(render_series,entries,mode,theme)
                        captions=[series_caption(entries,mode)]
                    else:
                        language=body.get("language","ru")
                        entries=manual_visual.prepare(str(body.get("entries",""))[:1000],manual_layout)
                        captions=manual_visual.make_captions(entries,language)
                        png=await asyncio.to_thread(manual_visual.render_manual,entries,manual_layout,theme,language)
                elif mode=="text":
                    png=b""
                    captions=[""]
                elif period!="selected":
                    rows,start,end=await fetch_period(uid,mode,period)
                    png=await asyncio.to_thread(period_report,rows,mode,start,end,layout=="stats_desktop")
                    captions=period_captions(rows,mode,start,end)
                else:
                    ids=body.get("ids")
                    if not isinstance(ids,list) or not 1<=len(ids)<=8 or len(set(map(str,ids)))!=len(ids):
                        raise ValueError("Выбери от одной до восьми разных сделок.")
                    rows=await fetch_results(uid,mode,limit=100)
                    selected=[r for r in rows if str(r.trade_id) in set(map(str,ids))]
                    if len(selected)!=len(ids):
                        raise ValueError("Некоторые сделки не найдены. Обнови список.")
                    if layout in FORMATS:
                        png=await asyncio.to_thread(render_report,selected,mode,layout)
                        captions=report_captions(selected,mode)
                    elif len(selected)==1:
                        result=selected[0]
                        candles=[]
                        try:
                            end=int(result.closed.timestamp())//60*60*1000
                            async with BrokerApi() as api:
                                data=await api.chart(result.asset_id,interval="1m",limit=40,start_time=end-2400000)
                            raw=data if isinstance(data,list) else data.get("candles",[])
                            candles=[v for v in raw if isinstance(v,(list,tuple)) and len(v)>=5 and end-2400000<=float(v[0])<end]
                        except (BrokerError,ValueError,TypeError,KeyError):
                            pass
                        png=await asyncio.to_thread(render,result,theme,candles)
                        captions=await author_captions(result)
                    else:
                        entries=verified_entries(selected,mode,count=len(selected))
                        png=await asyncio.to_thread(render_series,entries,mode,theme)
                        captions=[series_caption(entries,mode)]
            did=secrets.token_hex(16)
            async with store.connection() as db:
                await init(db)
                await db.execute("DELETE FROM profit_web_draft WHERE owner=? AND status='cancelled' AND created<?",(uid,int(time.time())-2592000))
                await db.execute("INSERT INTO profit_web_draft(id,owner,mode,image,captions,created) VALUES(?,?,?,?,?,?)",
                                 (did,uid,mode,png,json.dumps(captions,ensure_ascii=False),int(time.time())))
                await db.commit()
            return {"id":did,"image":base64.b64encode(png).decode(),"captions":captions}
        did=str(body.get("id",""))
        async with store.connection() as db:
            await init(db)
            row=await (await db.execute("SELECT * FROM profit_web_draft WHERE id=? AND owner=?",(did,uid))).fetchone()
        if not row:
            return fail("Черновик не найден.")
        if action=="profit_open":
            return {"id":did,"mode":row["mode"],"image":base64.b64encode(row["image"]).decode(),
                    "captions":json.loads(row["captions"]),"status":row["status"],"text":row["text"],
                    "button_text":row["button_text"],"button_url":row["button_url"],"target":row["target"]}
        if action=="profit_cancel":
            async with store.connection() as db:
                await db.execute("BEGIN IMMEDIATE")
                has_schedule = await (await db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='content_delivery'"
                )).fetchone()
                if has_schedule:
                    delivery = await (await db.execute(
                        "SELECT status FROM content_delivery WHERE draft_id=? AND owner=?", (did, uid),
                    )).fetchone()
                    if delivery and delivery["status"] in {"running", "uncertain"}:
                        return fail("Проверь доставку публикации в Content Studio перед удалением.")
                cur=await db.execute("UPDATE profit_web_draft SET status='cancelled',image=X'' WHERE id=? AND owner=? AND status='draft'",(did,uid))
                if cur.rowcount and has_schedule:
                    await db.execute("UPDATE content_delivery SET status='cancelled' WHERE draft_id=? AND owner=? AND status='pending'", (did, uid))
                await db.commit()
            return {"ok":bool(cur.rowcount)}
        if action in {"profit_prepare","profit_send"}:
            from bot.editor.content_automation import offer_expired, reminder_too_early
            if await offer_expired(did):
                return fail("Срок предложения истёк. Создай новый актуальный материал.")
            if (action == "profit_send" and row["target"] != uid
                    and await reminder_too_early(did, row["mode"], time.time())):
                return fail("Напоминание можно опубликовать только в последние 3 часа акции.")
        if action in {"profit_prepare","profit_save"}:
            if row["status"]!="draft":
                return fail("Пост уже обработан.")
            # The owner may rewrite the whole text of any draft (the AI wording is only a start).
            # Code keeps what readers must see: a demo / sample / example mark (post_edit).
            variants=json.loads(row["captions"])
            index=int(body.get("variant",0))
            if not 0<=index<len(variants):
                raise ValueError("Выбери текст.")
            note=str(body.get("note","")).strip()
            if len(note)>3500:
                raise ValueError("Text too long")
            parsed=binodex_studio.parse_mode(row["mode"])
            caption=variants[index]
            edited=str(body.get("caption","")).strip()
            if len(edited)>3500:
                raise ValueError("Text too long")
            changed=bool(edited) and edited!=post_edit.plain(caption).strip()
            if parsed:
                note=html.escape(note,quote=False)   # Binodex captions go out as Telegram HTML
                if changed:
                    caption=post_edit.from_plain(edited)
                # An app-style card carries the big «Демо-счёт» badge, so the text needs no demo words.
                badge=bool(row["image"]) and "app" in str(row["mode"]).split(":")
                caption=post_edit.ensure_marks(caption,parsed[1],demo=parsed[3],sample=parsed[2],badge=badge)
            elif changed:
                # Plain-text drafts (editorial, real/demo selections, examples) go out without parse mode.
                caption=post_edit.ensure_plain_marks(edited,demo=row["mode"]=="demo",example=row["mode"]=="example")
            text=(note+"\n\n" if note and caption else note)+caption
            if (not text and action=="profit_prepare") or post_edit.tg_len(text)>(1024 if row["image"] else 3500):
                raise ValueError("Текст пуст или слишком длинный (1024 с фото, 3500 без фото).")
            bt,bu=(str(body.get(k,"")).strip() for k in ("button_text","button_url"))
            valid_button(bt,bu)
            if action=="profit_save":
                async with store.connection() as db:
                    cur=await db.execute("UPDATE profit_web_draft SET revision=NULL,text=?,button_text=?,button_url=?,target=NULL,target_name=NULL WHERE id=? AND owner=? AND status='draft'",
                                         (text,bt,bu,did,uid))
                    await db.commit()
                return {"ok":bool(cur.rowcount)}
            bot=admin_ops._bot()
            try:
                target,name=await target_for(bot,uid,body.get("target","self"))
            finally:
                await bot.session.close()
            if (row["mode"] in {"example","capture"} or binodex_studio.is_sample(row["mode"])) and target!=uid:
                return fail("Иллюстрации, образцы и загруженные снимки доступны только для личного просмотра.")
            rev=hashlib.sha256(json.dumps([did,text,bt,bu,target],ensure_ascii=False).encode()).hexdigest()
            async with store.connection() as db:
                cur=await db.execute("UPDATE profit_web_draft SET revision=?,text=?,button_text=?,button_url=?,target=?,target_name=? WHERE id=? AND owner=? AND status='draft'",
                                     (rev,text,bt,bu,target,name,did,uid))
                await db.commit()
                if not cur.rowcount:
                    return fail("Пост уже обработан.")
            return {"revision":rev,"text":text,"target":name,"button_text":bt,"button_url":bu}
        if action=="profit_send":
            if runtime_flags.pushes_halted():
                return fail("Включён стоп-кран рассылок.")
            if body.get("revision")!=row["revision"] or not row["revision"] or row["status"]!="draft":
                return fail("Подтверди актуальный предпросмотр.")
            bot=admin_ops._bot()
            try:
                target,_=await target_for(bot,uid,"self" if row["target"]==uid else str(row["target"]))
                if target!=row["target"]:
                    return fail("Получатель изменился.")
                if (row["mode"] in {"example","capture"} or binodex_studio.is_sample(row["mode"])) and target!=uid:
                    return fail("Только личный просмотр.")
                async with store.connection() as db:
                    cur=await db.execute("UPDATE profit_web_draft SET status='sending' WHERE id=? AND owner=? AND revision=? AND status='draft'",
                                         (did,uid,row["revision"]))
                    await db.commit()
                    if not cur.rowcount:
                        return fail("Пост уже обработан или изменён.")
                from bot.editor.campaign_posts import MODE, REMINDER_MODE, telegram_caption

                is_campaign = row["mode"] in {MODE, REMINDER_MODE}
                kb = None
                if row["button_url"]:
                    style = "success" if is_campaign else None
                    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                        text=row["button_text"], url=row["button_url"], style=style,
                    )]])
                status,error,mid="uncertain",None,None
                binodex=binodex_studio.parse_mode(row["mode"])
                try:
                    if binodex:
                        sent=await _send_binodex(bot,target,row,binodex,kb)
                    elif row["mode"]=="capture":
                        sent=await bot.send_document(target,BufferedInputFile(row["image"],filename="platform-capture.png"),caption=row["text"],parse_mode=None,reply_markup=kb)
                    elif is_campaign and row["image"]:
                        sent = await bot.send_photo(target, BufferedInputFile(row["image"], filename="mint-campaign.png"),
                                                    caption=telegram_caption(row["text"]), parse_mode="HTML",
                                                    reply_markup=kb)
                    elif row["image"]:
                        sent=await bot.send_photo(target,BufferedInputFile(row["image"],filename="profit.png"),caption=row["text"],parse_mode=None,reply_markup=kb)
                    else:
                        sent=await bot.send_message(target,row["text"],parse_mode=None,reply_markup=kb)
                    status,mid="sent",sent.message_id
                except (TelegramBadRequest,TelegramForbiddenError,TelegramRetryAfter) as exc:
                    status,error="failed",type(exc).__name__
                except Exception as exc:
                    error=type(exc).__name__
                finally:
                    async with store.connection() as db:
                        await db.execute("UPDATE profit_web_draft SET status=?,error=?,message_id=? WHERE id=? AND status='sending'",(status,error,mid,did))
                        await db.commit()
                await admin_access.audit(uid,"profit_web_"+status,target)
                return {"status":status,"message_id":mid}
            finally:
                await bot.session.close()
    except (ValueError,TypeError,TelegramBadRequest,TelegramForbiddenError):
        return fail("Проверь параметры, выбранные сделки и права бота в чате.")
    return fail("Неизвестное действие.")
