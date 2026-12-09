"""Быстрые ответы саппорта лиду (ШЕФ 09.12: «придумай быстрые ответы и разложи по категориям»).

Кнопка «⚡ Быстрый ответ» под алертом «Лид пишет боту» (личка) и в закрепе темы лида (группа-инбокс)
→ меню категорий → шаблон → предпросмотр → «✅ Отправить». Бот шлёт шаблон лиду от своего имени:
ru/uk — как есть, другой язык — переводом под лида (translate.to_lead), перевод не удался — на английском.

Тексты опираются только на то, что бот и FAQ уже говорят лиду (депозит от $20, Минты, демо, вывод через
Binodex). Сроков и обещаний, которых нет в продукте, тут нет — правьте шаблоны в одном месте, ниже."""
from __future__ import annotations

import html
import logging
from dataclasses import dataclass

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

logger = logging.getLogger(__name__)
router = Router()


@dataclass(frozen=True)
class Template:
    key: str
    title: str   # на кнопке
    ru: str
    en: str


CATEGORIES: dict[str, str] = {
    "hi": "👋 Приветствие",
    "reg": "📝 Регистрация",
    "dep": "💳 Пополнение",
    "out": "💸 Вывод",
    "bot": "🤖 Бот и торговля",
    "mint": "🪙 Минты и бонусы",
    "end": "✅ Завершение",
}

TEMPLATES: dict[str, list[Template]] = {
    "hi": [
        Template("hi1", "Здравствуйте, чем помочь?",
                 "Здравствуйте! Я менеджер MINT AUTOBOT 👋 Расскажите, что случилось или что хотите узнать — помогу.",
                 "Hi! I'm the MINT AUTOBOT manager 👋 Tell me what happened or what you'd like to know — I'll help."),
        Template("hi2", "Сейчас посмотрю",
                 "Принял, сейчас посмотрю и вернусь с ответом. Пару минут ⏳",
                 "Got it, I'm checking now and will get back to you in a couple of minutes ⏳"),
        Template("hi3", "Пришлите скриншот",
                 "Пришлите, пожалуйста, скриншот экрана, где возникла проблема, — так разберусь быстрее 🙏",
                 "Could you please send a screenshot of the screen where the problem happened? That way I'll sort it out faster 🙏"),
    ],
    "reg": [
        Template("reg1", "Как зарегистрироваться",
                 "Регистрация занимает 30 секунд: нажмите /start, затем «Создать аккаунт», введите e-mail "
                 "и 6-значный код из письма. Пароль не нужен.",
                 "Sign-up takes 30 seconds: tap /start, then “Create account”, enter your e-mail and the "
                 "6-digit code from the email. No password needed."),
        Template("reg2", "Не пришёл код",
                 "Письмо с кодом часто попадает в «Спам» или «Промоакции» — загляните туда, письмо от Binodex. "
                 "Если его нет, подождите минуту и запросите код ещё раз.",
                 "The code email often lands in Spam or Promotions — please check there, it's from Binodex. "
                 "If it's not there, wait a minute and request the code again."),
        Template("reg3", "Почта уже занята",
                 "Эта почта уже привязана к другому аккаунту Binodex. Введите, пожалуйста, другую почту — "
                 "новый аккаунт создастся за 30 секунд.",
                 "This e-mail is already linked to another Binodex account. Please enter a different e-mail — "
                 "a new account will be created in 30 seconds."),
        Template("reg4", "Неверный код",
                 "Код действует недолго. Запросите новый и введите его сразу, все 6 цифр без пробелов.",
                 "The code expires quickly. Request a new one and enter it right away — all 6 digits, no spaces."),
    ],
    "dep": [
        Template("dep1", "Как пополнить",
                 "Пополнить можно прямо в боте: кнопка «💳 Пополнить». Реальный автотрейд открывается "
                 "с депозита от $20. Платёж идёт напрямую в Binodex, бот данные карты не видит.",
                 "You can top up right in the bot with the “💳 Top up” button. Real auto-trading starts from a "
                 "$20 deposit. The payment goes directly to Binodex — the bot never sees your card details."),
        Template("dep2", "Депозит не зачислен",
                 "Пришлите, пожалуйста, скриншот или номер платежа и e-mail аккаунта — проверю, где он сейчас.",
                 "Please send a screenshot or the payment ID plus your account e-mail — I'll check where it is."),
        Template("dep3", "Бонус за первый депозит",
                 "За первый депозит вы получаете Минты 1 к 1 ($20 → 20 Минтов) и ещё +100 Минтов в подарок.",
                 "For your first deposit you get Mints 1:1 ($20 → 20 Mints) plus +100 bonus Mints."),
    ],
    "out": [
        Template("out1", "Как вывести",
                 "Вывод — кнопкой «Вывести» в боте или в кабинете Binodex: на карту или крипто-кошелёк. "
                 "Доступ к деньгам есть только у вас.",
                 "Withdraw with the “Withdraw” button in the bot or in your Binodex account — to a card or a "
                 "crypto wallet. Only you have access to your money."),
        Template("out2", "Вывод задерживается",
                 "Вывод обрабатывает Binodex. Пришлите скриншот заявки и e-mail аккаунта — проверю статус.",
                 "Withdrawals are processed by Binodex. Send a screenshot of the request and your account "
                 "e-mail — I'll check the status."),
    ],
    "bot": [
        Template("bot1", "Как запустить",
                 "В главном меню нажмите «🚀 Запустить АВТОТРЕЙД». Бот сам выберет пару и поведёт серию. "
                 "Советую начать с демо — риск нулевой.",
                 "In the main menu tap “🚀 Launch AUTOTRADE”. The bot picks the pair and runs the series itself. "
                 "I'd suggest starting on demo — zero risk."),
        Template("bot2", "Бот не торгует",
                 "Проверьте баланс Минтов: 1 Минт = 1 цикл, без Минтов сделки на паузе. Если Минты есть — "
                 "нажмите /start и запустите автотрейд снова.",
                 "Please check your Mints balance: 1 Mint = 1 cycle, with no Mints trading is paused. If you "
                 "have Mints, tap /start and launch auto-trading again."),
        Template("bot3", "Демо-счёт пуст",
                 "Демо пополняется до $10 000 на платформе Binodex: переключитесь на демо-счёт и нажмите ↻ "
                 "возле баланса, затем запустите автотрейд снова.",
                 "The demo account refills to $10,000 on the Binodex platform: switch to the demo account and "
                 "tap ↻ next to the balance, then launch auto-trading again."),
        Template("bot4", "Убыточная сделка",
                 "Отдельная сделка может уйти в минус — бот добирает серию умным догоном (Smart Scaling) и "
                 "оценивает итог по циклу. Дождитесь закрытия цикла, итог придёт в чат.",
                 "A single trade can close in the red — the bot recovers the series with Smart Scaling and "
                 "the result counts per cycle. Wait for the cycle to close, the summary will arrive in the chat."),
    ],
    "mint": [
        Template("mint1", "Что такое Минты",
                 "Минт — топливо бота: 1 Минт = 1 цикл автотрейда. Списывается один раз за цикл, простой "
                 "ничего не стоит.",
                 "A Mint is the bot's fuel: 1 Mint = 1 auto-trade cycle. It's charged once per cycle; idle "
                 "time costs nothing."),
        Template("mint2", "Как получить Минты",
                 "Минты дают за регистрацию, за депозит (1 к 1 и +100 за первый), за друзей: 250 Минтов за "
                 "первый депозит друга и 50% с каждого его депозита.",
                 "You get Mints for signing up, for deposits (1:1 plus +100 on the first one) and for friends: "
                 "250 Mints for a friend's first deposit and 50% of each of their deposits."),
    ],
    "end": [
        Template("end1", "Рад помочь",
                 "Рад был помочь! Если появятся вопросы — пишите прямо сюда, в бот 🙌",
                 "Happy to help! If you have more questions, just write here in the bot 🙌"),
        Template("end2", "Всё решено?",
                 "Подскажите, получилось? Если что-то ещё не так — напишите, разберёмся.",
                 "Did it work? If anything's still off, let me know and we'll sort it out."),
    ],
}

_BY_KEY: dict[str, tuple[str, Template]] = {t.key: (cat, t) for cat, ts in TEMPLATES.items() for t in ts}


def entry_button(uid: int) -> InlineKeyboardButton:
    return InlineKeyboardButton(text="⚡ Быстрый ответ", callback_data=f"lqr:m:{uid}")


def _categories_kb(uid: int) -> InlineKeyboardMarkup:
    items = list(CATEGORIES.items())
    rows = [[InlineKeyboardButton(text=label, callback_data=f"lqr:c:{uid}:{cat}") for cat, label in items[i:i + 2]]
            for i in range(0, len(items), 2)]
    rows.append([InlineKeyboardButton(text="✖️ Закрыть", callback_data="lqr:x")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _templates_kb(uid: int, cat: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=t.title, callback_data=f"lqr:p:{uid}:{t.key}")] for t in TEMPLATES[cat]]
    rows.append([InlineKeyboardButton(text="⬅️ Категории", callback_data=f"lqr:h:{uid}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _preview_kb(uid: int, key: str, cat: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Отправить лиду", callback_data=f"lqr:s:{uid}:{key}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"lqr:c:{uid}:{cat}")]])


def _menu_text(uid: int) -> str:
    return f"⚡ <b>Быстрый ответ</b> лиду <code>{uid}</code>\nВыберите категорию:"


async def text_for_lead(uid: int, template: Template) -> str:
    """Шаблон на языке лида: ru/uk — русский, иначе перевод под лида; перевод не вышел — английский."""
    from bot.services import inbox, translate
    lang = await inbox._lead_lang(uid)
    if not lang or translate.is_native(lang):
        return template.ru
    if lang == "en":
        return template.en
    tr = await translate.to_lead(template.ru, lang, inbox._recent.get(uid))
    return str(tr["text"]) if tr and tr.get("text") else template.en


def _allowed(cb: CallbackQuery) -> bool:
    """Личка — только staff; группа — только наша группа-инбокс (доступ = членство, как у тем)."""
    if not cb.message:
        return False
    if cb.message.chat.type == "private":
        from bot.services.lead_msg_alert import is_staff
        return is_staff(cb.from_user.id)
    from bot.services import inbox
    return inbox.is_bound() and cb.message.chat.id == inbox.chat_id()


@router.callback_query(F.data.startswith("lqr:"))
async def on_quick_reply(cb: CallbackQuery) -> None:
    if not _allowed(cb):
        await cb.answer()
        return
    parts = (cb.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    msg = cb.message
    if action == "x":
        await cb.answer()
        try:
            await msg.delete()
        except Exception:  # noqa: BLE001 — старое сообщение уже не удалить
            await msg.edit_reply_markup(reply_markup=None)
        return
    if len(parts) < 3 or not parts[2].isdigit():
        await cb.answer()
        return
    uid = int(parts[2])
    arg = parts[3] if len(parts) > 3 else ""
    if action == "m":   # из алерта/закрепа — отдельное сообщение-меню рядом, алерт не трогаем
        await cb.answer()
        await cb.bot.send_message(msg.chat.id, _menu_text(uid), parse_mode="HTML",
                                  message_thread_id=msg.message_thread_id if msg.is_topic_message else None,
                                  reply_markup=_categories_kb(uid))
        return
    if action == "h":
        await cb.answer()
        await msg.edit_text(_menu_text(uid), parse_mode="HTML", reply_markup=_categories_kb(uid))
        return
    if action == "c" and arg in TEMPLATES:
        await cb.answer()
        await msg.edit_text(f"⚡ <b>{html.escape(CATEGORIES[arg])}</b> · лид <code>{uid}</code>\nВыберите ответ:",
                            parse_mode="HTML", reply_markup=_templates_kb(uid, arg))
        return
    if action in ("p", "s") and arg in _BY_KEY:
        cat, tpl = _BY_KEY[arg]
        if action == "p":
            await cb.answer()
            await msg.edit_text(f"👁 <b>Предпросмотр</b> · лид <code>{uid}</code>\n\n"
                                f"<blockquote>{html.escape(tpl.ru)}</blockquote>\n"
                                f"<i>Уйдёт от имени бота, на языке лида.</i>",
                                parse_mode="HTML", reply_markup=_preview_kb(uid, tpl.key, cat))
            return
        await cb.answer("Отправляю…")
        await _send(cb, uid, tpl)
        return
    await cb.answer()


async def _send(cb: CallbackQuery, uid: int, tpl: Template) -> None:
    msg = cb.message
    again = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚡ Ещё ответ",
                                                                        callback_data=f"lqr:h:{uid}")]])
    try:
        text = await text_for_lead(uid, tpl)
        sent = await cb.bot.send_message(uid, text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("quick reply %s to lead %s failed: %s", tpl.key, uid, exc)
        err = str(exc).lower()
        reason = ("лид заблокировал бота" if "blocked by the user" in err
                  else "аккаунт лида удалён" if "deactivated" in err else html.escape(str(exc))[:200])
        await msg.edit_text(f"❌ Не доставилось лиду <code>{uid}</code>: {reason}", parse_mode="HTML",
                            reply_markup=again)
        return
    logger.info("quick reply %s by %s delivered to lead tg=%s", tpl.key, cb.from_user.id, uid)
    if msg.chat.type != "private":   # в теме: «/del» реплаем на эту строку удалит ответ у лида
        from bot.services import inbox
        inbox._remember_sent(msg.message_id, uid, sent.message_id)
    await msg.edit_text(f"✅ <b>Ушло лиду</b> <code>{uid}</code> ({html.escape(tpl.title)}):\n"
                        f"<blockquote>{html.escape(text[:3500])}</blockquote>",
                        parse_mode="HTML", reply_markup=again)
