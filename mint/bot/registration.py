"""In-bot registration (email-OTP) + stage router.

Flow (approved by ШЕФ): /start → welcome → «Создать аккаунт» → enter email →
Binodex emails a 6-digit code → enter code → account is created on the spot,
attributed to our partner, tokens stored → success card → routed by lead stage.

Mechanics mirror the team's auto-register, adapted to Binodex (which has NO
email/password endpoint — only email-OTP). UX routing is stage-driven (phantom
style): one entry that lands the lead on the screen matching their stage.
"""
from __future__ import annotations

import logging
import re
import time

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
    MenuButtonWebApp, Message, WebAppInfo,
)

from pathlib import Path
from urllib.parse import quote, urlparse

from bot.config import settings
from bot.services.track_url import set_current_tg, tracked, with_ref
from bot.db.database import (
    count_referrals, create_oauth_state, ensure_lead, get_lead, get_tokens,
    grant_welcome, is_live_unlocked, pop_popup, referral_stats, set_mode,
    set_country, set_country_ip, set_funnel_step, set_pref, set_ref_by, set_src, set_status, set_stuck,
)
from bot.i18n import (
    LANG_LABELS, available_langs, country_from_lang_code, detect_lang, resolve_lang,
    get_current_lang, set_current_lang, t,
)
from bot.premium_emoji import (
    BACK_ARROW, BOLT, BRAIN, COPY_LINK, DIAMOND, FINGER_DOWN, GAME, GIFT, GLOBE, GREEN,
    HOURGLASS, HOUSE, INCOMING_ENVELOPE, MONEY, MONEY_WINGS, PERSON, QUESTION, RED, REFRESH,
    ROBOT, ROCKET, TROPHY, WRITING, ZAP_TOPUP, emoji,
)
from bot.reply_menu import LEGACY_TEXTS, main_reply_kb, reply_texts
from bot.services import strategies
from bot.services import trading_engine as te
from bot.services.auth import ensure_fresh_token
from bot.services.broker_api import BrokerApi, BrokerError
from bot.services.root_message import (
    banner_exists, is_video, media_input, remember_banner, show_screen, video_meta,
)
from bot.services.levels import (
    LIVE_UNLOCK_DETECT_USD, MIN_LIVE_DEPOSIT, MINT_PRICE_USD, REFERRAL_FLAT_MINTS,
    WELCOME_MINTS,
    level_for, stake_buttons,
)

logger = logging.getLogger("binodex.registration")

router = Router()

ASSETS = Path(__file__).resolve().parent / "assets"


DEMO_EXPIRY = 15  # seconds — Binodex minimum, keeps the demo fast like the reference

# premium-emoji shorthands (render for the Premium owner, degrade to the glyph)
E_ROCKET = emoji(ROCKET, "🚀")
E_MONEY = emoji(MONEY, "💰")
E_DIAMOND = emoji(DIAMOND, "💎")
E_GAME = emoji(GAME, "🎮")
E_GLOBE = emoji(GLOBE, "🌍")
E_HOURGLASS = emoji(HOURGLASS, "⌛️")
E_TROPHY = emoji(TROPHY, "🏆")
E_QUESTION = emoji(QUESTION, "❓")
E_GIFT = emoji(GIFT, "🧧")
E_HOUSE = emoji(HOUSE, "🏠")
MINT_EMOJI = "5427265776400771678"   # 🔥 — premium emoji for the Mint coin (from ШЕФ)
E_MINT = emoji(MINT_EMOJI, "🔥")
def _manager() -> str:
    """Менеджер для текстов («напиши {manager}») — из админки/конфига, читается при каждом показе."""
    from bot.services.bot_links import manager_label
    return manager_label()
E_GREEN = emoji(GREEN, "🟢")
E_RED = emoji(RED, "🔴")
E_BOLT = emoji(BOLT, "⚡️")
E_BRAIN = emoji(BRAIN, "🧠")
E_FINGER = emoji(FINGER_DOWN, "👇")
E_ROBOT = emoji(ROBOT, "🤖")

# Telegram full-screen 🎉 confetti effect (Bot API 7.9+, private chats only,
# global constant). Old clients ignore it, so the message must read fine without.
PARTY_EFFECT = "5046509860389126442"

# Приветственный стикер после успешной регистрации — анимированный из набора
# BinoDexStickers (⚡️), прислан ШЕФом 13.11.2026.
SUCCESS_STICKER = "CAACAgIAAxkBAAO8avbSmcVGAnZySjhxjpMKtotga0QAAgutAAJWHHBLn4jnUJ9XfiY9BA"


class Reg(StatesGroup):
    email = State()
    code = State()
    bet = State()


# Все лид-facing тексты вынесены в bot/i18n/locales/*/messages.json (см. t()).

# ───────────────────────────── keyboards ─────────────────────────────

def _support_row() -> list[InlineKeyboardButton]:
    from bot.services.bot_links import manager_url
    if manager_url():
        return [InlineKeyboardButton(text=t("btn_support"), url=manager_url())]
    return []


def welcome_kb() -> InlineKeyboardMarkup:
    # Step 1: «Создать аккаунт» → intro screen (reg:intro) that explains the
    # 3-step flow + the gift BEFORE opening the mini-app. Keeps the lead warm.
    rows = [[InlineKeyboardButton(text=t("btn_create_account"),
                                  callback_data="reg:intro",
                                  style="primary", icon_custom_emoji_id=ROCKET)]]
    if _support_row():
        rows.append(_support_row())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def reg_intro_kb() -> InlineKeyboardMarkup:
    # Step 2: the actual registration mini-app on OUR domain → backend reads the
    # lead's real IP → correct geo at the source (fixes server-side PL in events).
    # App opens in the lead's own language. Chat email-OTP (cb_create) = fallback.
    reg_url = f"{settings.webapp_base}/reg-app?lang={get_current_lang()}&m=1"
    rows = [[InlineKeyboardButton(text=t("btn_register"),
                                  web_app=WebAppInfo(url=reg_url),
                                  style="primary", icon_custom_emoji_id=ROCKET)],
            # уже есть Binodex → вход в один тап (их OAuth); state выдаётся по initData на открытии
            [InlineKeyboardButton(text=t("btn_login_binodex"),
                                  web_app=WebAppInfo(url=f"{settings.webapp_base}/reg"),
                                  icon_custom_emoji_id=PERSON)]]
    if _support_row():
        rows.append(_support_row())
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _wheel_btn() -> InlineKeyboardButton:
    """Колесо Фортуны — живая мини-апка (единый хелпер в services.wheel)."""
    from bot.services.wheel import wheel_button
    return wheel_button()


# ─── Постоянная reply-клава снизу (как в phantom) — быстрый доступ к главному ───
# Фильтры reply-кнопок матчат подпись во ВСЕХ локалях (лид шлёт на своём языке).
_LAUNCH_TEXTS = reply_texts("launch_demo") | reply_texts("launch_real")
_HOME_TEXTS = reply_texts("home")
_TOPUP_TEXTS = reply_texts("topup")
_ACCOUNT_TEXTS = reply_texts("account")
_FAQ_TEXTS = reply_texts("faq")


async def _eat_kb_tap(message: Message) -> None:
    """Убрать эхо нажатия reply-кнопки — чтобы вместо «смс» в чате была сразу
    реакция бота. В приватном чате бот вправе удалить входящее сообщение лида."""
    try:
        await message.delete()
    except Exception as exc:  # noqa: BLE001 — удаление не критично, не блокируем
        logger.debug("kb tap delete failed tg=%s: %s", message.from_user.id, exc)

    # Telegram keeps old persistent keyboards across releases. A few labels
    # also match the plain fallback, so refresh only until a hint was sent.
    key = (message.chat.id, message.from_user.id)
    if message.text in LEGACY_TEXTS and key not in _kb_hints:
        try:
            await _attach_reply_kb(message.bot, *key)
        except Exception:
            logger.warning("Could not refresh legacy reply keyboard", exc_info=True)


# id последнего hint-поста «Меню управления» — чтобы при переклейке (смена языка /
# режима) старый удалять, а не копить дубли. Ключ = (chat_id, message_id-владелец):
# message_id уникален ТОЛЬКО в пределах чата, поэтому delete_message должен идти в тот
# же чат, где hint был создан (иначе удалили бы чужое сообщение с тем же id в другом
# чате). Мапа ограничена по размеру — process-local кэш не должен течь.
_KB_HINTS_MAX = 10_000
_kb_hints: dict[tuple[int, int], int] = {}


async def set_platform_menu(bot, chat_id: int, lang: str | None = None) -> None:
    """Кнопка «Платформа» открывает вход по email-коду."""
    url = login_app_url(lang)
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonWebApp(
            text=t("menu_platform", lang=lang) if lang else t("menu_platform"), web_app=WebAppInfo(url=url)))
    except Exception as exc:  # noqa: BLE001 — меню — украшение, поток не ломаем
        logger.debug("platform menu set failed chat=%s: %s", chat_id, exc)


def login_app_url(lang: str | None = None) -> str:
    """Мини-апп входа/регистрации (наша форма → наша партнёрка, реальный IP для гео)."""
    return f"{settings.webapp_base.rstrip('/')}/reg-app?lang={lang or get_current_lang()}&m=1&entry=platform"


async def set_login_menu(bot, chat_id: int, lang: str | None = None) -> None:
    """Кнопка меню «Войти в приложение» для НЕзарегистрированного лида — открывает нашу
    мини-апп регистрации/входа (не платформу в обход реги). После регистрации её
    заменяет set_platform_menu."""
    if not settings.webapp_base:
        return
    try:
        await bot.set_chat_menu_button(chat_id=chat_id, menu_button=MenuButtonWebApp(
            text=t("menu_login", lang=lang) if lang else t("menu_login"),
            web_app=WebAppInfo(url=login_app_url(lang))))
    except Exception as exc:  # noqa: BLE001 — меню — украшение, поток не ломаем
        logger.debug("login menu set failed chat=%s: %s", chat_id, exc)


async def _attach_reply_kb(bot, chat_id: int, tg_id: int) -> None:
    """(Пере)прикрепить постоянную reply-клаву. Reply-клава в TG обновляется только
    новым сообщением с reply_markup, поэтому старый hint-пост удаляем, а новый ставим
    на его место — без дублей. Launch-подпись и язык — по текущему состоянию лида."""
    lead = await get_lead(tg_id)
    key = (chat_id, tg_id)
    old = _kb_hints.pop(key, None)
    if old is not None:
        try:
            await bot.delete_message(chat_id, old)  # тот же chat_id, где hint создан
        except Exception as exc:  # noqa: BLE001 — старый мог быть уже удалён
            logger.debug("old kb hint delete failed tg=%s: %s", tg_id, exc)
    # UNREGISTERED lead gets NO reply keyboard. Its «Launch»/«Top up» buttons route
    # through _ensure_session → set_state(Reg.email) → the lead types email IN CHAT,
    # and chat-reg never sees the real IP → geo lost. Registration must go only
    # through the webapp «Create account» button (real IP → correct geo).
    from bot.admin_access import allowed
    administrator = await allowed(tg_id)
    if not (lead and lead.get("access_token_enc")):
        if administrator:
            from bot.admin_console import keyboard
            await bot.send_message(chat_id, "Управление BinoDex App", reply_markup=keyboard())
        return
    await set_platform_menu(bot, chat_id)
    mode_demo = (lead or {}).get("mode", "demo") != "real"
    try:
        try:
            sent = await bot.send_message(chat_id, t("reply_kb_hint"),
                                          reply_markup=main_reply_kb(mode_demo, administrator))
        except TelegramBadRequest as exc:
            # Only retry an explicit rejection of decoration/keyboard markup.
            # A timeout or other unconfirmed delivery may already have sent it.
            reason = exc.message.lower()
            if not any(marker in reason for marker in (
                "emoji", "reply_markup", "keyboard", "button_type_invalid", "button_style_invalid",
            )):
                raise
            sent = await bot.send_message(chat_id, t("reply_kb_hint"),
                                          reply_markup=main_reply_kb(mode_demo, administrator, decorated=False))
        if len(_kb_hints) >= _KB_HINTS_MAX:  # bound: drop oldest insertion
            _kb_hints.pop(next(iter(_kb_hints)), None)
        _kb_hints[key] = sent.message_id
    except Exception as exc:  # noqa: BLE001 — keyboard is garnish, never block flow
        logger.debug("attach reply kb failed tg=%s: %s", tg_id, exc)


def _back_home_kb() -> InlineKeyboardMarkup:
    """Single «back to home» button for root sub-screens (phantom-style)."""
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                             icon_custom_emoji_id=BACK_ARROW),
    ]])


# ─────────────────────────── stage router ────────────────────────────

async def _home_text(lead: dict, mode_demo: bool = True) -> str:
    """Build the mode-aware hub text with LIVE real/demo balances from the API."""
    real = demo = 0.0
    tg_id = (lead or {}).get("tg_id")
    token = await ensure_fresh_token(tg_id) if tg_id else None
    if token:
        try:
            async with BrokerApi() as api:
                real, demo = await api.balances(token)
        except (BrokerError, Exception) as exc:  # noqa: BLE001 — never block the hub
            logger.warning("home balances failed tg=%s: %s", tg_id, exc)
    return t(
        "home_demo" if mode_demo else "home_real",
        real=f"{real:,.2f}", demo=f"{demo:,.2f}",
        mints=(lead or {}).get("tokens", 0), manager=_manager(),
    )


def _warmup_on(tg_id: int) -> bool:
    """Разминка для живых лидов включается ТОЛЬКО по слову ШЕФа (переводы всех локалей + ОК).
    До этого её видят лишь админы (/warmup)."""
    from bot.warmup import LIVE
    return LIVE or tg_id in settings.admin_ids


async def deliver_entry(bot, chat_id: int, tg_id: int, name: str,
                        source_message_id: int | None = None) -> None:
    """Land the lead on the screen matching their stage, inside the root message.

    Click from the root → the root is edited in place. Click from elsewhere
    (e.g. «Главное меню» under a finish card, or /start) → that source's
    keyboard is stripped and a fresh home spawns below.
    """
    lead = await get_lead(tg_id)
    status = (lead or {}).get("status", "new")
    if status in ("connected", "active"):
        mode_demo = (lead or {}).get("mode", "demo") != "real"
        text = await _home_text(lead or {}, mode_demo)
        await show_screen(bot, chat_id, tg_id, text,
                          source_message_id=source_message_id, photo="home")
    elif (not (lead or {}).get("access_token_enc") and not (lead or {}).get("binodex_user_id")
          and _warmup_on(tg_id)):
        # Новый лид (ни разу не регался) → РАЗМИНКА до регистрации (ШЕФ 22.11, эталон POCKET ROBOT):
        # 5 уровней без денег и без реги, оффер регистрации — после того как увидел бота.
        from bot import warmup
        await warmup.entry(bot, chat_id, tg_id)
    else:
        # Был аккаунт, но сессия слетела → прежний экран входа (перелогин), разминку не повторяем.
        await show_screen(bot, chat_id, tg_id, t("welcome", name=name, welcome=WELCOME_MINTS), welcome_kb(),
                          source_message_id=source_message_id, photo="welcome")


# ──────────────────────────── handlers ───────────────────────────────

_DEPOSIT_PAYLOADS = frozenset({"deposit", "dep"})

# «?start=auto» / «?start=<метка>_auto» (26.11.2026, по просьбе владельца) — вошедший лид попадает на
# главный экран, где первая кнопка «Запустить АВТОТРЕЙД»; запускает он её САМ (скан не стартует сам —
# владелец 26.11: «пусть человек сам запускает»). Новый лид идёт на разминку как обычно. Слово auto
# вырезаем из метки, чтобы источник остался прежним (fb_t1, а не fb_t1_auto) и хвост _c<cid>
# лендинга для mint-capi не пострадал.
_AUTO_RE = re.compile(r"(?:^|_)auto(?=_c[a-z0-9]{8}$|$)", re.IGNORECASE)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, command: CommandObject) -> None:
    # A group /start must never render the user's personal balances or controls.
    if message.chat.type != "private":
        await message.answer("Откройте BinoDex App в личном чате, чтобы запустить приложение.")
        return
    await state.clear()
    # Первый контакт: язык лида из его Telegram-локали (СНГ→ru, остальной мир→свой/en)
    # пишем ПРЯМО при создании записи — иначе колонка lang дефолтится в 'ru' и мир
    # залипает на русском. У вернувшегося лида ensure_lead (ON CONFLICT) язык не трогает.
    logger.info("start tg=%s language_code=%r", message.from_user.id, message.from_user.language_code)
    await ensure_lead(message.from_user.id, detect_lang(message.from_user.language_code))
    # Keep an UNREGISTERED lead's language in sync with their CURRENT Telegram
    # client language: ensure_lead's ON CONFLICT never updates lang, so a lead who
    # switched their Telegram language would otherwise stay stuck on the first-seen
    # one — and the reg mini-app button (?lang=) with it. A manual language pick
    # only exists after registration (the «Язык» button lives in post-reg settings),
    # so this never clobbers a deliberate choice.
    _prior = await get_lead(message.from_user.id)
    if not (_prior and (_prior.get("access_token_enc") or _prior.get("lang_locked"))):
        _fresh = detect_lang(message.from_user.language_code)
        if _fresh != (_prior or {}).get("lang"):
            await set_pref(message.from_user.id, "lang", _fresh)
        set_current_lang(_fresh)
    payload = (command.args or "").strip()
    # Geo suffix "__<CC>" injected by the /go click-redirector (real IP of the
    # lead's AD CLICK → ip-api → countryCode). Strip it off before the ref/src
    # parse, then persist as the trustworthy geo (overrides the server-side PL).
    geo_cc: str | None = None
    if "__" in payload:
        base, _, g = payload.rpartition("__")
        if len(g) == 2 and g.isalpha():
            geo_cc = g.upper()
            payload = base
    # «…?start=<метка>_auto» → слово auto в метку не пишем; вход обычный (главный экран с кнопкой запуска).
    want_auto = bool(_AUTO_RE.search(payload))
    if want_auto:
        payload = _AUTO_RE.sub("", payload, count=1)
    # «t.me/mintstyle_bot?start=deposit» — постоянная ссылка сразу на окно
    # пополнения (виджет Binodex внутри бота). Это не метка трафика → в src не пишем.
    want_deposit = payload.lower() in _DEPOSIT_PAYLOADS
    if want_deposit:
        payload = ""
        logger.info("start tg=%s deposit deep-link", message.from_user.id)
    campaign_action = None
    if payload.startswith("ref_"):
        try:
            ref = int(payload[4:])
            if ref != message.from_user.id:
                await set_ref_by(message.from_user.id, ref)  # first referrer wins
        except ValueError:
            pass
    elif payload:
        # Any non-referral start payload is a traffic tag (buyer / campaign from
        # the ad deep-link) → store first-touch for the Events-feed attribution.
        from bot.editor.store import campaign_payload, visit as editor_visit

        campaign_action = await editor_visit(payload, message.from_user.id)
        parsed = campaign_payload(payload)
        if not parsed or not parsed[1] or campaign_action == parsed[1]:
            source = f"bbch_{parsed[0]}" if parsed else payload
            await set_src(message.from_user.id, source)
        want_deposit = want_deposit or campaign_action == "deposit"
    if geo_cc:
        # Precise geo from the /go click-redirector (lead's ad-click IP) — overrides.
        await set_country_ip(message.from_user.id, geo_cc)
    else:
        # Plain t.me deep-link (no IP): coarse geo from the lead's Telegram language
        # so they aren't stuck on the server-side PL. Fills empty only; a later
        # real-IP capture (deposit/platform web-tap) overrides it.
        lang_cc = country_from_lang_code(message.from_user.language_code)
        if lang_cc:
            await set_country(message.from_user.id, lang_cc)
    # ШЕФ 30.11: гео уже известно → язык лида = его локаль (resolve_lang), если не выбирал руками.
    _now = await get_lead(message.from_user.id)
    if _now and not _now.get("lang_locked") and message.from_user.language_code:
        _want = resolve_lang(message.from_user.language_code, _now.get("country"))
        if _want != _now.get("lang"):
            await set_pref(message.from_user.id, "lang", _want)
        set_current_lang(_want)
    if payload or geo_cc:
        logger.info("start tg=%s payload=%r geo=%s", message.from_user.id, payload, geo_cc)
    if not (_now or {}).get("access_token_enc"):
        # Незарегистрированному — «Войти в приложение» вместо списка команд, на его языке.
        await set_login_menu(message.bot, message.chat.id, (_now or {}).get("lang"))
    # новый = строка лида создана этим же /start (ensure_lead выше) и метки ещё не было
    _is_new = (not (_prior or {}).get("src")
               and time.time() - int((_prior or {}).get("created_at") or 0) < 300)
    if payload.lower().startswith("fb") and _is_new:
        # ШЕФ 26.11: новый лид с ФБ → тема в инбоксе сразу (гео уже есть: лендинг → /go → __CC)
        from bot.services import inbox
        if inbox.is_bound() and message.from_user.id not in settings.admin_ids:
            inbox.open_topic_bg(message.bot, message.from_user.id, "🆕 <b>Новый лид с Facebook</b> — пишите сюда, бот отправит лиду")
    # Ссылка на депозит: вошедший лид сразу видит окно пополнения. Незарегистрированный
    # (нет токена Binodex) — обычный welcome с регистрацией: платить ему ещё некуда.
    opened_pay = False
    if want_deposit and _prior and _prior.get("access_token_enc"):
        try:
            await _open_pay_core(message.bot, message.chat.id, message.from_user.id,
                                 state, "deposit")
            opened_pay = True
        except Exception as exc:  # noqa: BLE001 — не открылось → обычный вход
            logger.warning("deposit deep-link failed tg=%s: %s", message.from_user.id, exc)
    # Welcome-Минты выдаём за РЕГУ (создание аккаунта), а не за голый /start —
    # popup'ом на первом «Начать торговлю» (см. cb_trade_start).
    if (campaign_action and campaign_action not in {"deposit", "referral"} and _prior
            and _prior.get("access_token_enc") and (settings.webapp_base or campaign_action == "autotrade")):
        button = campaign_action_button(campaign_action)
        await deliver_entry(message.bot, message.chat.id, message.from_user.id,
                            message.from_user.first_name or t("default_name"))
        await message.answer(button.text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))
    elif campaign_action == "referral" and _prior and _prior.get("access_token_enc"):
        await _show_invite(message.bot, message.chat.id, message.from_user.id)
    elif not opened_pay:
        await deliver_entry(message.bot, message.chat.id, message.from_user.id,
                            message.from_user.first_name or t("default_name"))
    await _attach_reply_kb(message.bot, message.chat.id, message.from_user.id)
    # Воронка: A1 (welcome показан, рега не нажата). Монотонно — зарегавшийся не откатится.
    await set_funnel_step(message.from_user.id, "A1", first_name=message.from_user.first_name)


# ─── reply-клава: message-хэндлеры (ДО FSM-хэндлеров email/code → приоритет,
#     нажатие кнопки прерывает любой ввод и ведёт в нужный экран) ───────────────
@router.message(F.chat.type == "private", F.text.in_(_LAUNCH_TEXTS))
async def kb_launch(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    tg_id = message.from_user.id
    bot, chat_id = message.bot, message.chat.id
    if te.is_running(tg_id):
        await message.answer(t("already_running"), reply_markup=_running_kb())
        return
    if not await _ensure_session(message, tg_id, state):
        return
    lead = await get_lead(tg_id)
    mode_demo = (lead or {}).get("mode", "demo") != "real"
    if mode_demo:
        if not await _ensure_mints_core(bot, chat_id, tg_id):
            return
        await state.update_data(mode="demo")
        await _show_pairs(bot, chat_id, tg_id, state)
        return
    # real
    if not settings.live_trading_enabled:
        await bot.send_message(chat_id, t("live_soon"))
        return
    if not await _ensure_mints_core(bot, chat_id, tg_id):
        return
    if not await _live_ready(tg_id):
        await _open_pay_core(bot, chat_id, tg_id, state, "deposit")
        return
    await state.update_data(mode="live")
    await _show_pairs(bot, chat_id, tg_id, state)


@router.message(F.chat.type == "private", F.text.in_(_HOME_TEXTS))
async def kb_home(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    await deliver_entry(message.bot, message.chat.id, message.from_user.id,
                        message.from_user.first_name or t("default_name"))


@router.message(F.chat.type == "private", F.text.in_(_TOPUP_TEXTS))
async def kb_topup(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    await _open_pay_core(message.bot, message.chat.id, message.from_user.id,
                         state, "deposit")


@router.message(F.chat.type == "private", F.text.in_(_ACCOUNT_TEXTS))
async def kb_account(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    await _render_account_core(message.bot, message.chat.id, message.from_user.id)


_MORE_TEXTS = {text: key for key in ("wheel", "mints", "levels", "invite", "round")
               for text in reply_texts(key)}


@router.message(F.chat.type == "private", F.text.in_(_MORE_TEXTS))
async def kb_more(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    tg_id = message.from_user.id
    chat_id = message.chat.id
    lead = await get_lead(tg_id)
    if not (lead and lead.get("access_token_enc")):
        await deliver_entry(message.bot, chat_id, tg_id, message.from_user.first_name or t("default_name"))
        return
    key = _MORE_TEXTS[message.text]
    if key == "wheel":
        # A reply-keyboard WebApp launch lacks the signed initData required by the wheel.
        await show_screen(message.bot, chat_id, tg_id, t("wheel_open_hint"),
                          InlineKeyboardMarkup(inline_keyboard=[[_wheel_btn()]]))
    elif key == "round":
        if settings.mint_extras_enabled:
            from bot.league.handlers import cmd_league
            await cmd_league(message)
        else:
            await _attach_reply_kb(message.bot, chat_id, tg_id)
    else:
        render = {"mints": _show_tokens, "levels": _show_levels, "invite": _show_invite}
        await render[key](message.bot, chat_id, tg_id)


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    if message.chat.type != "private":
        await message.answer("Откройте BinoDex App в личном чате, чтобы посмотреть справку.")
        return
    await message.answer(
        "/start — главное меню.\n"
        "Кнопка Mini App внизу чата — вход в приложение.\n"
        "Кнопка FAQ под полем сообщения — ответы на частые вопросы."
    )


@router.message(F.chat.type == "private", F.text.in_(_FAQ_TEXTS))
async def kb_faq(message: Message, state: FSMContext) -> None:
    await _eat_kb_tap(message)
    await state.clear()
    mgr_url = tracked("mgr")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_write_manager"), url=mgr_url, icon_custom_emoji_id=WRITING)],
        [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                              icon_custom_emoji_id=BACK_ARROW)],
    ])
    await show_screen(message.bot, message.chat.id, message.from_user.id, t("faq", manager=_manager()), kb)


@router.callback_query(F.data == "reg:intro")
async def cb_reg_intro(cb: CallbackQuery) -> None:
    """Step 1→2: intro screen explaining the 3-step reg + the gift, then the
    «Зарегистрироваться» button opens the mini-app (reg_intro_kb)."""
    await cb.answer()
    await set_funnel_step(cb.from_user.id, "A2", first_name=cb.from_user.first_name)  # открыл интро/форму
    await show_screen(
        cb.bot, cb.message.chat.id, cb.from_user.id,
        t("reg_intro", welcome=WELCOME_MINTS), reg_intro_kb(),
        source_message_id=cb.message.message_id, photo="intro",
    )


async def to_reg_app(bot, chat_id: int, tg_id: int, state: FSMContext | None = None) -> None:
    """ЕДИНСТВЕННЫЙ путь регистрации и перелогина — мини-апка (ШЕФ 23.11.2026).
    Только там бэкенд видит IP лида → гео. Почту/код в ЧАТЕ бот не принимает нигде.
    Никогда не регался + разминка включена → на его шаг разминки (рега — оттуда)."""
    if state is not None:
        await state.set_state(None)
    lead = await get_lead(tg_id) or {}
    had_account = bool(lead.get("access_token_enc") or lead.get("binodex_user_id"))
    if not had_account and _warmup_on(tg_id):
        from bot import warmup
        await warmup.entry(bot, chat_id, tg_id)
        return
    text = t("relogin_app") if had_account else t("reg_intro", welcome=WELCOME_MINTS)
    await bot.send_message(chat_id, text, reply_markup=reg_intro_kb())


# Старые чат-входы регистрации (кнопки в уже разосланных сообщениях, FSM-состояния
# email/code, сохранённые до 23.11) — все ведут в мини-апку. Чат-OTP выпилен.
@router.callback_query(F.data.in_({"reg:create", "reg:resend", "reg:change_email"}))
async def cb_legacy_chat_reg(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await to_reg_app(cb.bot, cb.message.chat.id, cb.from_user.id, state)


@router.message(Reg.email, F.text)
@router.message(Reg.code, F.text)
async def on_legacy_chat_reg(message: Message, state: FSMContext) -> None:
    await to_reg_app(message.bot, message.chat.id, message.from_user.id, state)


async def _flush_gift_popup(cb: CallbackQuery) -> bool:
    """Показать отложенный подарок-popup (депозит/FTD/реф), если он ждёт лида.
    Возвращает True, если popup показан (callback уже отвечен — второй answer не нужен).
    ЕДИНАЯ точка показа: все подарки выскакивают alert'ом при нажатии любой кнопки."""
    try:
        text = await pop_popup(cb.from_user.id)
    except Exception as exc:  # noqa: BLE001 — popup is garnish, never block the handler
        logger.debug("pop_popup failed tg=%s: %s", cb.from_user.id, exc)
        return False
    if not text:
        return False
    try:
        await cb.answer(text, show_alert=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("gift popup answer failed tg=%s: %s", cb.from_user.id, exc)
        return False


async def _welcome_popup(cb: CallbackQuery) -> bool:
    """Подарок за РЕГУ — alert'ом при первом тапе зарегистрированного лида.
    grant_welcome идемпотентен (welcome_granted), поэтому popup выскочит ровно раз."""
    lead = await get_lead(cb.from_user.id)
    if not (lead and lead.get("access_token_enc")):
        return False  # не за голый /start — только после создания аккаунта
    granted = await grant_welcome(cb.from_user.id, WELCOME_MINTS)
    if granted is None:
        return False
    try:
        await cb.answer(t("welcome_gift_popup", welcome=WELCOME_MINTS), show_alert=True)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("welcome popup answer failed tg=%s: %s", cb.from_user.id, exc)
        return False


async def _answer_or_gift(cb: CallbackQuery) -> None:
    """cb.answer() с проверкой отложенных подарков: pending-подарки (депозит/FTD/реф)
    в приоритете, затем welcome за регу, иначе обычный answer."""
    if await _flush_gift_popup(cb):
        return
    if await _welcome_popup(cb):
        return
    await cb.answer()


@router.callback_query(F.data == "gift:claim")
async def cb_gift_claim(cb: CallbackQuery) -> None:
    """Кнопка «Забрать бонус» из DM-пинга: показываем денежный бонус РАМКОЙ (alert),
    точно как бонус регистрации. Нет отложенного — значит уже забрал (fallback).
    После тапа пинг-сообщение удаляем — чтобы не висело в чате."""
    if not await _flush_gift_popup(cb):
        await cb.answer(t("gift_already"), show_alert=True)
    try:
        await cb.message.delete()
    except Exception as exc:  # noqa: BLE001 — удаление не критично
        logger.debug("gift nudge delete failed tg=%s: %s", cb.from_user.id, exc)


@router.my_chat_member(F.chat.type == "private")
async def on_bot_blocked(ev) -> None:
    """ШЕФ 26.11: заблокировал бота → стираем из базы сразу (Telegram шлёт это событие в момент блока).
    С депами — не стираем, только метка «заблокировал»."""
    if ev.new_chat_member.status != "kicked" or ev.from_user.id in settings.admin_ids:
        return
    from bot.db.database import purge_blocked_lead
    try:
        gone = await purge_blocked_lead(ev.from_user.id)
        logger.info("lead blocked bot tg=%s -> %s", ev.from_user.id, "purged" if gone else "kept (depositor)")
    except Exception as exc:  # noqa: BLE001
        logger.warning("purge on block failed tg=%s: %s", ev.from_user.id, exc)


@router.callback_query(F.data == "trade:start")
async def cb_trade_start(cb: CallbackQuery) -> None:
    await _answer_or_gift(cb)
    if (cb.message.chat.id, cb.from_user.id) not in _kb_hints:
        await _attach_reply_kb(cb.bot, cb.message.chat.id, cb.from_user.id)
    await deliver_entry(cb.bot, cb.message.chat.id, cb.from_user.id,
                        cb.from_user.first_name or t("default_name"),
                        source_message_id=cb.message.message_id)


STAKE_SAFE = ["1", "3", "5"]
STAKE_RISK = ["10", "20"]

def _running_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t("btn_stop_demo"), callback_data="demo:stop", style="danger")]]
    )


def _pair_rows(ranked: list) -> str:
    out = []
    for i, r in enumerate(ranked):
        key = "pair_row_top" if i == 0 else "pair_row"
        out.append(t(key, symbol=r["symbol"], winrate=r["winrate"]))
    return "\n".join(out)


def pairs_kb(ranked: list) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=("🏆 " if i == 0 else "") + r["symbol"],
                                  callback_data=f"demo:pair:{i}")] for i, r in enumerate(ranked)]
    rows.append([InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def stake_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"${a}", callback_data=f"demo:stake:{a}", style="success") for a in STAKE_SAFE],
        [InlineKeyboardButton(text=f"${a} " + t("btn_risk_suffix"), callback_data=f"demo:stake:{a}", style="danger") for a in STAKE_RISK],
        [InlineKeyboardButton(text=t("btn_custom_stake"), callback_data="demo:cust", icon_custom_emoji_id=WRITING)],
        [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])


async def _live_ready(tg_id: int) -> bool:
    """Доступ к реалу открыт? Липкий разлок (депозит с поправкой на комиссию —
    деп $20 после комиссии приходит ~$17.85, см. unlock_live_on_deposit) ИЛИ баланс
    уже дотягивает до $20. Так лида не держит заблокированным из-за комиссии платёжки."""
    if await is_live_unlocked(tg_id):
        return True
    return await _live_balance(tg_id) >= MIN_LIVE_DEPOSIT


async def _live_balance(tg_id: int) -> float:
    """Lead's real Binodex balance (0.0 on any error)."""
    token = await ensure_fresh_token(tg_id)
    if not token:
        return 0.0
    try:
        async with BrokerApi() as api:
            real, _demo = await api.balances(token)
        return real
    except BrokerError:
        return 0.0


async def _live_stake_screen(bot, chat_id: int, tg_id: int) -> None:
    """Stake picker for LIVE: amounts sized from the real balance, recommended
    one marked ⭐, plus «Своя сумма». We recommend — the lead decides."""
    bal = await _live_balance(tg_id)
    safe, risk, rec = stake_buttons(bal)
    lv = level_for(bal)
    # зелёные — безопасные (⭐ рекомендация), красные «РИСК» — крупнее; по 2 в ряд.
    # Чем выше деп, тем больше вариантов (levels.stake_buttons). Любую сумму — «Своя сумма».
    green = [InlineKeyboardButton(text=f"${a:g}" + (" ⭐" if a == rec else ""),
                                  callback_data=f"demo:stake:{a:g}", style="success") for a in safe]
    red = [InlineKeyboardButton(text=f"${a:g} " + t("btn_risk_suffix"),
                                callback_data=f"demo:stake:{a:g}", style="danger") for a in risk]
    rows = [green] + [red[i:i + 2] for i in range(0, len(red), 2)]
    rows += [
        [InlineKeyboardButton(text=t("btn_custom_stake"), callback_data="demo:cust", icon_custom_emoji_id=WRITING)],
        [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ]
    text = t("live_stake_ask", lvl=lv.emoji, name=lv.name, rec=rec)
    await bot.send_message(chat_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


async def _launch(bot, chat_id: int, tg_id: int, base: float, state: FSMContext) -> None:
    if te.is_running(tg_id):
        await bot.send_message(chat_id, t("already_running"), reply_markup=_running_kb())
        return
    data = await state.get_data()
    setup = data.get("demo_setup")
    live = data.get("mode") == "live"
    if not setup:  # setup expired / lost — send the lead back to pair pick
        await bot.send_message(chat_id, t("setup_expired"))
        await _show_pairs(bot, chat_id, tg_id, state)
        return
    # Enforce the live kill-switch AT EXECUTION, not just at entry (fail-closed):
    # a stale mode=live in FSM must never start real trades once the flag is off.
    if live and not settings.live_trading_enabled:
        await state.update_data(mode="demo")
        await bot.send_message(chat_id, t("live_soon"))
        return
    # Fail-closed execution gate for real money (defense-in-depth, поверх kill-switch):
    # разлок даёт ДОСТУП в реал, но для реальной сделки нужны и ДЕНЬГИ на ставку.
    # Баланс читаем ОДИН раз; ошибка API → 0.0 → отказ (не стартуем вслепую).
    real_bal = await _live_balance(tg_id) if live else 0.0
    if not live:
        base = te.DEMO_STAKE  # ДЕМО всегда $5 (ШЕФ 27.11) — любые старые кнопки сумм ведут сюда же
    if live:
        eligible = await is_live_unlocked(tg_id) or real_bal >= MIN_LIVE_DEPOSIT
        if not eligible or real_bal < base:  # нет доступа ИЛИ нечем крыть ставку
            await bot.send_message(chat_id, t("live_need_deposit", mn=MIN_LIVE_DEPOSIT))
            return
    await set_status(tg_id, "active")
    # resolve the lead's chosen strategy + expiration (clamp to what their tier unlocks)
    lead = await get_lead(tg_id)
    strat = strategies.get((lead or {}).get("strategy"))
    if not strategies.is_unlocked(strat, real_bal):
        strat = strategies.get(strategies.DEFAULT_KEY)  # locked (e.g. after withdrawal) → safe default
    # expiration already baked into setup["duration"] (effective exp from _show_pairs)
    # No standalone "stop" message — the ⏹ button now rides under the live cycle.
    if live:
        await set_funnel_step(tg_id, "D2")  # боевая серия стартовала → D1-цепочка гаснет (маркер)
    if not live:
        await set_funnel_step(tg_id, "B5")  # демо-серия стартует (застрял = не досмотрел)
        # сумма выбрана → свежий сигнал по паре (рынок мог сдвинуться, пока лид думал)
        sig = await te.analyse_pair(setup["pair"], int(setup.get("duration") or DEMO_EXPIRY))
        setup = {**setup, "direction": sig["direction"], "reason": sig["reason"]}
        await _signal_card(bot, chat_id, sig)
    await te.start_demo(bot, chat_id, tg_id, setup=setup, base_bet=base, live=live,
                        strategy_key=strat.key)


async def _lead_expiration(tg_id: int) -> int:
    """Effective trade expiration: lead's manual override or the strategy default."""
    lead = await get_lead(tg_id)
    strat = strategies.get((lead or {}).get("strategy"))
    return int((lead or {}).get("expiration") or strat.expiration)


async def _show_pairs(bot, chat_id: int, tg_id: int, state: FSMContext) -> None:
    # fire the "AI reads the market" dynamic INSTANTLY on tap, scan underneath it
    try:
        bubble = await bot.send_message(chat_id, t("ai_reading"))
    except Exception:  # noqa: BLE001
        bubble = None
    # Demo is a fixed showcase on the hidden engine — always the fast 15s. Only
    # LIVE trading honours the lead's strategy / manual expiration override.
    data = await state.get_data()
    exp = await _lead_expiration(tg_id) if data.get("mode") == "live" else DEMO_EXPIRY
    try:
        ranked, scanned = await te.rank_pairs(exp, top=4)
    except BrokerError as exc:
        logger.warning("rank_pairs failed tg=%s: %s", tg_id, exc)
        ranked, scanned = [], 0
    if not ranked:
        if bubble:
            try:
                await bot.delete_message(chat_id, bubble.message_id)
            except Exception:  # noqa: BLE001
                pass
        await bot.send_message(chat_id, t("market_unavailable"))
        return
    await te.ai_scan(bot, chat_id, scanned, bubble)   # finishes the animation + deletes it
    # keep only JSON-safe pair payloads in FSM
    await state.update_data(demo_pairs=[r["pair"] for r in ranked], demo_scanned=scanned,
                            demo_setup=None, demo_exp=exp)
    if data.get("mode") != "live":
        # ДЕМО (ШЕФ 21.11): пару выбирает ИИ сам — лучший сетап (🏆 топ рейтинга);
        # лид только выбирает сумму. Список пар — только в реале.
        await _pick_pair(bot, chat_id, tg_id, state, 0)
        return
    from bot.media import image
    banner = image(ASSETS / "pairs.jpg")
    text = t("pairs", rows=_pair_rows(ranked))
    if banner.exists():
        await bot.send_photo(chat_id, FSInputFile(str(banner)), caption=text, reply_markup=pairs_kb(ranked))
    else:
        await bot.send_message(chat_id, text, reply_markup=pairs_kb(ranked))


async def _ensure_session(message: Message, tg_id: int, state: FSMContext) -> bool:
    """Gate actions that need a live Binodex token: auto-refresh when near
    expiry, and route to re-login only when the session is truly dead."""
    if await ensure_fresh_token(tg_id):
        return True
    await to_reg_app(message.bot, message.chat.id, tg_id, state)
    return False




async def _ensure_mints_core(bot, chat_id: int, tg_id: int,
                             source_message_id: int | None = None) -> bool:
    """Gate before any trading flow: нет минтов — нет сделок (ШЕФ)."""
    if await get_tokens(tg_id) >= 1:
        return True
    await set_stuck(tg_id, "mints0")  # упёрся в «нет Минтов» → пуш-цепочка на пополнение (ШЕФ 24.11)
    kb =InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_topup_mints"), callback_data="real:start",
                              style="success", icon_custom_emoji_id=ZAP_TOPUP)],
        [_wheel_btn()],
        [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                              icon_custom_emoji_id=BACK_ARROW)],
    ])
    await show_screen(bot, chat_id, tg_id,
                      t("no_mints"), kb,
                      source_message_id=source_message_id, photo="home")
    return False


async def _ensure_mints(cb: CallbackQuery) -> bool:
    return await _ensure_mints_core(cb.bot, cb.message.chat.id, cb.from_user.id,
                                    cb.message.message_id)


@router.callback_query(F.data.in_({"demo:start", "demo:campaign"}))
async def cb_demo_start(cb: CallbackQuery, state: FSMContext) -> None:
    # Единый источник режима — lead.mode. Лид на РЕАЛЕ (разлочен) жмёт старую/общую кнопку
    # «ещё раз» с demo:start → ведём в реал, а не бросаем в демо.
    _lead = await get_lead(cb.from_user.id)
    if cb.data != "demo:campaign" and (_lead or {}).get("mode") == "real" and await _live_ready(cb.from_user.id):
        await cb_live_start(cb, state)
        return
    await _answer_or_gift(cb)
    await _calib_activity(cb.from_user.id)
    if te.is_running(cb.from_user.id):
        await cb.message.answer(t("already_running"), reply_markup=_running_kb())
        return
    if not await _ensure_session(cb.message, cb.from_user.id, state):
        return
    if not await _ensure_mints(cb):
        return
    await state.update_data(mode="demo")
    await set_funnel_step(cb.from_user.id, "B2", first_name=cb.from_user.first_name)  # запустил скан
    await _show_pairs(cb.bot, cb.message.chat.id, cb.from_user.id, state)


@router.callback_query(F.data == "live:start")
async def cb_live_start(cb: CallbackQuery, state: FSMContext) -> None:
    await _answer_or_gift(cb)
    if te.is_running(cb.from_user.id):
        await cb.message.answer(t("already_running"), reply_markup=_running_kb())
        return
    if not settings.live_trading_enabled:  # safety flag — real money off until ШЕФ enables
        await _sub(cb, t("live_soon"))
        return
    if not await _ensure_session(cb.message, cb.from_user.id, state):
        return
    if not await _ensure_mints(cb):
        return
    if not await _live_ready(cb.from_user.id):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=t("btn_topup"), callback_data="real:start",
                                  style="success", icon_custom_emoji_id=MONEY)],
            [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                                  icon_custom_emoji_id=BACK_ARROW)],
        ])
        await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id,
                          t("live_need_deposit", mn=MIN_LIVE_DEPOSIT), kb,
                          source_message_id=cb.message.message_id, photo="home")
        return
    await state.update_data(mode="live")
    await _show_pairs(cb.bot, cb.message.chat.id, cb.from_user.id, state)


@router.callback_query(F.data.startswith("demo:pair:"))
async def cb_demo_pair(cb: CallbackQuery, state: FSMContext) -> None:
    """РЕАЛ: лид выбрал пару из найденных ИИ (в демо пару берёт сам ИИ — см. _show_pairs)."""
    await cb.answer()
    await _pick_pair(cb.bot, cb.message.chat.id, cb.from_user.id, state,
                     int(cb.data.split(":")[2]), first_name=cb.from_user.first_name)


async def _pick_pair(bot, chat_id: int, tg_id: int, state: FSMContext, idx: int,
                     first_name: str | None = None) -> None:
    """Пара зафиксирована → ИИ читает её (анимация «найден сетап») → сразу выбор суммы.
    Окна выбора направления НЕТ (ШЕФ 21.11): куда торговать, решает рынок — движок
    перечитывает его перед каждой сделкой."""
    data = await state.get_data()
    pairs = data.get("demo_pairs") or []
    if idx >= len(pairs):
        await _show_pairs(bot, chat_id, tg_id, state)
        return
    pair = pairs[idx]
    exp = int(data.get("demo_exp") or DEMO_EXPIRY)
    sig = await te.analyse_pair(pair, exp)
    setup = {"pair": pair, "direction": sig["direction"], "payout": sig["payout"],
             "reason": sig["reason"], "duration": exp}
    await state.update_data(demo_setup=setup)
    live = data.get("mode") == "live"
    if not live:
        await set_funnel_step(tg_id, "B3", first_name=first_name)  # сетап найден
    # pair lock-in animation («Анализирую …» → НАЙДЕН ЛУЧШИЙ СИГНАЛ), then vanishes
    await te.ai_prep(bot, chat_id, te.pretty_symbol(pair), sig)
    if live:  # balance-sized stake picker with a ⭐recommendation
        await _live_stake_screen(bot, chat_id, tg_id)
        return
    # ДЕМО (ШЕФ 27.11): выбора суммы нет — сразу старт на $5
    await set_funnel_step(tg_id, "B4", first_name=first_name)
    await _launch(bot, chat_id, tg_id, te.DEMO_STAKE, state)


async def _signal_card(bot, chat_id: int, sig: dict) -> None:
    """ДЕМО: после выбора суммы — карточка сигнала (🔥 эффект), без кнопок: бот стартует сам."""
    bull = sig["bull"]
    from bot.media import image
    banner = image(ASSETS / ("signal_bull.jpg" if bull else "signal_bear.jpg"))
    text = t("sig_bull" if bull else "sig_bear", reason=sig["reason"])
    for effect in (te.FX_FIRE, None):  # effect unsupported on the client → plain
        try:
            if banner.exists():
                await bot.send_photo(chat_id, FSInputFile(str(banner)), caption=text,
                                     message_effect_id=effect)
            else:
                await bot.send_message(chat_id, text, message_effect_id=effect)
            return
        except TelegramBadRequest:
            continue


@router.callback_query(F.data.startswith("demo:dir:"))
async def cb_demo_dir(cb: CallbackQuery, state: FSMContext) -> None:
    """Легаси: кнопки ПОКУПКА/ПРОДАЖА из старых сообщений в истории чата. Направление
    больше не выбирается — ведём на сумму (или заново на поиск, если сетап протух)."""
    await cb.answer()
    data = await state.get_data()
    if not data.get("demo_setup"):
        await _show_pairs(cb.bot, cb.message.chat.id, cb.from_user.id, state)
        return
    if data.get("mode") == "live":
        await _live_stake_screen(cb.bot, cb.message.chat.id, cb.from_user.id)
        return
    await _launch(cb.bot, cb.message.chat.id, cb.from_user.id, te.DEMO_STAKE, state)


@router.callback_query(F.data.startswith("demo:stake:"))
async def cb_demo_stake(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    amount = float(cb.data.split(":")[2])
    await _launch(cb.bot, cb.message.chat.id, cb.from_user.id, amount, state)


@router.callback_query(F.data == "demo:cust")
async def cb_demo_cust(cb: CallbackQuery, state: FSMContext) -> None:
    # ДЕМО (ШЕФ 27.11): своей суммы нет — старые кнопки «Своя сумма / Изменить сумму»
    # (пуши, «мало демо») ведут на обычный старт демо ($5). Реал — как было.
    if (await state.get_data()).get("mode") != "live":
        await cb_demo_start(cb, state)
        return
    await cb.answer()
    await state.set_state(Reg.bet)
    await set_stuck(cb.from_user.id, "stake")  # замолчит на вводе суммы → пуш по теме
    await cb.message.answer(t("custom_bet_ask"))


_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_NUM_RE = re.compile(r"\d+(?:[.,]\d+)?")


def parse_amount(text: str) -> float | None:
    """«10», «10$», «$ 10», «10 usd», «10,5», «1 000», «1,000» → число. Нет цифр → None.
    Лиды пишут сумму как привыкли — раньше всё кроме голого числа отбивалось (tg 9095977908)."""
    s = re.sub(r"(?<=\d)[\s  '](?=\d{3}\b)", "", text.strip())  # 1 000 → 1000
    m = re.search(r"\d[\d.,]*", s)
    if not m:
        return None
    tok = m.group(0).rstrip(".,")
    if _THOUSANDS_RE.match(tok):
        tok = tok.replace(",", "")
    num = _NUM_RE.match(tok.replace(",", "."))
    try:
        return float(num.group(0).replace(",", ".")) if num else None
    except ValueError:
        return None


@router.message(Reg.bet, F.text)
async def on_custom_bet(message: Message, state: FSMContext) -> None:
    amount = parse_amount(message.text)
    if amount is None:
        await message.answer(t("custom_bet_nan"), reply_markup=stake_kb())
        return
    if amount < 1:
        await message.answer(t("custom_bet_range"), reply_markup=stake_kb())
        return
    await state.set_state(None)
    data = await state.get_data()
    if data.get("mode") != "live":  # демо — всегда $5 (ШЕФ 27.11), ввод суммы не нужен
        await _launch(message.bot, message.chat.id, message.from_user.id, te.DEMO_STAKE, state)
        return
    if amount > BIG_DEMO_BET and data.get("mode") != "live":
        # ШЕФ 23.11: крупная демо-сумма → предупреждение + выбор лида (не запрет).
        # Реал не трогаем: там сумму режет гейт баланса в _launch.
        await state.update_data(pending_bet=amount)
        await message.answer(t("bet_risk_warn", amount=_fmt_amt(amount)), reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text=t("btn_bet_accept"), callback_data="demo:bigok", style="danger")],
                [InlineKeyboardButton(text=t("btn_bet_change"), callback_data="demo:cust", style="success")],
            ]))
        return
    await _launch(message.bot, message.chat.id, message.from_user.id, amount, state)


BIG_DEMO_BET = 1000  # $: выше — предупреждение о риске слить демо-счёт


def _fmt_amt(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".")


@router.callback_query(F.data == "demo:bigok")
async def cb_demo_bigok(cb: CallbackQuery, state: FSMContext) -> None:
    """Лид принял риск крупной демо-суммы → запускаем ровно на ней."""
    await cb.answer()
    amount = (await state.get_data()).get("pending_bet")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)  # одна сумма — один запуск
    except TelegramBadRequest:
        pass
    if not amount:
        await cb.message.answer(t("custom_bet_ask"))
        await state.set_state(Reg.bet)
        return
    await state.update_data(pending_bet=None)
    await _launch(cb.bot, cb.message.chat.id, cb.from_user.id, float(amount), state)


@router.callback_query(F.data == "demo:stop")
async def cb_demo_stop(cb: CallbackQuery) -> None:
    # Стоп срабатывает после текущей сделки → лид не видел реакции и долбил кнопку
    # 4-7 раз (tg 9095977908). Теперь кнопка сразу меняется на «⏳ …», повтор = тост.
    # ШЕФ 25.11: цикл не рвём посреди догона — окно «дождись закрытия цикла».
    if te.stop_demo(cb.from_user.id):
        await cb.answer(t("demo_stop_wait"), show_alert=True)
        try:
            await cb.message.edit_reply_markup(reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=f"⏳ {t('demo_stopping')}", callback_data="demo:stopping")]]))
        except TelegramBadRequest:
            pass
        return
    # серия уже не идёт (кончилась / рестарт) — убрать мёртвую кнопку, без спама сообщениями
    await cb.answer(t("demo_not_running"), show_alert=False)
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


@router.callback_query(F.data == "demo:stopping")
async def cb_demo_stopping(cb: CallbackQuery) -> None:
    await cb.answer(t("demo_stop_wait"), show_alert=True)


async def _sub(cb: CallbackQuery, text: str) -> None:
    """Render a home sub-screen inside the root message (one post, edit in place)."""
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id, text,
                      _back_home_kb(), source_message_id=cb.message.message_id, photo="home")


@router.callback_query(F.data.startswith("wheel:"))
async def cb_wheel_legacy(cb: CallbackQuery) -> None:
    """Старые callback-кнопки колеса (уже разосланные экраны) → кнопка мини-апки."""
    await _answer_or_gift(cb)
    await cb.message.answer(t("wheel_open_hint"), reply_markup=InlineKeyboardMarkup(
        inline_keyboard=[[_wheel_btn()]]))


@router.callback_query(F.data == "demo:tokens")
async def cb_demo_tokens(cb: CallbackQuery) -> None:
    await _answer_or_gift(cb)
    await _show_tokens(cb.bot, cb.message.chat.id, cb.from_user.id, cb.message.message_id)


async def _show_tokens(bot, chat_id: int, tg_id: int, source_message_id: int | None = None) -> None:
    lead = await get_lead(tg_id)
    tokens = int((lead or {}).get("tokens", 0) or 0)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_topup_mint"), callback_data="real:start",
                              style="success", icon_custom_emoji_id=MINT_EMOJI)],
        [_wheel_btn()],  # Колесо Фортуны — бесплатные Минты раз в 8ч
        [InlineKeyboardButton(text=t("btn_back"), callback_data="trade:start",
                              icon_custom_emoji_id=BACK_ARROW)],
    ])
    await show_screen(bot, chat_id, tg_id,
                      t("tokens_info", tokens=tokens, usd=f"{tokens * MINT_PRICE_USD:.2f}",
                        welcome=WELCOME_MINTS), kb,
                      source_message_id=source_message_id, photo="home")


def _levels_text(real: float) -> str:
    """Уровни as a monospace boxed table inside <pre> (Telegram «цитата» style).
    Current tier marked with ►. Strategy + Минты шапкой/легендой под таблицей."""
    from bot.services import levels as L
    from bot.services import strategies as S
    cur = L.level_for(real) if real >= L.LIVE_UNLOCK_DETECT_USD else None

    cards = []
    for lv in L.LEVELS:
        strat = ", ".join(s.name for s in S.STRATEGIES if s.unlock == lv.min_deposit)
        here = t("levels_here") if cur and lv.name == cur.name else ""
        cards.append(t(
            "levels_card", emoji=lv.emoji, name=lv.name, min_deposit=lv.min_deposit,
            here=here, max_steps=lv.max_steps, multiplier=lv.multiplier,
            # рек. ставка на мин. депе уровня, % (считается от худшего случая серии)
            rec_stake_pct=round(L.recommended_stake(lv.min_deposit) / lv.min_deposit * 100, 1),
            mints=f"{L.mints_for(lv.min_deposit):,}", strat=strat,
        ))

    if cur:
        nxt = next((lv for lv in L.LEVELS if lv.min_deposit > real), None)
        status = t("levels_status_cur", emoji=cur.emoji, name=cur.name) + (
            t("levels_status_next", emoji=nxt.emoji, name=nxt.name,
              left=f"{nxt.min_deposit - real:,.0f}") if nxt else t("levels_status_max"))
    else:
        status = t("levels_status_none", mn=L.MIN_LIVE_DEPOSIT)

    return t("levels_title") + "\n".join(cards) + t("levels_footer", status=status)


@router.callback_query(F.data == "demo:levels")
async def cb_demo_levels(cb: CallbackQuery) -> None:
    await _answer_or_gift(cb)
    await _show_levels(cb.bot, cb.message.chat.id, cb.from_user.id, cb.message.message_id)


async def _show_levels(bot, chat_id: int, tg_id: int, source_message_id: int | None = None) -> None:
    real = await _live_balance(tg_id)
    await show_screen(bot, chat_id, tg_id,
                      _levels_text(real), _back_home_kb(),
                      source_message_id=source_message_id, photo="levels")


def _sess_line(cnt: int, pf: float) -> str:
    sign = "+" if pf >= 0 else "-"
    return t("sess_line", cnt=cnt, sign=sign, pf=f"{abs(pf):,.2f}")


async def _account_sessions(token: str | None) -> dict[str, tuple[int, float]]:
    """Closed-trade count + net profit per account (is_demo false/true) from broker."""
    sess = {"false": (0, 0.0), "true": (0, 0.0)}
    if not token:
        return sess
    try:
        async with BrokerApi() as api:
            for flag in ("false", "true"):
                try:
                    d = await api.trades(token, status="closed", is_demo=flag, limit=100)
                    rows = d.get("trades", d if isinstance(d, list) else [])
                    sess[flag] = (len(rows), sum(float(r.get("profit", 0) or 0) for r in rows))
                except BrokerError:
                    pass
    except BrokerError:
        pass
    return sess


def _account_text(lead: dict, mode: str, real: float, demo: float,
                  sess: dict[str, tuple[int, float]]) -> str:
    email = (lead or {}).get("email", "—")
    uid = (lead or {}).get("binodex_user_id", "—")
    tokens = (lead or {}).get("tokens", 0)
    if mode == "real":
        head = t("account_mode_real", level=_level_label(real))
        bal = t("account_bal_real", real=f"{real:,.2f}", demo=f"{demo:,.2f}",
                sess_real=_sess_line(*sess["false"]), sess_demo=_sess_line(*sess["true"]))
    else:
        head = t("account_mode_demo")
        bal = t("account_bal_demo", real=f"{real:,.2f}", demo=f"{demo:,.2f}")
    return head + t("account_body", email=email, uid=uid, bal=bal,
                    tokens=tokens, manager=_manager())


def cabinet_url(lang: str | None = None) -> str:
    """Кабинет MINT (мини-апп): профиль, балансы, пополнение/вывод, поддержка через Broker API."""
    return f"{settings.webapp_base.rstrip('/')}/cabinet?lang={lang or get_current_lang()}"


def cabinet_mode_button(mode: str, lang: str | None = None) -> InlineKeyboardButton:
    from bot.editor.product_story import MODES, mode_label

    if mode not in MODES:
        raise ValueError("Unknown cabinet mode")
    language = lang or get_current_lang()
    label = mode_label(mode, language)
    return InlineKeyboardButton(text=label, style="success", web_app=WebAppInfo(
        url=f"{cabinet_url(language)}&tab=trade&mode={mode}",
    ))


def campaign_action_button(action: str, lang: str | None = None) -> InlineKeyboardButton:
    if action == "withdraw":
        return InlineKeyboardButton(text=t("btn_withdraw", lang=lang), callback_data="real:withdraw",
                                    icon_custom_emoji_id=MONEY_WINGS)
    if action == "autotrade":
        from bot.services.channel_copy import button

        return InlineKeyboardButton(text=button("demo", lang or get_current_lang()),
                                    callback_data="demo:campaign", style="success")
    return cabinet_mode_button(action, lang)


def sections_app_url(lang: str | None = None) -> str:
    """Fallback to «Платформа»: Binodex in Telegram's browser plus direct section links."""
    return f"{settings.webapp_base.rstrip('/')}/reg-app?lang={lang or get_current_lang()}&m=1&entry=sections"


def _account_kb() -> InlineKeyboardMarkup:
    cabinet = ([[InlineKeyboardButton(text=t("btn_cabinet"), web_app=WebAppInfo(url=cabinet_url()))],
                [InlineKeyboardButton(text=t("btn_plat_sections"), web_app=WebAppInfo(url=sections_app_url()))]]
               if settings.webapp_base else [])
    return InlineKeyboardMarkup(inline_keyboard=cabinet + [
        [InlineKeyboardButton(text=t("btn_topup"), callback_data="real:start", icon_custom_emoji_id=MONEY)],
        [InlineKeyboardButton(text=t("btn_withdraw"), callback_data="real:withdraw", icon_custom_emoji_id=MONEY_WINGS),
         InlineKeyboardButton(text=t("btn_settings"), callback_data="demo:settings", style="danger")],
        [InlineKeyboardButton(text=t("btn_relogin"), callback_data="acc:relogin", icon_custom_emoji_id=REFRESH),
         InlineKeyboardButton(text=t("btn_toggle_mode"), callback_data="acc:togglemode", style="success",
                              icon_custom_emoji_id=GAME)],
        [InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start", icon_custom_emoji_id=HOUSE)],
    ])


async def _render_account_core(bot, chat_id: int, tg_id: int,
                               source_message_id: int | None = None) -> None:
    lead = await get_lead(tg_id)
    mode = (lead or {}).get("mode", "demo")
    real = demo = 0.0
    token = await ensure_fresh_token(tg_id)
    if token:
        try:
            async with BrokerApi() as api:
                real, demo = await api.balances(token)
        except BrokerError:
            pass
    sess = await _account_sessions(token) if mode == "real" else {"false": (0, 0.0), "true": (0, 0.0)}
    await show_screen(bot, chat_id, tg_id,
                      _account_text(lead, mode, real, demo, sess), _account_kb(),
                      source_message_id=source_message_id, photo="account")


async def _render_account(cb: CallbackQuery) -> None:
    await _render_account_core(cb.bot, cb.message.chat.id, cb.from_user.id,
                               cb.message.message_id)


@router.callback_query(F.data == "demo:account")
async def cb_demo_account(cb: CallbackQuery) -> None:
    await _answer_or_gift(cb)
    await _render_account(cb)


@router.callback_query(F.data == "acc:togglemode")
async def cb_toggle_mode(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    # Реал не разлочен (нет депозита с учётом комиссии и баланс < $20) → не «переключаем»
    # в пустой реал, а ведём на прогрев + депозит. Разлочен → обычный свитч ДЕМО↔РЕАЛ.
    lead = await get_lead(cb.from_user.id)
    cur_mode = (lead or {}).get("mode", "demo")
    if not await _live_ready(cb.from_user.id):
        if cur_mode == "real":
            # залип в РЕАЛ без разлока (сброс/вывод) — выход в демо обязан работать, не прогрев
            await set_mode(cb.from_user.id, "demo")
            await _render_account(cb)
            await _attach_reply_kb(cb.bot, cb.message.chat.id, cb.from_user.id)
            return
        await _open_warmup(cb, state)
        return
    new_mode = "real" if cur_mode == "demo" else "demo"
    await set_mode(cb.from_user.id, new_mode)
    await _render_account(cb)
    # обновить launch-кнопку reply-клавы под новый режим (ДЕМО ↔ РЕАЛ)
    await _attach_reply_kb(cb.bot, cb.message.chat.id, cb.from_user.id)


@router.callback_query(F.data == "acc:relogin")
async def cb_relogin(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await to_reg_app(cb.bot, cb.message.chat.id, cb.from_user.id, state)


# ───────────────────────── AUTOTRADE SETTINGS ────────────────────────

def _level_label(real: float) -> str:
    """Honest level label — matches the Уровни screen: демо пока деп < активации."""
    if real < LIVE_UNLOCK_DETECT_USD:  # учёт комиссии: $20-деп доходит ~$17.85
        return t("level_label_demo", mn=MIN_LIVE_DEPOSIT)
    lv = level_for(real)
    return f"{lv.emoji} {lv.name}"


def _settings_text(lead: dict, real: float) -> str:
    """Settings hub overview: current strategy + expiration + language + level."""
    s = strategies.get((lead or {}).get("strategy"))
    exp = (lead or {}).get("expiration") or s.expiration
    lang_label = LANG_LABELS.get((lead or {}).get("lang", "en"), LANG_LABELS["en"])
    unlocked = sum(1 for st in strategies.STRATEGIES if strategies.is_unlocked(st, real))
    return t("settings_text", strat=s.name, emoji=s.emoji, exp=exp, lang_label=lang_label,
             level=_level_label(real), unlocked=unlocked, total=len(strategies.STRATEGIES))


def _settings_kb(lead: dict, real: float) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=t("btn_strategy"),
                              callback_data="set:strat", icon_custom_emoji_id=ROBOT, style="success")],
        [InlineKeyboardButton(text=t("btn_expiration"),
                              callback_data="set:exp", icon_custom_emoji_id=HOURGLASS)],
        [InlineKeyboardButton(text=t("btn_language"),
                              callback_data="set:lang", icon_custom_emoji_id=GLOBE)],
        [InlineKeyboardButton(text=t("btn_back"),
                              callback_data="demo:account", icon_custom_emoji_id=BACK_ARROW)],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _strat_text(lead: dict, real: float) -> str:
    """Strategy sub-screen: details of the current pick + how the list is marked."""
    s = strategies.get((lead or {}).get("strategy"))
    unlocked = sum(1 for st in strategies.STRATEGIES if strategies.is_unlocked(st, real))
    return t("strat_text", strat=s.name, emoji=s.emoji, desc=t(f"strat_desc_{s.key}"),
             progression=s.progression, max_steps=s.max_steps, max_cycles=s.max_cycles,
             level=_level_label(real), unlocked=unlocked, total=len(strategies.STRATEGIES))


def _strat_kb(lead: dict, real: float) -> InlineKeyboardMarkup:
    cur = (lead or {}).get("strategy", strategies.DEFAULT_KEY)
    rows = []
    for s in strategies.STRATEGIES:
        if strategies.is_unlocked(s, real):
            if s.key == cur:  # selected = blue + ✓ marker (so it reads even without colour)
                rows.append([InlineKeyboardButton(text=f"✓ {s.name} {s.emoji}",
                                                  callback_data=f"strat:{s.key}", style="primary")])
            else:
                rows.append([InlineKeyboardButton(text=f"{s.name} {s.emoji}",
                                                  callback_data=f"strat:{s.key}", style="success")])
        else:
            rows.append([InlineKeyboardButton(text=f"🔒 {s.name} {s.emoji}",
                                              callback_data=f"lock:{s.key}")])
    rows.append(_back_settings())
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_settings(cb: CallbackQuery) -> None:
    lead = await get_lead(cb.from_user.id)
    real = await _live_balance(cb.from_user.id)
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id,
                      _settings_text(lead or {}, real), _settings_kb(lead or {}, real),
                      source_message_id=cb.message.message_id, photo="settings")


def _lock_alert(key: str) -> str:
    s = strategies.get(key)
    lv = level_for(s.unlock)
    return t("lock_alert", strat=s.name, lvl_emoji=lv.emoji, lvl_name=lv.name, unlock=s.unlock)


@router.callback_query(F.data == "demo:settings")
async def cb_settings(cb: CallbackQuery) -> None:
    await cb.answer()
    await _render_settings(cb)


async def _render_strat(cb: CallbackQuery) -> None:
    lead = await get_lead(cb.from_user.id)
    real = await _live_balance(cb.from_user.id)
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id,
                      _strat_text(lead or {}, real), _strat_kb(lead or {}, real),
                      source_message_id=cb.message.message_id, photo="settings")


@router.callback_query(F.data == "set:strat")
async def cb_strat_screen(cb: CallbackQuery) -> None:
    await cb.answer()
    await _render_strat(cb)


@router.callback_query(F.data.startswith("strat:"))
async def cb_set_strategy(cb: CallbackQuery) -> None:
    key = cb.data.split(":", 1)[1]
    s = strategies.get(key)
    real = await _live_balance(cb.from_user.id)
    if not strategies.is_unlocked(s, real):  # guard: never set a locked one
        await cb.answer(_lock_alert(key), show_alert=True)
        return
    await cb.answer(t("strat_chosen"))
    await set_pref(cb.from_user.id, "strategy", key)
    await _render_strat(cb)  # stay on the list so the new blue pick is visible


@router.callback_query(F.data.startswith("lock:"))
async def cb_locked_strategy(cb: CallbackQuery) -> None:
    await cb.answer(_lock_alert(cb.data.split(":", 1)[1]), show_alert=True)


def _back_settings() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton(text=t("btn_back"), callback_data="demo:settings", icon_custom_emoji_id=BACK_ARROW)]


def _exp_kb(cur: int | None) -> InlineKeyboardMarkup:
    # selected = green (success) + ✓; others plain so the pick always stands out
    rows = []
    for e in strategies.EXPIRATIONS:
        if cur == e:
            rows.append([InlineKeyboardButton(text=t("exp_btn_sel", e=e),
                                              callback_data=f"set:exp:{e}", style="success")])
        else:
            rows.append([InlineKeyboardButton(text=t("exp_btn", e=e), callback_data=f"set:exp:{e}")])
    rows.append(_back_settings())
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_exp(cb: CallbackQuery) -> None:
    lead = await get_lead(cb.from_user.id)
    cur = (lead or {}).get("expiration") or strategies.get((lead or {}).get("strategy")).expiration
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id,
                      t("exp_text"),
                      _exp_kb(cur), source_message_id=cb.message.message_id, photo="settings")


@router.callback_query(F.data == "set:exp")
async def cb_exp_screen(cb: CallbackQuery) -> None:
    await cb.answer()
    await _render_exp(cb)


@router.callback_query(F.data.startswith("set:exp:"))
async def cb_set_exp(cb: CallbackQuery) -> None:
    try:
        val = int(cb.data.rsplit(":", 1)[1])
    except ValueError:
        await cb.answer(t("exp_invalid"))
        return
    if val not in strategies.EXPIRATIONS:  # only the offered options may be persisted
        await cb.answer(t("exp_unavailable"))
        return
    await cb.answer(t("exp_updated"))
    await set_pref(cb.from_user.id, "expiration", val)
    await _render_exp(cb)  # stay so the new green pick is visible


def _lang_kb(cur: str) -> InlineKeyboardMarkup:
    # показываем только локали с готовым переводом (available_langs), подпись — LANG_LABELS
    rows = []
    for code in available_langs():
        label = LANG_LABELS.get(code, code)
        if cur == code:
            rows.append([InlineKeyboardButton(text=f"✓ {label}",
                                              callback_data=f"set:lang:{code}", style="success")])
        else:
            rows.append([InlineKeyboardButton(text=label, callback_data=f"set:lang:{code}")])
    rows.append(_back_settings())
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "set:lang")
async def cb_lang_screen(cb: CallbackQuery) -> None:
    await cb.answer()
    lead = await get_lead(cb.from_user.id)
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id, t("lang_text"),
                      _lang_kb((lead or {}).get("lang", "en")),
                      source_message_id=cb.message.message_id, photo="settings")


@router.callback_query(F.data.startswith("set:lang:"))
async def cb_set_lang(cb: CallbackQuery) -> None:
    code = cb.data.rsplit(":", 1)[1]
    if code not in available_langs():  # only ready locales
        await cb.answer(t("lang_unavailable"))
        return
    await set_pref(cb.from_user.id, "lang", code)
    await set_pref(cb.from_user.id, "lang_locked", 1)
    set_current_lang(code)  # применить к текущему рендеру сразу (не ждать след. апдейта)
    await cb.answer(t("lang_updated"))
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id, t("lang_text"),
                      _lang_kb(code), source_message_id=cb.message.message_id, photo="settings")
    # переложить reply-клаву на новый язык
    await _attach_reply_kb(cb.bot, cb.message.chat.id, cb.from_user.id)


@router.callback_query(F.data == "demo:faq")
async def cb_demo_faq(cb: CallbackQuery) -> None:
    await cb.answer()
    mgr_url = tracked("mgr")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_write_manager"), url=mgr_url,
                              icon_custom_emoji_id=WRITING)],
        [InlineKeyboardButton(text=t("btn_back"), callback_data="trade:start",
                              icon_custom_emoji_id=BACK_ARROW)],
    ])
    # FAQ_TEXT >1024 → нельзя как подпись к фото (лимит caption). Шлём текстом (лимит 4096).
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id,
                      t("faq", manager=_manager()), kb,
                      source_message_id=cb.message.message_id)


def _invite_link(tg_id: int) -> str:
    base = (settings.bot_public_url).rstrip("/")
    return f"{base}?start=ref_{tg_id}"


@router.callback_query(F.data == "demo:invite")
async def cb_demo_invite(cb: CallbackQuery) -> None:
    await cb.answer()
    await _show_invite(cb.bot, cb.message.chat.id, cb.from_user.id, cb.message.message_id)


async def _show_invite(bot, chat_id: int, tg_id: int, source_message_id: int | None = None) -> None:
    invited, joined = await referral_stats(tg_id)
    pending = max(0, invited - joined)
    earned = joined * REFERRAL_FLAT_MINTS
    link = _invite_link(tg_id)
    share_url = (f"https://t.me/share/url?url={quote(link, safe='')}"
                 f"&text={quote(t('share', link=link, welcome=WELCOME_MINTS), safe='')}")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t("btn_share"), url=share_url,
                              icon_custom_emoji_id=INCOMING_ENVELOPE)],
        [InlineKeyboardButton(text=t("btn_copylink"), callback_data="demo:copylink",
                              icon_custom_emoji_id=COPY_LINK)],
        [InlineKeyboardButton(text=t("btn_back"), callback_data="trade:start",
                              icon_custom_emoji_id=BACK_ARROW)],
    ])
    await show_screen(bot, chat_id, tg_id,
                      t("invite", link=link, invited=invited, joined=joined,
                        pending=pending, earned=earned), kb,
                      source_message_id=source_message_id, photo="refer")


@router.callback_query(F.data == "demo:copylink")
async def cb_demo_copylink(cb: CallbackQuery) -> None:
    await cb.answer(t("copylink_hint"))
    await cb.message.answer(f"<code>{_invite_link(cb.from_user.id)}</code>")


@router.callback_query(F.data == "demo:share")
async def cb_demo_share(cb: CallbackQuery) -> None:
    await cb.answer()
    await cb.message.answer(t("share", link=_invite_link(cb.from_user.id), welcome=WELCOME_MINTS))


def _pay_base() -> str:
    """https://mint.nfsspace.com — the host registered for the deposit widget."""
    p = urlparse(settings.oauth_redirect_uri)
    return f"{p.scheme}://{p.netloc}"


async def _open_pay_core(bot, chat_id: int, tg_id: int, state: FSMContext, mode: str,
                         source_message_id: int | None = None) -> None:
    """Deposit/withdraw: open the Binodex widget as a Telegram WebApp.

    state is purpose-bound to the mode; withdraw additionally requires Telegram
    initData auth on the backend (money-out can't ride a bare URL state)."""
    # need a live Binodex session to open the widget
    if not await ensure_fresh_token(tg_id):
        await to_reg_app(bot, chat_id, tg_id, state)
        return
    tok = await create_oauth_state(tg_id, mode)  # purpose-bound (deposit|withdraw)
    pay_url = f"{_pay_base()}/pay?state={tok}&mode={mode}"
    platform_url = with_ref(settings.partner_ref_url or settings.broker_platform_url)
    if mode == "deposit":
        await _enter_c2(tg_id)
        here, there, text, ico = (t("btn_pay_dep_here"), t("btn_pay_dep_there"),
                                  t("real_deposit"), MONEY)
    else:
        here, there, text, ico = (t("btn_pay_wd_here"), t("btn_pay_wd_there"),
                                  t("real_withdraw"), MONEY_WINGS)
    here_btn = [InlineKeyboardButton(text=here, web_app=WebAppInfo(url=pay_url),
                                     style="success", icon_custom_emoji_id=ico)]
    rows = []
    if platform_url:
        # через свой редирект: url-кнопки Telegram боту не репортит, а клик должен попасть в трекер
        out_url = f"{_pay_base()}/out/platform?s={tok}&mode={mode}"
        there_btn = [InlineKeyboardButton(text=there, url=out_url, icon_custom_emoji_id=GLOBE,
                                          style="success")]
        # ШЕФ 24.11: депозит и вывод — «на платформе» первой (зелёная), «здесь» второй
        rows = [there_btn, here_btn]
    else:
        rows = [here_btn]
    if mode == "deposit":
        # ШЕФ 23.11: менеджер при оплате — ВСЕГДА (у NG/KE/UZ и др. нет местной оплаты в форме).
        # ШЕФ 04.12: кнопка вела на самого бота (менеджер не задан → запасной bot_public_url).
        # Ссылка задаётся в «Администрирование → Ссылки»; пока не задана — кнопку не показываем.
        from bot.services.bot_links import manager_url
        mgr_url = manager_url()
        if mgr_url:
            rows.append([InlineKeyboardButton(text=t("btn_pay_help"), url=mgr_url,
                                              style="primary", icon_custom_emoji_id=WRITING)])
            text = f"{text}\n\n{t('pay_help_line')}"
    rows.append([InlineKeyboardButton(text=t("btn_home"), callback_data="trade:start",
                                      icon_custom_emoji_id=BACK_ARROW)])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
    await show_screen(bot, chat_id, tg_id, text,
                      kb, source_message_id=source_message_id,
                      photo="deposit" if mode == "deposit" else "home")


async def _enter_c2(tg_id: int) -> None:
    """Лид увидел экран оплаты → шаг C2: стартует цепочка «нажал депозит — не задепал»
    (+10м/+1ч/+4ч), старая тема (B6/калибровка/зависание) гаснет. Задепал → прогрев молчит.
    Пока C2 не утверждён и не переведён (нет в LIVE_STEPS) — ничего не меняем."""
    from bot.services import warm_push_texts as wtx
    if "C2" not in wtx.LIVE_STEPS:
        return
    from bot.db.database import cancel_calibration, clear_stuck, is_live_unlocked
    try:
        if await is_live_unlocked(tg_id):
            return
        await set_funnel_step(tg_id, "C2")
        await cancel_calibration(tg_id)
        await clear_stuck(tg_id)
    except Exception as exc:  # noqa: BLE001 — трекинг шага не ломает экран оплаты
        logger.warning("enter C2 failed tg=%s: %s", tg_id, exc)


async def _open_pay(cb: CallbackQuery, state: FSMContext, mode: str) -> None:
    await _open_pay_core(cb.bot, cb.message.chat.id, cb.from_user.id, state, mode,
                         cb.message.message_id)


def _warmup_text() -> str:
    """Прогрев лида без реала на первый депозит. Уровни — в рамке (blockquote),
    минты считаются из L.LEVELS (деп × 10), монета Минт всегда с E_MINT."""
    from bot.services import levels as L
    rows = "\n".join(
        t("warmup_row", emoji=lv.emoji, name=lv.name,
          min_deposit=f"{lv.min_deposit:,.0f}", mints=f"{L.mints_for(lv.min_deposit):,}")
        for lv in L.LEVELS
    )
    return t("warmup", rows=rows, manager=_manager())


def _warmup_kb(pay_url: str, platform_url: str | None) -> InlineKeyboardMarkup:
    rows = []
    if platform_url:
        # pay_url = <base>/pay?state=<tok>&mode=deposit → тот же state через /out/platform (трекер)
        # ШЕФ 24.11: «на платформе» первой и зелёной
        rows.append([InlineKeyboardButton(text=t("btn_pay_dep_there"),
                                          url=pay_url.replace("/pay?state=", "/out/platform?s=", 1),
                                          style="success", icon_custom_emoji_id=GLOBE)])
    rows.append([InlineKeyboardButton(text=t("btn_pay_dep_here"), web_app=WebAppInfo(url=pay_url),
                                      style="success", icon_custom_emoji_id=MONEY)])
    mgr_url = tracked("mgr")
    rows.append([InlineKeyboardButton(text=t("btn_write_manager"), url=mgr_url,
                                      icon_custom_emoji_id=WRITING)])
    rows.append([InlineKeyboardButton(text=t("btn_back"), callback_data="demo:account",
                                      icon_custom_emoji_id=BACK_ARROW)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _open_warmup(cb: CallbackQuery, state: FSMContext) -> None:
    """Лид без реального счёта жмёт ДЕМО/РЕАЛ → прогрев на первый депозит."""
    if not await ensure_fresh_token(cb.from_user.id):
        await to_reg_app(cb.bot, cb.message.chat.id, cb.from_user.id, state)
        return
    tok = await create_oauth_state(cb.from_user.id, "deposit")
    pay_url = f"{_pay_base()}/pay?state={tok}&mode=deposit"
    platform_url = with_ref(settings.partner_ref_url or settings.broker_platform_url)
    await _enter_c2(cb.from_user.id)
    await show_screen(cb.bot, cb.message.chat.id, cb.from_user.id, _warmup_text(),
                      _warmup_kb(pay_url, platform_url),
                      source_message_id=cb.message.message_id, photo="deposit")


@router.callback_query(F.data == "real:start")
async def cb_real_start(cb: CallbackQuery, state: FSMContext) -> None:
    await _answer_or_gift(cb)
    await _calib_activity(cb.from_user.id)
    await _open_pay(cb, state, "deposit")


async def _calib_activity(tg_id: int) -> None:
    """Лид активен (жмёт «на реал»/запускает демо) → тишина для калибровка-пуша отсчитывается заново."""
    from bot.db.database import postpone_calibration
    from bot.services.calibration_texts import PUSH_DELAY_S
    try:
        await postpone_calibration(tg_id, PUSH_DELAY_S)
    except Exception as exc:  # noqa: BLE001 — калибровка не ломает основной поток
        logger.warning("postpone calibration failed tg=%s: %s", tg_id, exc)


@router.callback_query(F.data == "real:withdraw")
async def cb_real_withdraw(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await _open_pay(cb, state, "withdraw")


# ───────────────────────────── helpers ───────────────────────────────

async def _answer_party(message: Message, text: str, reply_markup: InlineKeyboardMarkup) -> None:
    """Send with the 🎉 confetti effect; silently fall back if unsupported."""
    try:
        await message.answer(text, reply_markup=reply_markup, message_effect_id=PARTY_EFFECT)
    except TelegramBadRequest:
        await message.answer(text, reply_markup=reply_markup)


