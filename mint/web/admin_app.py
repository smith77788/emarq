"""Визуальная админка BinoDex App — Telegram Mini App (ШЕФ 05.12: «админка в мини-аппе, а не раздел в боте»).

GET  /admin-app                — страница панели (без данных; всё грузится через API).
POST /api/admin/{action}       — {tgdata, ...}: подпись initData + роль (владелец/редактор) на КАЖДЫЙ запрос.

Без правок балансов и реальных денег: только просмотр, ссылки, тумблеры рассылок, канал, доступы.
Каждое изменение пишется в журнал (admin_audit). Зависимости из oauth_app — явно (DI)."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Callable

from aiohttp import web

from bot import admin_access as access
from bot.services import admin_data, admin_ops, admin_panel, bot_links, runtime_flags

logger = logging.getLogger("binodex.admin_app")

_INITDATA_MAX_AGE_S = 6 * 3600   # панель держат открытой долго; роль всё равно проверяется каждый раз
_STAFF = {"me", "overview", "attention", "channel", "channel_toggle"}
_OWNER = {"leads", "lead", "stats", "system", "audit", "roles", "role_set", "links", "link_set", "link_reset",
          "flags", "flag_set", "flag_reset", "halt", "notify_test", "notify_test_target", "notify_test_send",
          "notify_result_preview",
          "mints_adjust", "note_add", "ban", "lead_message", "bc_audience", "bc_test", "bc_start", "bc_cancel",
          "bc_list", "export_csv", "backup", "env", "profit_config", "profit_capture", "profit_trades", "profit_bx_trades", "profit_generate", "profit_prepare", "profit_send", "profit_history", "profit_open", "profit_cancel", "profit_save", "channel_connect", "channel_schedule", "channel_queue_action", "channel_metrics", "channel_funnel", "channel_funnel_next", "channel_quick", "content_config", "content_policy", "content_create", "content_schedule", "content_unschedule"}
_NO_STORE = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


def _flags_payload() -> dict:
    return {"halted": runtime_flags.pushes_halted(),
            "items": [{"key": f.key, "title": f.title, "on": runtime_flags.is_on(f.key), "env": bool(f.attr)}
                      for f in runtime_flags.FLAGS]}


def _links_payload() -> list[dict]:
    return [{"key": i.key, "title": i.title, "hint": i.hint, "value": bot_links.current(i.key),
             "source": bot_links.source(i.key)} for i in bot_links.LINKS]


async def handle(action: str, uid: int, role: str, body: dict) -> dict:
    """Чистая логика API (без HTTP) — её же гоняют тесты."""
    if action.startswith("content_"):
        from bot.editor import content_automation
        return await content_automation.handle(action, uid, body)
    if action.startswith("profit_"):
        from bot.editor import profit_web
        return await profit_web.handle(action, uid, body)
    if action == "me":
        return {"uid": uid, "role": role}
    if action == "attention":
        return await admin_panel.attention(role)
    if action == "env":
        return admin_panel.env_vars()
    if action == "overview":
        data = await admin_data.overview()
        if role != "owner":   # редактор не видит деньги
            data.pop("deposits", None)
        return data
    if action == "channel":
        page = body.get("page", 0)
        return await admin_data.channel(page if type(page) is int else 0, body.get("history") is True)
    if action in {"channel_connect", "channel_schedule", "channel_queue_action", "channel_metrics", "channel_funnel", "channel_funnel_next", "channel_quick"}:
        from bot.editor import channel_web
        return await channel_web.handle(action, uid, body)
    if action == "channel_toggle":
        from bot.editor import store
        on = bool(body.get("on"))
        if not await store.channel():
            return {"error": "Канал не подключён"}
        await store.enable(on)
        await access.audit(uid, "channel_" + ("on" if on else "off"))
        return await admin_data.channel()
    if action == "leads":
        return await admin_data.leads(str(body.get("q", "")), str(body.get("segment", "all")), int(body.get("page", 0) or 0))
    if action in {"lead", "mints_adjust", "note_add", "ban", "lead_message"}:
        try:
            tg_id = int(body.get("tg_id"))
        except (TypeError, ValueError):
            return {"error": "Нужен Telegram ID"}
        extra: dict = {}
        if action == "mints_adjust":
            try:
                delta = int(body.get("delta"))
            except (TypeError, ValueError):
                return {"error": "Сумма — целое число"}
            extra = await admin_ops.adjust_mints(tg_id, delta, str(body.get("reason", "")), uid)
            if "error" not in extra:
                await access.audit(uid, f"mints_{extra['applied']:+d}", tg_id)
        elif action == "note_add":
            await admin_ops.add_note(tg_id, str(body.get("text", "")), uid)
        elif action == "ban":
            from bot.services import antispam
            if body.get("on"):
                ok = await antispam.ban(tg_id, "admin_panel", by_id=uid)
            else:
                ok = await antispam.unban(tg_id)
            if ok:
                await access.audit(uid, "ban" if body.get("on") else "unban", tg_id)
            else:
                extra = {"error": "Не изменилось (админа/саппорта забанить нельзя)"}
        elif action == "lead_message":
            extra = await admin_ops.message_lead(tg_id, str(body.get("text", "")), str(body.get("button_text", "")),
                                                 str(body.get("button_url", "")))
            if extra.get("result") == "sent":
                await access.audit(uid, "lead_message", tg_id)
        data = await admin_data.lead(tg_id)
        if not data:
            return {"error": "Лид не найден"}
        from bot.services import antispam
        data |= {"notes": await admin_ops.notes(tg_id), "mint_history": await admin_ops.mint_history(tg_id),
                 "banned": antispam.is_banned_sync(tg_id)}
        return data | extra
    if action == "bc_audience":
        return {"count": len(await admin_ops.audience(str(body.get("segment", ""))))}
    if action in {"bc_test", "bc_start"}:
        args = (str(body.get("text", "")), str(body.get("button_text", "")), str(body.get("button_url", "")))
        if action == "bc_test":
            return await admin_ops.message_lead(uid, *args)
        res = await admin_ops.start_broadcast(str(body.get("segment", "")), *args, uid)
        if "id" in res:
            await access.audit(uid, f"broadcast_start:{body.get('segment')}", res["id"])
        return res | {"items": await admin_ops.broadcasts()}
    if action == "bc_cancel":
        try:
            bid = int(body.get("id"))
        except (TypeError, ValueError):
            return {"error": "Нет id"}
        await admin_ops.cancel_broadcast(bid)
        await access.audit(uid, "broadcast_cancel", bid)
        return {"items": await admin_ops.broadcasts()}
    if action == "bc_list":
        return {"items": await admin_ops.broadcasts()}
    if action == "export_csv":
        seg = str(body.get("segment", "all"))
        ok = await admin_ops.send_file(uid, await admin_ops.leads_csv(seg), f"leads-{seg}-{int(time.time())}.csv",
                                       "Выгрузка лидов из панели")
        await access.audit(uid, "export_csv:" + seg)
        return {"ok": ok} if ok else {"error": "Не смог отправить файл в личку — напиши боту /start"}
    if action == "backup":
        try:
            data = await admin_ops.db_backup_bytes()
        except ValueError as exc:
            return {"error": str(exc)}
        ok = await admin_ops.send_file(uid, data, f"mint-backup-{int(time.time())}.db",
                                       "Резервная копия БД. Храни в надёжном месте: внутри email лидов.")
        await access.audit(uid, "db_backup")
        return {"ok": ok} if ok else {"error": "Не смог отправить файл в личку — напиши боту /start"}
    if action == "stats":
        return await admin_data.partner_stats()
    if action == "system":
        return await admin_data.system()
    if action == "audit":
        return {"items": await admin_data.audit()}
    if action == "roles":
        return await admin_data.roles()
    if action == "role_set":
        try:
            target = int(body.get("tg_id"))
        except (TypeError, ValueError):
            return {"error": "Нужен Telegram ID"}
        ok = await access.change_role(uid, target, str(body.get("role", "")))
        return (await admin_data.roles()) | ({} if ok else {"error": "Изменение запрещено: владельцы и ты сам защищены"})
    if action == "links":
        return {"items": _links_payload()}
    if action in {"link_set", "link_reset"}:
        key = str(body.get("key", ""))
        if key not in bot_links.BY_KEY:
            return {"error": "Неизвестная ссылка"}
        if action == "link_reset":
            await bot_links.reset_link(key)
            await access.audit(uid, "link_reset:" + key)
            return {"items": _links_payload()}
        try:
            value = bot_links.normalize(key, str(body.get("value", "")))
        except ValueError as exc:
            return {"error": str(exc), "items": _links_payload()}
        if key == "manager" and bot_links.tg_nick(value) and bot_links.tg_nick(value) == bot_links.tg_nick(
                bot_links.current("bot_public_url")):
            return {"error": "Это ссылка на самого бота, а нужна ссылка на менеджера", "items": _links_payload()}
        await bot_links.set_link(key, value, uid)
        await access.audit(uid, "link_changed:" + key)
        return {"items": _links_payload(), "saved": key}
    if action == "flags":
        return _flags_payload()
    if action in {"flag_set", "flag_reset"}:
        key = str(body.get("key", ""))
        if key not in runtime_flags.BY_KEY:
            return {"error": "Неизвестный флаг"}
        if action == "flag_reset":
            await runtime_flags.reset_flag(key)
            await access.audit(uid, "flag_reset:" + key)
        else:
            on = bool(body.get("on"))
            await runtime_flags.set_flag(key, on, uid)
            await access.audit(uid, f"flag_{'on' if on else 'off'}:{key}")
        return _flags_payload()
    if action == "notify_result_preview":
        if role != "owner":
            return {"error": "Раздел доступен владельцу"}
        from bot.services import result_push_preview
        return result_push_preview.diagnose(str(body.get("slot") or "morning"))
    if action in {"notify_test", "notify_test_target", "notify_test_send"}:
        return await _notify_test(action, uid, body)
    if action == "halt":
        on = bool(body.get("on"))
        await runtime_flags.set_flag(runtime_flags.HALT, on, uid)
        await access.audit(uid, "pushes_halt" if on else "pushes_resume")
        return _flags_payload()
    return {"error": "Неизвестное действие"}


async def _notify_test(action: str, uid: int, body: dict) -> dict:
    """Ручная проверка уведомлений: одно сообщение выбранного типа — только на сохранённый
    тестовый ID владельца (ID берётся из базы, не из запроса), мимо тумблеров и стоп-крана."""
    from bot.services import notify_test as nt
    extra: dict = {}
    if action == "notify_test_target":
        try:
            target = await nt.set_target(uid, body.get("tg_id"))
        except ValueError as exc:
            return {"error": str(exc)}
        await access.audit(uid, "notify_test_target", target)
        extra = {"saved": True}
    target = await nt.get_target(uid)
    if action == "notify_test_send":
        kind = str(body.get("kind", ""))
        if kind not in nt.KINDS:
            return {"error": "Неизвестный тип уведомления"}
        if target is None:
            return {"error": "Сначала сохрани тестовый Telegram ID"}
        opts = {k: body.get(k) for k in ("variant", "post_kind", "lang") if body.get(k) not in (None, "")}
        extra = {"kind": kind, "result": await nt.send(kind, target, opts)}
        await access.audit(uid, f"notify_test:{kind}:{extra['result']['status']}", target)
    return {"target": target, "kinds": [{"key": k, "title": t, "hint": h} for k, (t, h) in nt.KINDS.items()],
            "channel_kinds": list(nt.CHANNEL_KINDS)} | extra


def register_admin_routes(app: web.Application, *, verify: Callable, user_id: Callable) -> None:
    from bot.config import settings

    async def page(_request: web.Request) -> web.Response:
        return web.Response(text=PAGE, content_type="text/html", headers=_NO_STORE)

    async def api(request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action not in _STAFF | _OWNER:
            return web.json_response({"error": "not_found"}, status=404, headers=_NO_STORE)
        try:
            # Increase the bounded payload only for the owner screenshot operation.
            if action == "profit_capture":
                request = request.clone(client_max_size=5*1024*1024)
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, json.JSONDecodeError):
            return web.json_response({"error": "bad_request"}, status=400, headers=_NO_STORE)
        pairs = verify(str(body.get("tgdata", "")), settings.telegram_bot_token, _INITDATA_MAX_AGE_S)
        uid = user_id(pairs) if pairs else None
        role = await access.role(uid) if uid else None
        if role not in {"owner", "editor"}:
            return web.json_response({"error": "auth"}, status=403, headers=_NO_STORE)
        if action in _OWNER and role != "owner":
            return web.json_response({"error": "Раздел доступен владельцу"}, status=403, headers=_NO_STORE)
        try:
            data = await handle(action, uid, role, body)
        except Exception:  # noqa: BLE001 — панель не должна ронять веб-процесс
            logger.exception("admin api %s failed", action)
            return web.json_response({"error": "Ошибка сервера"}, status=500, headers=_NO_STORE)
        return web.json_response(data, headers=_NO_STORE)

    app.router.add_get("/admin-app", page)
    app.router.add_post("/api/admin/{action}", api)


_UI = Path(__file__).with_name("admin_ui")


def _build_page() -> str:
    """Страница собирается из admin_ui/ (html + css + js) в один ответ: один запрос, никаких данных внутри."""
    html = (_UI / "index.html").read_text(encoding="utf-8")
    return (html.replace("/*__CSS__*/", (_UI / "admin.css").read_text(encoding="utf-8"))
                .replace("/*__JS__*/", (_UI / "admin.js").read_text(encoding="utf-8")))


PAGE = _build_page()
