"""Combine short Telegram copy blocks while keeping trading facts outside the wording pools."""
from __future__ import annotations


def edition_blocks(edition: int, *pools: tuple[str, ...]) -> tuple[str, ...]:
    """A full cycle visits every combination, with the first line changing first."""
    blocks = []
    for pool in pools:
        edition, position = divmod(edition, len(pool))
        blocks.append(pool[position])
    return tuple(blocks)


DEPOSIT = {
    "ru": (
        ("Демо проверил? Пора переходить на реальный счёт.",
         "Хочешь в копитрейдинг?", "Готов торговать на реальном счёте?",
         "Пополнить счёт можно прямо в Telegram.", "Готов к следующему шагу?",
         "Поехали?", "Реальный счёт в MINT", "Хочешь подключиться?"),
        ("Открой пополнение в MINT.", "Начни с кнопки пополнения.",
         "Открой раздел депозита и выбери сумму.", "Перейди к пополнению прямо из чата.",
         "Пополняй баланс в боте.", "Внеси депозит через MINT.",
         "Выбери способ пополнения в MINT.", "Пополни реальный счёт прямо из Telegram."),
        ("Жми ниже 👇", "Форма откроется по кнопке 👇",
         "Переходи к пополнению 👇", "Всё в одном чате 👇",
         "Открывай MINT 👇", "Кнопка уже под постом 👇",
         "Когда будешь готов, жми 👇", "Начинай отсюда 👇"),
    ),
    "en": (
        ("Done with demo? Go live when you’re ready.", "want in on copy trading?",
         "Ready for a live account?", "Top up right inside Telegram.",
         "Ready to take the next step?", "let’s go", "Go live with MINT", "want in?"),
        ("Open funding in MINT.", "Start with the deposit button.",
         "Open deposits and choose your amount.", "Go straight to funding from this chat.",
         "Top up your balance in the bot.", "Fund your account through MINT.",
         "Choose a payment method in MINT.", "Fund your live account inside Telegram."),
        ("Tap below 👇", "The button opens the form 👇", "Go to deposits 👇",
         "Stay right here in Telegram 👇", "Open MINT 👇", "The button’s just below 👇",
         "Tap when you’re ready 👇", "Start here 👇"),
    ),
}

SERIES_HEADS = {
    "ru": ("{net} за серию. {asset} · {wins} из {total} в плюс.",
           "{asset} · {net} · {wins} из {total} в плюс.",
           "Итог серии на {asset} — {net}.",
           "{net}. {asset}, {trades}.",
           "Серия закрыта. {asset}, {net}.",
           "{asset} — серия на {net}.",
           "{wins} из {total} в плюс. Итог {net} на {asset}.",
           "Закрыли серию на {asset}. Итог {net}."),
    "en": ("{net} on {asset}. {wins} of {total} in profit.",
           "{asset} · {net} · {wins} of {total} in profit.",
           "Run closed. {asset}, {net}.",
           "{net}. {asset}, {trades}.",
           "{asset} closed out at {net}.",
           "That’s the run on {asset} — {net}.",
           "{wins} of {total} in profit. {net} on {asset}.",
           "{asset} session done. Net {net}."),
}

HISTORY_LINES = {
    "ru": ("История сделок выше.", "Открытия и закрытия — на карточке.",
           "Смотри историю на карточке.", "Разбивка по позициям выше.",
           "На карточке видно, как закрывались позиции.", "Детали — в истории сделок.",
           "Открой карточку, чтобы посмотреть сделки.", "Выше — позиции и результаты закрытия."),
    "en": ("Trade history above.", "Entries and closes are on the card.",
           "See the trade history on the card.", "The card breaks down the positions.",
           "The card shows how the positions closed.", "Details in the trade history.",
           "Open the card to see the trades.", "Positions and closes are shown above."),
}

RESULT_CTA = {
    "ru": ("Хочешь попробовать? Запусти автотрейд на демо.",
           "Запускай демо и смотри, как бот ведёт сделки.",
           "Хочешь проверить настройки? Открой демо.",
           "Попробуй автотрейд на своём демо-счёте.",
           "Запусти демо и посмотри свою историю сделок.",
           "Хочешь увидеть автотрейд в деле? Демо под постом.",
           "Проверь MINT на демо прямо из Telegram.",
           "Открой демо и посмотри, как проходят сделки."),
    "en": ("Want in? Start with the demo.", "Run the demo and watch how the bot handles trades.",
           "Want to check the setup? Open the demo.", "Try autotrading on your demo account.",
           "Run the demo and check your own trade history.", "Want to see it in action? Demo below.",
           "Try MINT on demo right inside Telegram.", "Open the demo and see how the trades work."),
}

STATS_HEADS = {
    "ru": ("{net} · {period}", "{period} — итог {net}", "Закрыли период на {net} · {period}",
           "{period}. По закрытым сделкам {net}.", "График за {period} · {net}",
           "{net} по итогам периода · {period}", "Как закрылся период · {net} · {period}",
           "{trades}. Общий итог {net} · {period}"),
    "en": ("{net} · {period}", "{period} closed at {net}", "Session recap · {net} · {period}",
           "{period}. Closed trades netted {net}.", "The curve for {period} · {net}",
           "{net} net on the period · {period}", "How the period closed · {net} · {period}",
           "{trades}. Net {net} · {period}"),
}

CONTACT_CTA = {
    "ru": ("Хочешь подключиться? Напиши, помогу с настройкой.",
           "Хочешь повторить настройки? Напиши нам.",
           "Есть вопрос по подключению? Пиши.",
           "Хочешь запустить MINT? Напиши, подскажем первый шаг."),
    "en": ("Want in? Text us to get connected.", "Want to copy the setup? Message us.",
           "Need help getting connected? Send us a message.", "Ready to get started? Text us for setup."),
}
