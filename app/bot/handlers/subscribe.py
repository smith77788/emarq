import uuid
from aiogram import Router
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery, LabeledPrice, PreCheckoutQuery, SuccessfulPayment
)
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.models import User
from app.db.repositories.subscriptions import SubscriptionRepository
from app.bot.keyboards.main import subscribe_plans_kb, back_kb
from app.services.formatting import format_subscription_info
from app.config import settings

router = Router()


@router.message(Command("subscribe"))
async def cmd_subscribe(message: Message, session: AsyncSession, db_user: User):
    sub_repo = SubscriptionRepository(session)
    sub = await sub_repo.get_active_subscription(db_user.id)
    plans = await sub_repo.get_plans()

    if sub:
        text = (
            f"✅ <b>У вас есть активная подписка</b>\n\n"
            f"{format_subscription_info(sub)}\n\n"
            f"Хотите продлить?"
        )
    else:
        text = (
            "💎 <b>Подписка на AudioBook Bot</b>\n\n"
            "Доступ к тысячам аудиокниг на всех языках.\n"
            "Выберите тариф:"
        )
    await message.answer(text, reply_markup=subscribe_plans_kb(plans), parse_mode="HTML")


@router.callback_query(lambda c: c.data == "subscribe")
async def cb_subscribe(callback: CallbackQuery, session: AsyncSession, db_user: User):
    sub_repo = SubscriptionRepository(session)
    sub = await sub_repo.get_active_subscription(db_user.id)
    plans = await sub_repo.get_plans()

    if sub:
        text = (
            f"✅ <b>У вас есть активная подписка</b>\n\n"
            f"{format_subscription_info(sub)}\n\n"
            f"Хотите продлить?"
        )
    else:
        text = (
            "💎 <b>Подписка на AudioBook Bot</b>\n\n"
            "Выберите тариф:"
        )
    await callback.message.edit_text(text, reply_markup=subscribe_plans_kb(plans), parse_mode="HTML")
    await callback.answer()


@router.callback_query(lambda c: c.data.startswith("buy_plan:"))
async def cb_buy_plan(callback: CallbackQuery, session: AsyncSession, db_user: User):
    plan_id = int(callback.data.split(":")[1])
    sub_repo = SubscriptionRepository(session)
    plan = await sub_repo.get_plan(plan_id)
    if not plan:
        await callback.answer("Тариф не найден.", show_alert=True)
        return

    if not settings.PAYMENT_PROVIDER_TOKEN:
        await callback.answer(
            "⚠️ Платёжный провайдер не настроен. Установите PAYMENT_PROVIDER_TOKEN.",
            show_alert=True
        )
        return

    payload = f"sub_{db_user.id}_{plan_id}_{uuid.uuid4().hex[:8]}"

    # Save pending payment
    await sub_repo.create_payment(
        user_id=db_user.id,
        plan_id=plan_id,
        amount=plan.price,
        currency=plan.currency,
        payload=payload,
    )

    prices = [LabeledPrice(label=plan.name, amount=plan.price)]
    await callback.message.answer_invoice(
        title=f"Подписка: {plan.name}",
        description=plan.description or f"Доступ к библиотеке аудиокниг на {plan.duration_days} дней",
        payload=payload,
        provider_token=settings.PAYMENT_PROVIDER_TOKEN,
        currency=plan.currency,
        prices=prices,
        start_parameter=f"subscribe_{plan_id}",
    )
    await callback.answer()


@router.pre_checkout_query()
async def process_pre_checkout(pre_checkout: PreCheckoutQuery):
    await pre_checkout.answer(ok=True)


@router.message(lambda m: m.successful_payment is not None)
async def process_successful_payment(message: Message, session: AsyncSession, db_user: User):
    payment = message.successful_payment
    sub_repo = SubscriptionRepository(session)

    completed = await sub_repo.complete_payment(
        payload=payment.invoice_payload,
        telegram_charge_id=payment.telegram_payment_charge_id,
        provider_charge_id=payment.provider_payment_charge_id,
    )

    if completed:
        sub = await sub_repo.get_active_subscription(db_user.id)
        text = (
            "🎉 <b>Оплата прошла успешно!</b>\n\n"
            f"{format_subscription_info(sub)}\n\n"
            "Приятного прослушивания! 🎧"
        )
    else:
        text = "✅ Оплата получена. Доступ открывается автоматически."

    await message.answer(text, reply_markup=back_kb(), parse_mode="HTML")
