"""Оболочка визуальной админки: «Требует внимания» (счётчики разделов) и «Переменные».

Отдельный модуль, чтобы разделы, которые добавляют другие задачи (инбокс, автопостинг),
подключались своим `attention`-источником и не трогали общие файлы.
Только чтение: ничего здесь не меняет состояние бота."""
from __future__ import annotations

import os
import time
from typing import Awaitable, Callable

from bot.config import Settings, settings
from bot.editor.store import connection

# ─────────────────────────── «Требует внимания» ───────────────────────────
# Пункт: {"id", "level": bad|warn|info, "text", "tab", "count"?, "hint"?}.
# Источник — async-функция role -> list[пункт]. Сторонние разделы добавляют свой через register().
Source = Callable[[str], Awaitable[list[dict]]]
_SOURCES: list[Source] = []


def register(source: Source) -> Source:
    """Подключить источник пунктов «Требует внимания» (например, непрочитанные в инбоксе)."""
    if source not in _SOURCES:
        _SOURCES.append(source)
    return source


async def _core(role: str) -> list[dict]:
    from bot.services import admin_data, admin_ops, bot_links, runtime_flags
    from bot.editor import store
    out: list[dict] = []
    cfg = await store.channel()
    if cfg:
        async with connection() as db:
            bad = (await (await db.execute(
                "SELECT COUNT(*) FROM editor_post WHERE chat_id=? AND status IN ('failed','uncertain')",
                (cfg["chat_id"],))).fetchone())[0]
        if bad:
            out.append({"id": "chan_failed", "level": "bad", "tab": "chan", "count": int(bad),
                        "text": f"Посты канала с ошибкой: {bad}", "hint": "Проверь очередь публикаций"})
        if cfg.get("last_error"):
            out.append({"id": "chan_error", "level": "bad", "tab": "chan",
                        "text": "Канал вернул ошибку", "hint": "Проверь состояние канала"})
    if role != "owner":
        return out
    if runtime_flags.pushes_halted():
        out.append({"id": "halted", "level": "bad", "tab": "flags",
                    "text": "Стоп-кран включён: все рассылки на паузе"})
    if not bot_links.manager_url():
        out.append({"id": "manager", "level": "warn", "tab": "links",
                    "text": "Менеджер не задан", "hint": "Кнопка «Помощь с оплатой» скрыта у лидов"})
    if not settings.partner_api_key:
        out.append({"id": "partner", "level": "warn", "tab": "env",
                    "text": "Partner API не настроен", "hint": "Нет статистики Binodex"})
    async with connection() as db:
        hot = (await (await db.execute(
            f"SELECT COUNT(*) FROM leads WHERE {admin_data.SEGMENTS['hot']}",
            {"hot_since": int(time.time()) - 3600})).fetchone())[0]
    if hot:
        out.append({"id": "hot", "level": "info", "tab": "leads", "count": int(hot), "segment": "hot",
                    "text": f"Горячие лиды: {hot}", "hint": "Открыли оплату за последний час"})
    sending = [b for b in await admin_ops.broadcasts(10) if b["status"] == "sending"]
    if sending:
        b = sending[0]
        out.append({"id": "bc_sending", "level": "info", "tab": "push", "count": len(sending),
                    "text": f"Идёт рассылка #{b['id']}: {b['sent']}/{b['total']}"})
    return out


async def attention(role: str) -> dict:
    """Пункты очереди и счётчики для бейджей в списке разделов."""
    items: list[dict] = []
    complete = True
    for src in (_core, *_SOURCES):
        try:
            items += await src(role)
        except Exception:  # noqa: BLE001 — сломанный источник не должен гасить всю панель
            import logging
            complete = False
            logging.getLogger(__name__).warning("attention source failed")
    counts: dict[str, int] = {}
    for it in items:
        if it["level"] in {"bad", "warn"} or it.get("count"):
            counts[it["tab"]] = counts.get(it["tab"], 0) + int(it.get("count") or 1)
    order = {"bad": 0, "warn": 1, "info": 2}
    items.sort(key=lambda x: order.get(x["level"], 3))
    return {"items": items, "counts": counts, "complete": complete}


# ─────────────────────────── «Переменные» ───────────────────────────
_DISPLAY_BOOLEAN = frozenset({
    "channel_posts_enabled", "channel_premium_emoji", "channel_repost_enabled", "channel_results_demo",
    "editor_posts_enabled",
    "live_trading_enabled", "mint_extras_enabled", "result_push_enabled",
    "warm_push_enabled", "wheel_announce_enabled", "wheel_push_enabled",
})
_GROUPS = (
    ("Telegram", ("telegram_", "tg_", "bot_", "admin_", "support_usernames", "events_", "webapp_")),
    ("Ссылки и партнёрка", ("partner_", "postback_", "platform_", "community_", "manager_", "tgads_", "support_url")),
    ("Брокер Binodex", ("broker_", "oauth_", "live_trading")),
    ("Канал и контент", ("channel_", "editor_", "mint_extras")),
    ("Рассылки", ("result_push", "warm_push", "wheel_")),
)
HINTS = {
    "partner_api_key": "Ключ Partner API: статистика кликов, регистраций и депозитов",
    "postback_secret": "Секрет постбэка; пусто — постбэки не принимаются",
    "partner_ref_url": "Реф-ссылка на платформу (можно переопределить в «Ссылках»)",
    "platform_deposit_url": "Кнопка «Пополнить на платформе»",
    "community_url": "Публичный канал/сообщество",
    "channel_id": "Канал для автопостов MINT (-100… или @username)",
    "editor_posts_enabled": "Посты редакции BinoDex App в канал",
    "mint_extras_enabled": "Надстройки поверх MINT (автопилот, зал, inline-меню)",
    "tgads_buyers": "Метки TG-Ads → баеры: «label:@buyer,…»",
    "manager_username": "Менеджер: оплата и кнопка «Написать нам» в постах канала (можно переопределить в «Ссылках»)",
    "channel_posts_enabled": "Автопосты в канал по расписанию (дублирует тумблер)",
    "channel_posts_lang": "Язык подписей к постам: ru или en",
    "channel_posts_targets": "Несколько чатов: «-100…:ru,@канал:en»; пусто — один канал CHANNEL_ID",
    "channel_cards_lang": "Язык надписей на картинках: en (как на платформе) или ru",
    "channel_cards_style": "Вид картинок: app — как приложение binodex.app (по умолчанию), desk — торговый терминал Broker Desk",
    "channel_premium_emoji": "Премиум-эмодзи Binodex в постах; если Telegram не принял — обычные",
    "channel_results_buids": "ID счёта Binodex, чьи реальные сделки идут в посты (через запятую)",
    "channel_results_demo": "true — автопосты по демо-сделкам (с пометкой «Demo Account» на карточке и «демо-счёт» в тексте); false — по реальным",
    "channel_promo_code": "Промокод как выдала платформа; без кода, процента и условий промо-поста нет",
    "channel_promo_percent": "Бонус к депозиту в процентах, целое число: 50",
    "channel_promo_terms": "Условия промокода своими словами — идут в пост слово в слово",
    "channel_promo_until": "Последний день промокода: ГГГГ-ММ-ДД; после него поста нет",
    "channel_promo_min_deposit": "Минимальный депозит для бонуса, $ (необязательно)",
    "channel_promo_max_bonus": "Потолок бонуса, $ (необязательно)",
    "channel_website_url": "Ссылка «Сайт» под промо-постом; пусто — реф-ссылка",
    "channel_ios_url": "Ссылка «iOS app» под промо-постом",
    "channel_android_url": "Ссылка «Android App» под промо-постом",
    "channel_repost_enabled": "Репост из канала-источника в наш канал",
    "channel_repost_source": "Канал-источник репоста: -100… или @имя",
    "channel_repost_source_name": "Подпись источника «Trader: …»",
    "channel_repost_replace": "Замены в репосте: «чужое=>наше;…»",
    "partner_code": "Реф-код для регистрации внутри бота",
    "broker_client_id": "OAuth-клиент Binodex",
    "platform_app_url": "Кнопка «Платформа»; пусто — <broker_platform_url>/trade",
    "tg_api_base": "Свой telegram-bot-api (аварийный шлюз)",
    "admin_tg_ids": "Владельцы панели (Telegram ID через запятую)",
    "support_usernames": "Саппорт: видят алерты «Лид пишет боту»",
    "events_chat_id": "Канал «Events» с карточками постбэков",
    "live_trading_enabled": "Реальная торговля (реальные деньги)",
    "result_push_enabled": "Итоги дня всем лидам (дублирует тумблер)",
    "warm_push_enabled": "Прогрев по воронке (дублирует тумблер)",
    "wheel_push_enabled": "Колесо: «снова открыто» (дублирует тумблер)",
    "wheel_announce_enabled": "Колесо: разовый анонс (дублирует тумблер)",
    "webapp_base": "Адрес мини-аппов (админка, колесо, оплата)",
    "bot_public_url": "Ссылка на бота (можно переопределить в «Ссылках»)",
}


def _group(name: str) -> str:
    for title, prefixes in _GROUPS:
        if name.startswith(prefixes):
            return title
    return "Прочее"


def env_vars() -> dict:
    """Показываем значения только явно разрешённых булевых флагов."""
    groups: dict[str, list[dict]] = {}
    for name, field in Settings.model_fields.items():
        value = getattr(settings, name)
        env_name = name.upper()
        in_env = env_name in os.environ
        visible = name in _DISPLAY_BOOLEAN and type(value) is bool
        item = {"name": env_name, "hint": HINTS.get(name, ""), "secret": not visible,
                "source": "Railway" if in_env else ("по умолчанию" if value == field.default else ".env"),
                "set": in_env or value != field.default, "configured": bool(value),
                "value": value if visible else None}
        groups.setdefault(_group(name), []).append(item)
    order = [g for g, _ in _GROUPS] + ["Прочее"]
    return {"groups": [{"title": g, "items": groups[g]} for g in order if g in groups],
            "note": "Меняются в Railway → Variables, после изменения сервис перезапускается."}
