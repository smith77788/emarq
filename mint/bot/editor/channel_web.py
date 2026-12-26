"""Owner-only channel controls for the visual admin panel."""
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bot import admin_access
from bot.editor import channel_funnel, store, service
from bot.services import admin_ops, runtime_flags


async def handle(action, uid, body):
    if not await admin_access.allowed(uid,"owner"):
        return {"error":"Только владелец."}
    cfg=await store.channel()
    try:
        if action=="channel_connect":
            value=str(body.get("target","")).strip()
            if not (value.startswith("@") or value.lstrip("-").isdigit()) or len(value)>80:
                raise ValueError("Нужен @username или ID канала.")
            bot=admin_ops._bot()
            try:
                chat=await bot.get_chat(int(value) if value.lstrip("-").isdigit() else value)
                member=await bot.get_chat_member(chat.id,uid)
                me=await bot.get_me()
                own=await bot.get_chat_member(chat.id,me.id)
                if chat.type!="channel" or member.status!="creator" or own.status!="administrator" or not own.can_post_messages:
                    raise ValueError("Нужен собственный канал и права публикации для бота.")
                if cfg and (cfg["chat_id"]!=chat.id or cfg["owner_id"]!=uid):
                    raise ValueError("Другой канал уже подключён. Смена требует отдельной миграции.")
                if not cfg:
                    await store.attach(chat.id,uid,chat.title or str(chat.id))
                await admin_access.audit(uid,"channel_connected",chat.id)
                return {"ok":True}
            finally:
                await bot.session.close()
        if not cfg or cfg["owner_id"]!=uid:
            raise ValueError("Подключи собственный канал.")
        if action=="channel_funnel":
            enabled, language = body.get("enabled"), body.get("language")
            if type(enabled) is not bool or language not in {"ru", "en"}:
                raise ValueError("Выбери режим и язык автопубликации.")
            if not await store.configure_funnel(cfg["chat_id"], uid, enabled, language):
                raise ValueError("Подключённый канал изменился.")
            await admin_access.audit(uid, "channel_funnel_on" if enabled else "channel_funnel_off")
            return {"ok":True}
        if action == "channel_funnel_next":
            if not cfg["enabled"] or runtime_flags.pushes_halted():
                raise ValueError("Канал на паузе или включён стоп-кран рассылок.")
            now = datetime.now(timezone.utc)
            slot = await channel_funnel.next_manual_slot(cfg, now)
            if slot is None:
                raise ValueError("В расписании нет свободного слота.")
            at, _ = slot
            stamp = int(at.timestamp())
            if body.get("preview") is True:
                return {"slot": stamp, "when": at.strftime("%d.%m.%Y %H:%M"), "channel": cfg["title"],
                        "zone": cfg["timezone"]}
            expected = body.get("slot")
            if type(expected) is not int or expected != stamp:
                raise ValueError("Очередь уже изменилась. Проверь следующий слот ещё раз.")
            policy = await store.funnel_policy(cfg)
            pid = await channel_funnel.enqueue_slot(cfg, (policy or {}).get("language", "ru"), now, slot, manual=True)
            if pid is None:
                raise ValueError("Слот уже обработан или настройки канала изменились.")
            bot = admin_ops._bot()
            try:
                ok = await service.deliver(bot, pid, allow_legacy=False, manual_owner=uid)
            finally:
                await bot.session.close()
            await admin_access.audit(uid, "channel_funnel_send_now", pid)
            if not ok:
                raise ValueError("Очередь не подтвердила публикацию. Проверь текущий статус поста.")
            return {"ok": True, "id": pid}
        if action=="channel_metrics":
            rows=await store.metrics(cfg["chat_id"], include_conversions=True)
            return {"items":rows}
        if action=="channel_schedule":
            zone=str(body.get("zone",""))
            hours=service.validate_schedule(zone,str(body.get("hours","")))
            await store.schedule(zone,hours)
            await admin_access.audit(uid,"schedule_changed")
            return {"ok":True}
        if action=="channel_queue_action":
            pid=int(body.get("id"))
            op=body.get("op")
            async with store.connection() as db:
                row=await (await db.execute("SELECT * FROM editor_post WHERE id=? AND chat_id=? AND category<>'profit'",(pid,cfg["chat_id"]))).fetchone()
            if not row:
                raise ValueError("Пост не найден или управляется Profit Studio.")
            if op=="send":
                if runtime_flags.pushes_halted():
                    raise ValueError("Включён стоп-кран.")
                bot=admin_ops._bot()
                try:
                    ok=await service.deliver(bot,pid)
                finally:
                    await bot.session.close()
                await admin_access.audit(uid,"channel_send_requested",pid)
                return {"ok":ok}
            if op=="resolve":
                await store.resolve(pid,cfg["chat_id"])
            elif op in {"cancel","schedule"}:
                async with store.connection() as db:
                    await db.execute("BEGIN IMMEDIATE")
                    if op=="cancel":
                        cur=await db.execute("UPDATE editor_post SET status='cancelled',error='operator_cancelled' WHERE id=? AND chat_id=? AND status IN ('draft','queued','failed')",(pid,cfg["chat_id"]))
                    else:
                        date=datetime.fromisoformat(str(body.get("when","")))
                        if date.tzinfo is None:
                            date=date.replace(tzinfo=ZoneInfo(cfg["timezone"]))
                        stamp=int(date.timestamp())
                        if stamp<=int(time.time()):
                            raise ValueError("Выбери будущее время.")
                        if await (await db.execute("SELECT 1 FROM editor_post WHERE chat_id=? AND due_at=? AND id<>?",(cfg["chat_id"],stamp,pid))).fetchone():
                            raise ValueError("Время уже занято.")
                        cur=await db.execute("UPDATE editor_post SET status='queued',due_at=? WHERE id=? AND chat_id=? AND status IN ('draft','queued','failed')",(stamp,pid,cfg["chat_id"]))
                    await db.commit()
                    if not cur.rowcount:
                        raise ValueError("Статус уже изменился.")
            else:
                raise ValueError("Неизвестная операция.")
            await admin_access.audit(uid,"channel_"+op,pid)
            return {"ok":True}
    except (ValueError,TypeError,ZoneInfoNotFoundError) as exc:
        return {"error":str(exc)}
    return {"error":"Неизвестное действие."}
