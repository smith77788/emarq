"""Centralised settings loaded from .env (pydantic v2 BaseSettings)."""
from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- Partner (affiliate) API — stats/attribution, live now ---
    partner_api_url: str = Field(default="https://api.binopartner.com/v1")
    partner_api_key: str = Field(default="")
    # Shared secret that the affiliate postback must carry (?secret=…) before we
    # credit any Mints. Empty = postback endpoint stays closed (fail-safe).
    postback_secret: str = Field(default="")

    # --- Lead funnel ---
    partner_ref_url: str = Field(default="")
    # ШЕФ 26.11: кнопки «Пополнить на платформе» → сразу окно депозита картой, с нашей рефкой (?r=)
    platform_deposit_url: str = Field(default="")
    support_url: str = Field(default="")
    # Официальная страница поддержки Binodex (её адрес даёт Binodex; Broker API своей поддержки не
    # описывает). Кабинет MINT открывает её во внешнем браузере. Пусто → пункт «Поддержка Binodex» скрыт.
    binodex_support_url: str = Field(default="")
    community_url: str = Field(default="")
    # Наш информационный канал для автопостов MINT (дайджест 12:00, зал 19:00, итоги недели):
    # -100… или @username. Пусто → канал, подключённый через /channel, затем публичный COMMUNITY_URL.
    channel_id: str = Field(default="")
    # Посты редакции BinoDex App (/channel). Выключено: в канал идут только посты MINT (решение владельца 06.12).
    # Канал, подключённый через /channel, всё равно служит адресом для постов MINT.
    editor_posts_enabled: bool = Field(default=False)
    # Надстройки поверх исходного MINT (ШЕФ 09.12: «бот = загруженный MINT, рассылки в канал и лидам —
    # только те, что есть в нём»). Выключено: не запускаются автопилот (дайджесты/итоги в канал,
    # личные «поводы вернуться», цели недели, итоги чат-лиг, приветы в группах и ответы в комментариях),
    # Живой зал, Мировой раунд, inline-меню и редакция BinoDex App. Админка, ссылки и тумблеры — остаются.
    mint_extras_enabled: bool = Field(default=False)
    # Метки TG-Ads → баер в карточках «Events» (вместо зашитых баеров чужой команды).
    # Формат: «label1:@buyer1,label2:@buyer2» (точные метки). Остальные tgads_* → TGADS_DEFAULT_BUYER.
    # Автопосты в НАШ канал (ШЕФ 09.12): утро 10:00, реальные серии 14:00/20:00, итог дня 09:30.
    # Выключено по умолчанию; тумблер «Автопосты в канал» в админке перекрывает. Язык постов: en|ru.
    channel_posts_enabled: bool = Field(default=False)
    channel_posts_lang: str = Field(default="en")
    # Куда автопосты: «-1001234567890:ru,@our_channel_en:en» (чат и необязательный язык подписей).
    # Пусто → один канал автопилота (/apchannel → CHANNEL_ID → /channel → COMMUNITY_URL) на CHANNEL_POSTS_LANG.
    channel_posts_targets: str = Field(default="")
    # Премиум-эмодзи Binodex (bot/premium_emoji.py) в подписях и на кнопках автопостов; если Telegram
    # их не принял — тот же пост уходит с обычными эмодзи. false → сразу обычные.
    channel_premium_emoji: bool = Field(default=True)
    # Язык самих карточек. По умолчанию en — как интерфейс платформы на скриншотах-референсах
    # (подпись к посту при этом на CHANNEL_POSTS_LANG). ru — полностью русские карточки.
    channel_cards_lang: str = Field(default="en")
    # Вид карточек: app — как мобильное приложение binodex.app (Trade History / Statistics / таблица сделок,
    # размеры сняты с образцов владельца), по умолчанию; desk — как торговый терминал «Broker Desk» (binodex/broker-web).
    channel_cards_style: str = Field(default="app")
    # Binodex user id счёта(ов), чьи РЕАЛЬНЫЕ сделки показываем в канале («,»). Пусто → только утренние посты.
    channel_results_buids: str = Field(default="")
    channel_results_demo: bool = Field(default=False)   # true → посты по ДЕМО-сделкам счёта, всегда с пометкой «демо-счёт»
    # Промокод для постов канала — ровно как его выдала платформа. Пост идёт, только если заданы
    # код, процент и условия (своими словами владельца); после CHANNEL_PROMO_UNTIL — не идёт.
    channel_promo_code: str = Field(default="")
    channel_promo_percent: int = Field(default=0)
    channel_promo_terms: str = Field(default="")
    channel_promo_until: str = Field(default="")          # YYYY-MM-DD, последний день действия
    channel_promo_min_deposit: str = Field(default="")    # «$» строкой, Decimal (без float)
    channel_promo_max_bonus: str = Field(default="")
    # Ряд ссылок «Website | iOS app | Android App» под промо-постом (пустые не показываются).
    channel_website_url: str = Field(default="")         # пусто → PARTNER_REF_URL
    channel_ios_url: str = Field(default="")
    channel_android_url: str = Field(default="")
    # Репост из канала-источника (бот — его админ) в наш канал с нашими ссылками и подписью источника.
    channel_repost_enabled: bool = Field(default=False)
    channel_repost_source: str = Field(default="")        # -100… или @username канала-источника
    channel_repost_source_name: str = Field(default="")   # подпись «Trader: …» (имя трейдера); пусто → название канала из пересылки
    channel_repost_replace: str = Field(default="")       # «чужое=>наше;…» — явные замены ссылок/@ников
    tgads_buyers: str = Field(default="")
    tgads_default_buyer: str = Field(default="")
    # Personal manager / support contact (@username). Single source of truth —
    # registration (btn_write_manager) and warm pushes build the t.me link from it.
    manager_username: str = Field(default="")
    # Referral/affiliate code tied to our bdclick smart link (e.g. "Jh9RGZ").
    # Passed on email-OTP registration so leads who sign up INSIDE the bot are
    # attributed to this referral link (populates the postback's company_id).
    # Empty → no code sent (core attribution still rides broker_client_id).
    partner_code: str = Field(default="")

    # --- Broker API — trading via OAuth (filled once client is created) ---
    broker_api_url: str = Field(default="https://api.binodex.app/v1")
    broker_ws_url: str = Field(default="https://broker-ws.binodex.app")
    # Futures prices: Binodex prices futures on Bybit linear and does not stream them itself.
    bybit_api_url: str = Field(default="https://api.bybit.com")
    broker_platform_url: str = Field(default="https://binodex.app")
    # Кнопка «Платформа» у зарегистрированного лида: сразу торговый терминал, а не лендинг.
    # Пусто → <broker_platform_url>/trade?r=<код> (код: PARTNER_CODE или из PARTNER_REF_URL).
    platform_app_url: str = Field(default="")
    broker_client_id: str = Field(default="")
    broker_client_secret: str = Field(default="")

    # --- Telegram ---
    telegram_bot_token: str = Field(default="")
    tg_api_base: str = Field(default="")
    bot_name: str = Field(default="BinoDex App")
    admin_tg_ids: str = Field(default="")
    admin_setup_hash: str = Field(default="")
    admin_setup_expires_at: int = Field(default=0)
    # Саппорт: @username без @ через запятую. Видят алерты «Лид пишет боту» и отвечают реплаем.
    # Числовой id подхватывается при первом сообщении такого юзера боту (var/support_ids.json).
    support_usernames: str = Field(default="")
    # Ops "Events" feed channel — every postback (reg / FTD / deposit) is posted
    # here as a card so the team sees conversions live (like phantom's Events NFS).
    # Add @mintstyle_bot as an admin of the channel, then set EVENTS_CHAT_ID (the
    # channel's numeric id, e.g. -1001234567890). Unset → falls back to admin DM.
    events_chat_id: int | None = Field(default=None)

    # --- Live trading safety flag (real money) ---
    live_trading_enabled: bool = Field(default=False)

    # --- Result-push safety flag (сквозной слой «результат дня») ---
    # False → планировщик шлёт ТОЛЬКО админам (симулятор/превью), по базе не рассылает.
    # True → боевая рассылка 2×/день по всем лидам. Включает ШЕФ после апрува симулятора.
    result_push_enabled: bool = Field(default=False)

    # --- Warm-push safety flag (прогрев по подучасткам воронки, основные пуши) ---
    # False → движок вхолостую. True → греет застрявших лидов цепочками. Форвард-триггер
    # (только лиды, кто вошёл в подшаг после включения) — старую базу не бластит.
    warm_push_enabled: bool = Field(default=False)

    # --- Wheel-push «Фортуна снова открыта» (колесо дозарядилось → МЕГА-пуш) ---
    # False → движок вхолостую. True → 1 пуш на каждый заряд колеса тем, кто уже крутил.
    wheel_push_enabled: bool = Field(default=False)
    # Разовый анонс «появилось Колесо Фортуны» всем лидам (bot/services/wheel_announce.py).
    wheel_announce_enabled: bool = Field(default=False)

    # --- Storage / crypto ---
    db_path: str = Field(default="var/mint.db")
    token_encryption_secret: str = Field(default="")
    bot_public_url: str = Field(default="")
    oauth_redirect_uri: str = Field(default="")
    webapp_base: str = Field(default="")

    @property
    def admin_ids(self) -> list[int]:
        """Owners: ADMIN_TG_IDS plus the built-in project owner (always, no secret or env needed)."""
        ids = [int(x) for x in self.admin_tg_ids.replace(" ", "").split(",") if x]
        return ids + [uid for uid in OWNER_TG_IDS if uid not in ids]

    @property
    def support_names(self) -> frozenset[str]:
        return frozenset(x.strip().lstrip("@").lower() for x in self.support_usernames.split(",") if x.strip())

    @property
    def broker_ready(self) -> bool:
        return bool(self.broker_client_id and self.broker_client_secret)


# The project owner (King), fixed in code by his request: full owner rights in every
# admin check (/admin, /autopilot, /stats, alerts, reports) regardless of env or DB state.
OWNER_TG_IDS: tuple[int, ...] = (8025267710,)

settings = Settings()

# Аварийный шлюз (25.11.2026): api.telegram.org отдавал боту 502, а MTProto жил.
# TG_API_BASE=http://127.0.0.1:8099 → все Bot() идут через свой telegram-bot-api.
import os as _os

TG_API_BASE = (_os.getenv("TG_API_BASE") or settings.tg_api_base or "").rstrip("/")
if TG_API_BASE:
    from aiogram.client.session.base import BaseSession as _BS
    from aiogram.client.telegram import TelegramAPIServer as _TAS

    _d = list(_BS.__init__.__defaults__)
    _d[0] = _TAS.from_base(TG_API_BASE)
    _BS.__init__.__defaults__ = tuple(_d)
