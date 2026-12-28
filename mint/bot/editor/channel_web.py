"""Owner-only channel controls for the visual admin panel."""
import asyncio
import base64
import re
from secrets import token_hex
from dataclasses import replace
from io import BytesIO
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram.exceptions import TelegramAPIError
from PIL import Image

from bot import admin_access
from bot.editor import campaign_posts, channel_funnel, product_story, rich_posts, store, service
from bot.services import admin_ops, post_edit, runtime_flags


def _can_post(member):
    return member.status == "creator" or (
        member.status == "administrator" and bool(getattr(member, "can_post_messages", False))
    )


async def _verify_connected_publisher(chat_id, uid):
    """Honor Telegram's current grant for this channel without rebinding it."""
    bot = admin_ops._bot()
    try:
        member = await bot.get_chat_member(chat_id, uid)
        if not _can_post(member):
            raise ValueError("Канал подключён. В Telegram этому аккаунту нужно право публиковать сообщения в канале.")
        me = await bot.get_me()
        if not _can_post(await bot.get_chat_member(chat_id, me.id)):
            raise ValueError("Канал подключён. Дай боту право публиковать сообщения в канале.")
    except TelegramAPIError as exc:
        raise ValueError("Канал подключён, но Telegram не подтвердил права публикации. Проверь права бота и аккаунта в канале.") from exc
    finally:
        await bot.session.close()


def _publication_preview(post):
    campaign, rotation = channel_funnel.unpack(post)
    pictures = []
    for png in service.campaign_images(campaign, rotation):
        with Image.open(BytesIO(png)) as original:
            image = original.convert("RGB")
            image.thumbnail((800, 1120 if campaign.report_image else 450), Image.Resampling.LANCZOS)
            buffer = BytesIO()
            image.save(buffer, "JPEG", quality=87, optimize=True)
        pictures.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
    keyboard = service.campaign_buttons(0, campaign)
    sections = product_story.sections(campaign)
    preview = {"images": pictures, "caption": campaign.caption, "format": campaign.kind,
               "buttons": [button.text for row in keyboard.inline_keyboard for button in row],
               "button_styles": [button.style for row in keyboard.inline_keyboard for button in row]}
    if not sections:
        preview["caption_html"] = campaign_posts.publication_caption(campaign)
        preview["caption_above_media"] = campaign_posts.caption_above_media(campaign)
    if sections:
        preview.update(format=campaign.kind, title=campaign.headline, intro=product_story.introduction(campaign),
                       footer=product_story.footer(campaign), sections=sections)
    return preview


_EDITABLE = {"draft", "queued", "failed"}


async def _queue_row(db, pid, chat_id):
    return await (await db.execute(
        "SELECT * FROM editor_post WHERE id=? AND chat_id=? AND category<>'profit'", (pid, chat_id),
    )).fetchone()


def _queue_revision(row):
    return store.funnel_revision(row["chat_id"], row["due_at"], row["body"], row["media_id"])


def _queue_editor(row):
    editor = {"revision": _queue_revision(row), "caption": post_edit.plain(row["body"])}
    if row["media_type"] == "funnel":
        campaign, _ = channel_funnel.unpack(row)
        editor["caption"] = campaign.caption
        sections = product_story.sections(campaign)
        if sections:
            editor.update(title=campaign.headline, intro=product_story.introduction(campaign),
                          footer=product_story.footer(campaign), sections=sections)
    return editor


def _edited_content(row, body):
    if row["media_type"] != "funnel":
        limit = 1024 if row["media_type"] in {"photo", "video"} else 4096
        return post_edit.from_plain(campaign_posts.field(body, "caption", limit)), row["media_id"]
    campaign, rotation = channel_funnel.unpack(row)
    if campaign.report_image:
        raise ValueError("Подпись отчёта рассчитывается из тех же сделок, что и карточка.")
    sections = product_story.sections(campaign)
    if sections:
        title = campaign_posts.field(body, "title", 72)
        intro = campaign_posts.field(body, "intro", 480)
        footer = campaign_posts.field(body, "footer", 240, required=False)
        details = body.get("details")
        if not isinstance(details, list) or len(details) != len(sections):
            raise ValueError("Заполни пояснение к каждому разделу.")
        details = [campaign_posts.field({"text": detail}, "text", 140) for detail in details]
        story = {"intro": intro, "footer": footer, "details": details}
        lines = "\n".join(f"{name} · {detail}" for (name, _), detail in zip(sections, details, strict=True))
        caption = "\n\n".join(part for part in (title, intro, lines, footer) if part)
        campaign = replace(campaign, headline=title, highlight=title, caption=caption, story_text=story)
    else:
        caption = campaign_posts.field(body, "caption", 950)
        title = caption.splitlines()[0]
        if len(title) > 72:
            raise ValueError("Первая строка баннера должна быть не длиннее 72 символов.")
        if campaign.expires:
            if campaign.badge and campaign.badge not in caption:
                raise ValueError("Оставь действующий промокод в подписи.")
            campaign = replace(campaign, caption=caption)
        elif rich_posts.is_post(campaign):
            # The banner keeps its own short headline; only the post text changes.
            campaign = replace(campaign, caption=caption)
        else:
            campaign = replace(campaign, headline=title, highlight=title, caption=caption)
    if campaign.rich and campaign.caption != row["body"]:
        campaign = replace(campaign, rich={**campaign.rich, "owner_edited": True})
    return campaign.caption, channel_funnel.packed(campaign, rotation)


async def _future_queue(cfg, body):
    stamp = body.get("slot")
    op = body["op"]
    now = datetime.now(timezone.utc)
    slots = await channel_funnel.scheduled_slots(cfg, now)
    slot = next((candidate for candidate, eligible in slots
                 if int(candidate[0].timestamp()) == stamp and eligible is not False), None)
    policy = await store.funnel_policy(cfg)
    if not slot or not policy or not policy["enabled"]:
        raise ValueError("Слот уже изменился. Обнови расписание.")
    language = policy["language"]
    cfg = {**cfg, "policy": policy}
    if op == "preview_slot":
        post = await channel_funnel.preview_slot(cfg, language, now, slot)
        return {"post": await asyncio.to_thread(_publication_preview, post)}
    if op == "prepare_slot":
        pid = await channel_funnel.enqueue_slot(cfg, language, now, slot, manual=True)
        if pid is None:
            raise ValueError("Слот уже изменился. Обнови расписание.")
        return {"ok": True, "id": pid}
    post = await channel_funnel.preview_slot(cfg, language, now, slot)
    async with store.connection() as db:
        await db.execute("BEGIN IMMEDIATE")
        if await (await db.execute(
            "SELECT 1 FROM editor_channel WHERE id=1 AND chat_id=? AND owner_id=? AND timezone=? AND hours=?",
            (cfg["chat_id"], cfg["owner_id"], cfg["timezone"], cfg["hours"]),
        )).fetchone() is None:
            raise ValueError("Расписание уже изменилось.")
        result = await db.execute(
            "INSERT INTO editor_post(chat_id,body,category,due_at,status,created_at,error,media_type,media_id)"
            " VALUES(?,?,'funnel',?,'cancelled',?,'operator_cancelled','funnel',?) ON CONFLICT(chat_id,due_at)"
            " DO UPDATE SET status='cancelled',error='operator_cancelled' "
            "WHERE editor_post.status='queued' AND (editor_post.template_id IS NOT NULL OR editor_post.media_type='funnel')",
            (cfg["chat_id"], post["body"], stamp, int(now.timestamp()), post["media_id"]),
        )
        if not result.rowcount:
            raise ValueError("Слот уже обрабатывается.")
        await db.commit()
    return {"ok": True}


async def _quick_publish(cfg, uid, body):
    op = body.get("op")
    if op not in ("preview", "save", "send", "test"):
        raise ValueError("Выбери действие с публикацией.")
    policy = await store.funnel_policy(cfg)
    language = (policy or {}).get("language", "ru")
    bot_enabled = bool(((policy or {}).get("program") or {}).get("feed_since"))
    audience = body.get("audience", "both" if bot_enabled else "channel")
    if audience not in ("channel", "bot", "both"):
        raise ValueError("Выбери, куда отправить публикацию.")
    request_id = body.get("request_id")
    if request_id is None and op == "preview":
        stamp = int(time.time()) // 86400
        request_id = f"{stamp:08x}{token_hex(12)}"
        previous = body.get("previous_request_id")
        if isinstance(previous, str) and re.fullmatch(r"[0-9a-f]{32}", previous):
            next_rotation = (int(previous[-7:], 16) + 1) % (2**28)
            request_id = f"{request_id[:-7]}{next_rotation:07x}"
    if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
        raise ValueError("Открой новый предпросмотр.")
    rotation = int(request_id[-7:], 16)
    kind = body.get("kind")
    if isinstance(kind, str) and kind in channel_funnel.REPORTS:
        # Anchor the immediate edition to its request so variants and approval are reproducible.
        # The first eight hex digits contain the day assigned by the server.
        stamp = int(request_id[:8], 16)
        today = int(time.time()) // 86400
        if not today - 1 <= stamp <= today:
            raise ValueError("Открой новый предпросмотр этой публикации.")
        at = datetime.fromtimestamp(stamp * 86400 + 18 * 3600, timezone.utc)
        campaign = await channel_funnel.report_campaign(kind, language, at, rotation)
    elif kind in ("bonus", "reminder", "contest"):
        now = datetime.now(timezone.utc)
        if kind == "contest":
            offer = channel_funnel.live_contest((policy or {}).get("program"), language, now)
        else:
            offer = channel_funnel.live_offer(now, language, reminder=kind == "reminder")
        if not offer:
            if kind == "reminder":
                raise ValueError("Напоминание доступно в последние 3 часа действующей акции.")
            raise ValueError("Укажи действующие условия и срок в настройках, чтобы запустить этот выпуск.")
        campaign, _ = offer
    else:
        campaign = channel_funnel.quick_campaign(kind, language, rotation)
    campaign = replace(campaign, channel_only=audience == "channel", audience=audience)
    # «Другой вариант» changes the rotation, so it also brings a new banner.
    if not product_story.sections(campaign):
        campaign = rich_posts.fresh(campaign, "quick", rotation)
    text, media = campaign.caption, channel_funnel.packed(campaign, rotation)
    if "caption" in body:
        if product_story.sections(campaign):
            raise ValueError("Текст этого формата можно изменить в черновике.")
        text, media = _edited_content({"body": text, "media_id": media, "media_type": "funnel"}, body)
    revision = store.funnel_revision(cfg["chat_id"], 0, text, media)
    if op == "preview":
        return {"request_id": request_id, "revision": revision, "channel": cfg["title"], "audience": audience,
                "post": await asyncio.to_thread(_publication_preview, {"body": text, "media_id": media})}
    if body.get("revision") != revision:
        raise ValueError("Пост изменился. Обнови предпросмотр.")
    if op == "test":
        campaign, rotation = channel_funnel.unpack({"body": text, "media_id": media})
        bot = admin_ops._bot()
        try:
            pictures = await asyncio.to_thread(service.campaign_images, campaign, rotation)
            if campaign.expires and campaign.expires <= time.time():
                raise ValueError("Срок акции вышел. Обнови предпросмотр.")
            await service.send_campaign(bot, uid, 0, campaign, pictures)
        finally:
            await bot.session.close()
        await admin_access.audit(uid, "channel_quick_test")
        return {"ok": True}
    if op == "send" and (runtime_flags.pushes_halted() or (audience != "bot" and not cfg["enabled"])):
        raise ValueError("Отправка приостановлена. Публикацию можно сохранить как черновик.")
    row = await store.quick_draft(cfg, request_id, text, media)
    if not row:
        raise ValueError("Черновик или канал изменились. Открой новый предпросмотр.")
    pid = row["id"]
    if op == "save":
        return {"ok": True, "id": pid, "status": row["status"]}
    if row["status"] == "sent":
        return {"ok": True, "id": pid}
    if row["status"] != "draft":
        raise ValueError("Публикация уже обрабатывается. Проверь её в очереди.")
    bot = admin_ops._bot()
    try:
        sent = await service.deliver(bot, pid, allow_legacy=False,
                                     manual_binding_owner=cfg["owner_id"], manual_revision=_queue_revision(row))
    finally:
        await bot.session.close()
    await admin_access.audit(uid, "channel_quick_send", pid)
    if not sent:
        raise ValueError(f"Отправка не подтверждена. Проверь пост #{pid} в очереди.")
    return {"ok": True, "id": pid}


def _validated_slots(value, hours):
    if not isinstance(value, dict) or set(value) - set(hours.split(",")):
        raise ValueError("Время слота изменилось. Обнови настройки расписания.")
    slots = {}
    for hour, rule in value.items():
        if not isinstance(rule, dict) or type(rule.get("channel_only")) is not bool:
            raise ValueError("Некорректное правило слота.")
        topic = rule.get("topic")
        if topic is not None and (not isinstance(topic, str) or topic not in channel_funnel.TOPICS):
            raise ValueError("Выбери тему из списка.")
        audience = rule.get("audience")
        if audience not in (None, "bot", "both"):
            raise ValueError("Некорректные получатели выпуска.")
        if topic or rule["channel_only"] or audience:
            slots[hour] = {"topic": topic, "channel_only": rule["channel_only"]}
            if audience:
                slots[hour]["audience"] = audience
    return slots


def _validated_contest(value, language):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("Некорректные условия турнира.")
    details = {key: campaign_posts.field(value, key, limit, required=required)
               for key, limit, required in (("title", 72, False), ("terms", 480, True), ("code", 24, False),
                                            ("prize_pool", 16, True), ("expires", 40, True),
                                            ("source", 180, True), ("join", 180, True))}
    target = urlsplit(details["join"])
    if target.scheme != "https" or not target.hostname or target.username or target.password or any(
        c.isspace() for c in details["join"]
    ):
        raise ValueError("Нужна прямая HTTPS-ссылка на участие в турнире.")
    campaign_posts.build("contest", language, details)
    return details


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
        if not cfg:
            raise ValueError("Канал ещё не подключён в разделе «Канал».")
        if cfg["owner_id"] != uid:
            await _verify_connected_publisher(cfg["chat_id"], uid)
        if action == "channel_quick":
            return await _quick_publish(cfg, uid, body)
        if action=="channel_funnel":
            enabled, language = body.get("enabled"), body.get("language")
            if type(enabled) is not bool or language not in {"ru", "en"}:
                raise ValueError("Выбери режим и язык автопубликации.")
            program = body.get("program")
            if program is not None:
                if not isinstance(program, dict):
                    raise ValueError("Некорректные настройки воронки.")
                topics = program.get("topics")
                if (not isinstance(topics, list) or not 1 <= len(topics) <= len(channel_funnel.TOPICS)
                    or any(not isinstance(topic, str) or topic not in channel_funnel.TOPICS for topic in topics)
                    or len(set(topics)) != len(topics)
                    or type(program.get("offers")) is not bool or type(program.get("review")) is not bool
                    or type(program.get("feed", True)) is not bool):
                    raise ValueError("Выбери хотя бы одну тему, режим отправки и правило для акций.")
                existing = await store.funnel_policy(cfg)
                saved = ((existing or {}).get("program") or {}).get("contest")
                contest = program.get("contest")
                prior = ((existing or {}).get("program") or {}).get("feed_since")
                feed = program.get("feed", True)
                feed_since = (prior or int(time.time())) if feed and enabled and not program["review"] else 0
                program = {**{key: program[key] for key in ("topics", "offers", "review")},
                           "contest": saved if saved == contest else _validated_contest(contest, language),
                           "feed": feed, "feed_since": feed_since,
                           "slots": _validated_slots(program.get("slots", {}), cfg["hours"])}
            if not await store.configure_funnel(cfg["chat_id"], cfg["owner_id"], enabled, language, program):
                raise ValueError("Подключённый канал изменился.")
            await admin_access.audit(uid, "channel_funnel_on" if enabled else "channel_funnel_off")
            return {"ok":True}
        if action == "channel_funnel_next":
            preview = body.get("preview") is True
            now = datetime.now(timezone.utc)
            if preview and type(body.get("id")) is int:
                async with store.connection() as db:
                    queued = await (await db.execute(
                        "SELECT body,media_id FROM editor_post WHERE id=? AND chat_id=? AND media_type='funnel' "
                        "AND status IN ('queued','draft','failed','uncertain')",
                        (body["id"], cfg["chat_id"]),
                    )).fetchone()
                if not queued:
                    raise ValueError("Публикации уже нет в очереди.")
                return {"post": await asyncio.to_thread(_publication_preview, queued)}
            if not preview and (not cfg["enabled"] or runtime_flags.pushes_halted()):
                raise ValueError("Канал на паузе или включён стоп-кран рассылок.")
            slot = await channel_funnel.next_manual_slot(cfg, now)
            if slot is None:
                raise ValueError("В расписании нет свободного слота.")
            at, _ = slot
            stamp = int(at.timestamp())
            policy = await store.funnel_policy(cfg)
            language = (policy or {}).get("language", "ru")
            cfg = {**cfg, "policy": policy}
            if preview:
                post = await channel_funnel.preview_slot(cfg, language, now, slot)
                data = {"slot": stamp, "when": at.strftime("%d.%m.%Y %H:%M"), "channel": cfg["title"],
                        "zone": cfg["timezone"],
                        "revision": store.funnel_revision(cfg["chat_id"], stamp, post["body"], post["media_id"])}
                if body.get("render") is True:
                    data["post"] = await asyncio.to_thread(_publication_preview, post)
                return data
            expected = body.get("slot")
            revision = body.get("revision")
            stale = "Публикация или слот изменились. Обнови предпросмотр и подтверди ещё раз."
            if type(expected) is not int or expected != stamp or not isinstance(revision, str) or len(revision) != 64:
                raise ValueError(stale)
            pid = await channel_funnel.enqueue_slot(cfg, language, now, slot, manual=True, expected_revision=revision)
            if pid is None:
                raise ValueError(stale)
            bot = admin_ops._bot()
            try:
                # The requester was authorized above. The queue stays bound to
                # the saved connection, and the audit below records the requester.
                ok = await service.deliver(bot, pid, allow_legacy=False,
                                           manual_binding_owner=cfg["owner_id"], manual_revision=revision)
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
            hours=service.validate_schedule(zone, str(body.get("hours", "")), max_slots=service.MAX_DAILY_TIMES)
            policy = await store.funnel_policy(cfg)
            program = (policy or {}).get("program")
            if policy and policy["enabled"] and not (program or {}).get("review"):
                hours = service.fill_daily_slots(hours, program)
            await store.schedule(zone,hours)
            await admin_access.audit(uid,"schedule_changed")
            return {"ok":True}
        if action == "channel_queue_action":
            op = body.get("op")
            if op in {"preview_slot", "prepare_slot", "cancel_slot"}:
                result = await _future_queue(cfg, body)
                if op != "preview_slot":
                    await admin_access.audit(uid, "channel_" + op, body.get("slot"))
                return result
            pid = body.get("id")
            if type(pid) is not int or not 0 < pid < 2**63:
                raise ValueError("Некорректный номер публикации.")
            async with store.connection() as db:
                row = await _queue_row(db, pid, cfg["chat_id"])
            if not row:
                raise ValueError("Пост не найден или управляется Profit Studio.")
            if op == "resolve":
                if not await store.resolve(pid, cfg["chat_id"]):
                    raise ValueError("Статус уже изменился.")
            elif op == "send":
                if runtime_flags.pushes_halted():
                    raise ValueError("Включён стоп-кран.")
                bot = admin_ops._bot()
                try:
                    ok = await service.deliver(bot, pid, allow_legacy=True, allow_queued_funnel=True)
                finally:
                    await bot.session.close()
                await admin_access.audit(uid, "channel_send_requested", pid)
                if not ok:
                    raise ValueError("Отправка не подтверждена. Проверь статус в очереди.")
                return {"ok": True}
            elif op in {"edit", "save", "cancel", "schedule"}:
                if row["status"] not in _EDITABLE:
                    raise ValueError("Статус уже изменился.")
                if op == "edit":
                    return {"edit": _queue_editor(row)}
                async with store.connection() as db:
                    await db.execute("BEGIN IMMEDIATE")
                    current = await _queue_row(db, pid, cfg["chat_id"])
                    if current is None or current["status"] not in _EDITABLE:
                        raise ValueError("Статус уже изменился.")
                    if op == "cancel":
                        await db.execute("UPDATE editor_post SET status='cancelled',error='operator_cancelled' WHERE id=?", (pid,))
                    elif op == "save":
                        if body.get("revision") != _queue_revision(current):
                            raise ValueError("Пост уже изменился. Открой его заново.")
                        text, media = _edited_content(current, body)
                        await db.execute("UPDATE editor_post SET body=?,media_id=? WHERE id=?", (text, media, pid))
                    else:
                        date = datetime.fromisoformat(str(body.get("when", "")))
                        if date.tzinfo is None:
                            date = date.replace(tzinfo=ZoneInfo(cfg["timezone"]))
                        stamp = int(date.timestamp())
                        if stamp <= int(time.time()):
                            raise ValueError("Выбери будущее время.")
                        if current["category"] == "funnel_bot" and stamp % 60 == 0:
                            # Leave the exact minute available for the public channel schedule.
                            stamp += 1
                        if current["media_type"] == "funnel":
                            campaign, _ = channel_funnel.unpack(current)
                            if campaign.expires is not None and stamp >= campaign.expires:
                                raise ValueError("К этому времени предложение истечёт.")
                        if await (await db.execute(
                            "SELECT 1 FROM editor_post WHERE chat_id=? AND due_at=? AND id<>?", (cfg["chat_id"], stamp, pid)
                        )).fetchone():
                            raise ValueError("Время уже занято.")
                        await db.execute("UPDATE editor_post SET status='queued',due_at=?,error=NULL WHERE id=?", (stamp, pid))
                        if current["media_type"] == "funnel" and current["due_at"] != stamp:
                            await db.execute(
                                "INSERT INTO editor_post(chat_id,body,category,due_at,status,created_at,error)"
                                " VALUES(?,'','funnel',?,'cancelled',?,'operator_rescheduled')",
                                (cfg["chat_id"], current["due_at"], int(time.time())),
                            )
                    await db.commit()
            else:
                raise ValueError("Неизвестная операция.")
            await admin_access.audit(uid, "channel_" + op, pid)
            return {"ok": True}
    except (ValueError,TypeError,ZoneInfoNotFoundError) as exc:
        return {"error":str(exc)}
    return {"error":"Неизвестное действие."}
