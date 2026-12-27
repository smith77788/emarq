"""Scheduled editorial funnel for the owner's connected channel."""
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from bot.editor import campaign_posts, product_story, store


@dataclass(frozen=True)
class Angle:
    title: str
    detail: str


# Each stage addresses one reader question. Separate variations carry real
# differences in the advice, not just an interchangeable adjective.
ANGLES = {
    "ru": (
        ("mini_app", (
            Angle("Рынки прямо в Telegram", "График и история сделок доступны в одном месте. Хочешь попробовать? Запускай демо 👇"),
            Angle("Начни с демо", "Проверь навигацию и историю сделок на учебном счёте."),
            Angle("Открой MINT из чата", "Проверь доступные инструменты и начни с самых знакомых."),
            Angle("Твой первый шаг", "Посмотри, где находятся баланс, настройки и демо-режим."),
        )),
        ("feature", (
            Angle("Проверь условия рынка", "Сравни часы работы, доступные инструменты и правила расчёта результата."),
            Angle("Читай всю историю", "Оценивай завершённые сделки за период. Учитывай минусы, расходы и размер позиции."),
            Angle("Сравни режимы", "Перед выбором рынка изучи минимальный размер позиции, комиссии и условия закрытия."),
            Angle("Начинай с размера позиции", "Прежде чем открыть сделку, оцени, какой убыток можешь принять."),
        )),
        ("copy_guide", (
            Angle("Копитрейдинг по шагам", "Открой копитрейдинг.\nИзучи историю трейдера.\nПроверь множитель и лимит риска."),
            Angle("Перед первой копией", "Выбери трейдера по истории за период.\nПосмотри на убыточные сделки.\nПроверь доступные настройки риска."),
            Angle("Что меняет множитель", "Проверь размер исходной позиции.\nПосмотри, каким будет размер копии.\nСравни сумму с допустимым для тебя убытком."),
            Angle("Проверка перед запуском", "Уточни, какие позиции будут копироваться.\nПроверь комиссии и порядок остановки.\nПроверь размер позиции на реальном счёте перед подтверждением."),
        )),
        ("referral", (
            Angle("Как пригласить друга", "Скопируй личную ссылку в реферальном разделе. Условия программы можно посмотреть там же."),
            Angle("Поделись своим приглашением", "Покажи другу, как открыть приложение или попробовать учебный режим."),
            Angle("Проверь условия приглашения", "В реферальном разделе можно посмотреть, за какие действия начисляют награду."),
            Angle("Где найти личную ссылку", "Открой раздел приглашений в MINT. Используй свою ссылку, если хочешь поделиться приложением."),
        )),
    ),
    "en": (
        ("mini_app", (
            Angle("Markets inside Telegram", "Charts and trade history are in one place. Want in? Start with the demo 👇"),
            Angle("Start with the demo", "Explore navigation and trade history in practice mode."),
            Angle("Open MINT from chat", "Review the available instruments and start with the ones you know."),
            Angle("Find your way around", "Locate your balance, settings, and practice mode."),
        )),
        ("feature", (
            Angle("Check market terms", "Compare trading hours, instruments and settlement rules."),
            Angle("Read the full history", "Look at all closed trades. Include losses, costs and position size."),
            Angle("Compare trading modes", "Review the minimum size, fees and closing rules before choosing an instrument."),
            Angle("Start with position size", "Before opening a position, decide how much loss you can accept."),
        )),
        ("copy_guide", (
            Angle("Copy trading, step by step", "Open copy trading.\nReview the trader’s record.\nCheck the multiplier and risk limits."),
            Angle("Before your first copy", "Review a trader’s record for a period.\nLook at the losing trades.\nCheck the available risk settings."),
            Angle("What the multiplier changes", "Find the source position size.\nCheck the size of the copy.\nCompare that amount with your loss limit."),
            Angle("Checks before starting", "Confirm which positions will be copied.\nReview fees and stopping rules.\nReview size on the real account before confirming."),
        )),
        ("referral", (
            Angle("Invite a friend", "Copy your personal link from the referral section. The program terms are available there."),
            Angle("Share your invitation", "Show a friend how to open the app or explore the practice mode."),
            Angle("Check the referral terms", "Use the referral section to see which actions qualify for a reward."),
            Angle("Find your personal link", "Open invitations in MINT and use your own link to share the app."),
        )),
    ),
}


# The last scheduled edition on Tuesday and Friday is a funding post.
DEPOSIT_DAYS = (1, 4)
# Recognize exact old generated drafts without rewriting owner edits.
_LEGACY_DEPOSIT_ANGLES = {
    "ru": (
        Angle("Пополнение счёта",
              "Открой пополнение в боте, выбери доступный способ и укажи сумму. Перед подтверждением проверь детали платежа."),
        Angle("Первый депозит",
              "Войди в свой аккаунт, выбери способ оплаты и проверь сумму в форме пополнения. Статус платежа можно посмотреть в кабинете."),
        Angle("Как пополнить баланс",
              "В форме пополнения видны доступные способы оплаты. Выбери подходящий и сверь итоговую сумму перед оплатой."),
        Angle("Пополнение из Telegram",
              "Открой форму пополнения прямо из MINT. Если ещё нет аккаунта, сначала подтверди электронную почту."),
    ),
    "en": (
        Angle("Fund your MINT account",
              "Open the funding form in the bot, choose an available payment method, and enter an amount. Review the details before confirming."),
        Angle("Your first MINT deposit",
              "Sign in, choose a payment method, and review the amount in the deposit form. Check your payment status in the account area."),
        Angle("Top up your balance",
              "The funding form shows the payment methods available to you. Pick one and check your total before confirming."),
        Angle("Deposits from Telegram",
              "Open the deposit form from MINT. If you're new, confirm your email to set up your account first."),
    ),
}


_PREVIOUS_DEPOSIT_ANGLES = {
    "ru": (
        Angle("Хочешь подключиться? 👇",
              "Готов перейти на реальный счёт? Нажми «Внести депозит» и пополни счёт в MINT."),
        Angle("Хочешь в копитрейдинг?",
              "Пополняй счёт в MINT, затем выбирай, чьи сделки хочешь копировать. Начни с кнопки ниже 👇"),
        Angle("Готов перейти с демо?",
              "Если уже освоился на демо и хочешь начать на реальном счёте, пополни баланс в MINT 👇"),
        Angle("Поехали? 👇",
              "Хочешь подключиться к копитрейдингу? Начни с пополнения счёта в MINT."),
    ),
    "en": (
        Angle("Want in? 👇",
              "Ready to go live? Tap Make a Deposit and fund your MINT account."),
        Angle("want in on copy trading?",
              "Fund your MINT account, then choose whose trades you want to follow. Start below 👇"),
        Angle("Ready to go live?",
              "If you've tried the demo and you're ready for a live account, top up in MINT 👇"),
        Angle("Let's go 👇",
              "Want to get connected to copy trading? Start by funding your MINT account."),
    ),
}

DEPOSIT_ANGLES = {
    "ru": (
        Angle("Готов к реальному счёту? Пора действовать.",
              "Пополняй баланс MINT сейчас. Жми кнопку ниже 👇"),
        Angle("Хочешь копировать сделки? Подключайся.",
              "Внеси депозит в MINT и выбери, чьи сделки будешь копировать 👇"),
        Angle("Освоился на демо? Переходи на реальный счёт.",
              "Пополняй счёт в MINT и начинай, когда будешь готов 👇"),
        Angle("Внеси депозит прямо из Telegram.",
              "Готов стартовать? Открывай пополнение в MINT 👇"),
    ),
    "en": (
        Angle("Ready to go live? Make your move.",
              "Fund your MINT account now. Tap below 👇"),
        Angle("Want in on copy trading? Get started.",
              "Make a deposit in MINT and choose whose trades to follow 👇"),
        Angle("Done with demo? Go live when you’re ready.",
              "Top up your MINT account to get started 👇"),
        Angle("Make a deposit right from Telegram.",
              "Ready to start? Open MINT and fund your account 👇"),
    ),
}

# Use the prompt in the post and the action on the banner.
_DEPOSIT_BANNER = {"ru": "Внести депозит", "en": "Make a deposit"}


# Older queued editions may still carry these exact template paragraphs.
_LEGACY_FOLLOW_UP = {
    "ru": (
        "Сохрани один вопрос, который хочешь проверить на практике.",
        "Сверь названия разделов в приложении: доступность зависит от типа счёта.",
        "Проверь, где находится справка по выбранному режиму.",
        "Выпиши один параметр, который важно перепроверить перед следующей сессией.",
        "Если условия инструмента изменились, пересмотри настройки до новой сделки.",
        "Отдельно отметь, что доступно в учебном режиме.",
    ),
    "en": (
        "Write down one question you want to test in practice.",
        "Check the section names in the app: availability depends on your account.",
        "Locate the help page for the mode you chose.",
        "Note one setting to review before your next session.",
        "If instrument terms change, review your settings before a new trade.",
        "Keep a separate note of what is available in practice mode.",
    ),
}


def current_slot(cfg, now):
    local = now.astimezone(ZoneInfo(cfg["timezone"]))
    for index, clock in enumerate(cfg["hours"].split(",")):
        hour, minute = map(int, clock.split(":"))
        at = local.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
        elapsed = now.timestamp() - at.timestamp()
        if 0 <= elapsed < 600:
            return at, index
    return None


def deposit_campaign(language, edition):
    variants = DEPOSIT_ANGLES[language]
    angle = variants[edition % len(variants)]
    campaign = campaign_posts.build("deposit", language, {"title": angle.title, "terms": angle.detail})
    return replace(campaign, headline=_DEPOSIT_BANNER[language], highlight=_DEPOSIT_BANNER[language])


def quick_campaign(kind, language, edition):
    if kind == "deposit":
        return deposit_campaign(language, edition)
    if kind == "markets":
        return product_story.market_story(language)
    if kind == "copy":
        angles = next(angles for name, angles in ANGLES[language] if name == "copy_guide")
        angle = angles[edition % len(angles)]
        return product_story.copy_story(
            campaign_posts.build("copy_guide", language, {"title": angle.title, "terms": angle.detail}),
        )
    raise ValueError("Выбери формат публикации.")


def editorial(language, at, index, slot_count):
    rotation = at.date().toordinal() * slot_count + index
    weekday = at.weekday()
    if weekday in DEPOSIT_DAYS and index == slot_count - 1:
        edition = at.date().toordinal() // 7 * len(DEPOSIT_DAYS) + DEPOSIT_DAYS.index(weekday)
        return deposit_campaign(language, edition), edition
    stages = ANGLES[language]
    kind, angles = stages[rotation % len(stages)]
    angle_index = (rotation // len(stages)) % len(angles)
    angle = angles[angle_index]
    campaign = campaign_posts.build(kind, language, {"title": angle.title, "terms": angle.detail})
    if kind == "feature" and (rotation // len(stages)) % 2 == 0:
        return product_story.market_story(language), rotation
    if kind == "copy_guide":
        return product_story.copy_story(campaign, mirror=angle_index >= 2), rotation
    if kind == "referral":
        terms = ("Если друг пришёл по твоей ссылке, награда в Минтах начисляется после его первого подтверждённого пополнения. Условия смотри в разделе приглашений."
                 if language == "ru" else "If a friend joins with your link, the Mints reward follows their first confirmed deposit. See the referral section for terms.")
        return replace(campaign, caption=f"{campaign.headline}\n\n{terms}"), rotation
    return campaign, rotation


def live_offer(at, language):
    """Only the offer explicitly supplied through the existing campaign settings."""
    from bot.services import channel_posts, channel_results

    promo = channel_posts.promo()
    local = at.astimezone(channel_results.KYIV)
    if not promo or not promo.until or not promo.active(local.date()):
        return None
    cutoff = datetime.combine(promo.until + timedelta(days=1), datetime.min.time(), tzinfo=channel_results.KYIV)
    # A carousel or deadline rounded to hours cannot be inferred from a date-only offer.
    code = promo.code
    if not re.fullmatch(r"[A-Za-z0-9_-]{2,24}", code):
        return None
    percent = f"+{promo.percent}%"
    from bot.services.channel_copy import promo_caption
    from bot.services.post_edit import plain
    text = plain(promo_caption(promo, language, style="official", include_risk=False))
    if len(text) > 920:
        return None
    title = "Deposit bonus" if language == "en" else "Бонус к депозиту"
    button = campaign_posts.promo_button(language, code, percent)
    return (campaign_posts.Campaign("promo_bonus", language, title, percent, code, text, button,
                                    int(cutoff.timestamp())), f"{code}:{promo.until.isoformat()}")


def packed(campaign, rotation):
    return json.dumps({"language": campaign.language, "kind": campaign.kind, "headline": campaign.headline,
                       "highlight": campaign.highlight, "badge": campaign.badge, "button": campaign.button,
                       "expires": campaign.expires, "rotation": rotation,
                       **({"story_text": campaign.story_text} if campaign.story_text else {})}, ensure_ascii=False)


def unpack(post):
    payload = json.loads(post["media_id"])
    date = payload.pop("date", None)
    rotation = payload.pop("rotation")
    caption = post["body"]
    if date:
        language = payload["language"]
        label = "Запись" if language == "ru" else "Edition"
        caption = caption.removesuffix(f"\n\n{label} {date}")
        paragraphs = caption.split("\n\n")
        if payload["kind"] in {"mini_app", "feature"}:
            redundant = {
                *_LEGACY_FOLLOW_UP[language],
                "Кнопка ниже открывает приложение в Telegram.",
                "Use the button below to open the app in Telegram.",
                "Возможности и доступность смотри на платформе.",
                "Check features and availability on the platform.",
            }
            caption = "\n\n".join(part for part in paragraphs if part not in redundant)
        elif payload["kind"] == "promo_bonus":
            default = ("Введи код при пополнении счёта." if language == "ru"
                       else "Enter the code when funding the account.")
            caption = caption.removesuffix(f"\n\n{default}")
    if payload["kind"] in {"mini_app", "feature", "deposit", "referral", "promo_bonus", "copy_guide"}:
        risk = {
            "ru": ("Торговля связана с риском убытков.",
                   "Прошлые результаты не гарантируют будущих. Можно потерять депозит."),
            "en": ("Trading involves risk of loss.",
                   "Past results don't guarantee future ones. You can lose your deposit."),
        }
        for boilerplate in risk[payload["language"]]:
            caption = caption.removesuffix(f"\n\n{boilerplate}").removesuffix(f" {boilerplate}")
    if payload["kind"] == "deposit":
        language = payload["language"]
        for variants in (_LEGACY_DEPOSIT_ANGLES, _PREVIOUS_DEPOSIT_ANGLES):
            for index, old in enumerate(variants[language]):
                if caption == f"{old.title}\n\n{old.detail}":
                    return deposit_campaign(language, index), rotation
    return campaign_posts.Campaign(caption=caption, **payload), rotation


async def scheduled_slots(cfg, now):
    local = now.astimezone(ZoneInfo(cfg["timezone"]))
    since = int(now.timestamp()) - 599
    occupied = await store.funnel_slot_statuses(cfg["chat_id"], since)
    slots = []
    for offset in range(7):
        day = local + timedelta(days=offset)
        for index, clock in enumerate(cfg["hours"].split(",")):
            hour, minute = map(int, clock.split(":"))
            at = day.replace(hour=hour, minute=minute, second=0, microsecond=0, fold=0)
            stamp = int(at.timestamp())
            if stamp >= since:
                slots.append(((at, index), occupied.get(stamp)))
    return slots


async def next_manual_slot(cfg, now):
    slots = await scheduled_slots(cfg, now)
    return next((slot for slot, eligible in slots if eligible is not False), None)


async def enqueue_due(cfg, language, now):
    due = current_slot(cfg, now)
    if due:
        return await enqueue_slot(cfg, language, now, due)
    return None


def plan_slot(cfg, language, now, slot, *, manual=False):
    at, index = slot
    campaign, rotation = editorial(language, at, index, len(cfg["hours"].split(",")))
    # A bonus gets one slot per configured offer, with editorial fallback.
    offer = live_offer(at, language) if campaign.kind in {"deposit", "feature", "market_grid"} else None
    if manual and offer and not live_offer(now, language):
        offer = None
    alternative = None
    if offer:
        promo, key = offer
        alternative = (key, promo.caption, packed(promo, rotation))
    return {"body": campaign.caption, "media_id": packed(campaign, rotation)}, alternative


async def enqueue_slot(cfg, language, now, slot, *, manual=False, expected_revision=None):
    post, offer = plan_slot(cfg, language, now, slot, manual=manual)
    return await store.enqueue_funnel(cfg, int(slot[0].timestamp()), post["body"], post["media_id"],
                                      offer=offer, manual=manual, expected_revision=expected_revision)


async def preview_slot(cfg, language, now, slot):
    post, offer = plan_slot(cfg, language, now, slot, manual=True)
    async with store.connection() as db:
        queued = await (await db.execute(
            "SELECT body,media_id FROM editor_post WHERE chat_id=? AND due_at=? "
            "AND media_type='funnel' AND status='queued'", (cfg["chat_id"], int(slot[0].timestamp())),
        )).fetchone()
        if queued:
            return queued
        if offer:
            reserved = await (await db.execute(
                "SELECT 1 FROM editor_funnel_offer WHERE chat_id=? AND offer_key=?", (cfg["chat_id"], offer[0]),
            )).fetchone()
            if not reserved:
                return {"body": offer[1], "media_id": offer[2]}
    return post
