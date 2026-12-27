"""Combine short Telegram copy blocks while keeping trading facts outside the wording pools."""
from __future__ import annotations


def edition_blocks(edition: int, *pools: tuple[str, ...]) -> tuple[str, ...]:
    """A full cycle visits every combination, with the first line changing first."""
    blocks = []
    for pool in pools:
        edition, position = divmod(edition, len(pool))
        blocks.append(pool[position])
    return tuple(blocks)


LEGACY_DEPOSIT = {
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

# Each story gives the reader a reason to fund the account. The action belongs on
# the button, while the banner describes the outcome of the next step.
DEPOSIT_STORIES = {
    "ru": (
        ("От демо к реальному", "Сначала репетиция. Теперь — реальный счёт.",
         "На демо ты нашёл знакомую пару, выбрал размер позиции и разобрал первое закрытие. Сохрани этот план и перенеси его **на реальный счёт**, когда будешь готов."),
        ("Копируй по своему плану", "Чьи сделки ты бы повторил?",
         "Открой историю трейдера и посмотри, как он ведёт позиции в разные дни. Если подход тебе понятен, выбери **размер копии**, который подходит твоему счёту."),
        ("Запусти автотрейд", "Сценарий уже понятен. Пора настроить его под себя.",
         "На демо ты видишь **цикл целиком**: выбор пары, вход и закрытие. Если хочешь запустить тот же процесс на реальном счёте, начни с суммы, которую заложил в план."),
        ("Первая сделка по плану", "Что должно быть готово до первой сделки?",
         "Выбранный инструмент, понятный размер позиции и **правило выхода**. Когда все три пункта на месте, осталось подготовить баланс для выбранного режима."),
        ("Твой следующий рынок", "Сегодня можешь начать с рынка, который понимаешь.",
         "Если уже знаешь, чем отличается Forex от цифровых опционов, выбери режим под свой сценарий. Найди его в MINT и заранее определи **размер первой позиции**."),
        ("Реальный счёт в Telegram", "Готовишься к сессии? Открой счёт прямо из чата.",
         "Выбери режим, проверь баланс и посмотри **способы пополнения**. Когда счёт будет готов, вернёшься в выбранный раздел из того же приложения."),
        ("Контроль с первого шага", "Определи сумму ещё до пополнения.",
         "Представь первую сессию: **одна знакомая пара**, заранее выбранный размер и история после закрытия. Такой план проще выполнить и разобрать."),
        ("Готов к первой сессии", "Один понятный шаг перед запуском.",
         "Ты знаешь, где посмотреть историю и как проверить параметры сделки. Теперь реши, каким будет **баланс для первой сессии** на реальном счёте."),
    ),
    "en": (
        ("From demo to live", "You’ve rehearsed the setup. Ready to go live?",
         "On demo you found a familiar pair, set the **position size** and reviewed the first close. Keep that plan when you choose to move to a live account."),
        ("Copy on your terms", "Whose trades would you follow?",
         "Open the trader’s record and see how they manage positions across different days. When you understand the approach, **choose a copy size** that suits your account."),
        ("Set up autotrade", "You know the workflow. Make it your own.",
         "Demo shows you **the full cycle**, from finding a pair to closing the position. If you want to run it live, start with the amount you set aside in your plan."),
        ("Plan your first trade", "Three things to decide before your first trade.",
         "Pick the instrument, define the position size and know your **exit rule**. With those three decided, you can prepare the balance for the trading mode you chose."),
        ("Find your market", "Start with the market you understand.",
         "Once you know how Forex differs from digital options, pick the mode that fits your plan. Find it in MINT and decide how you’ll **size the first position**."),
        ("Go live inside Telegram", "Getting set for a session? Open your account from chat.",
         "Pick your mode, check the balance and see which **funding methods** are available. When your account is ready, return to the same section from MINT."),
        ("Start with control", "Choose an amount before opening the funding form.",
         "Picture your first session: **one familiar pair**, a position size you decided upfront and a record you can review after closing. A simple plan is easier to follow."),
        ("Ready for the first session", "Give your first live session a clear starting point.",
         "You know where the activity history is and how to review a position. Now decide what balance you want to set aside for your **first live session**."),
    ),
}

DEPOSIT_NEXT = {
    "ru": (
        ("Баланс можно подготовить заранее.", "Держи свою сумму под контролем.",
         "Сумму для первой сессии выбираешь ты.", "Проверь условия у выбранного способа оплаты.",
         "Детали пополнения доступны в MINT.", "Дальше всё решает твой план.",
         "Выбери удобный способ в форме.", "Перед подтверждением проверь итоговую сумму."),
        ("Открой пополнение в MINT", "Начни с формы пополнения", "Перейди к пополнению из Telegram",
         "Подготовь баланс в MINT", "Посмотри способы пополнения", "Пополняй счёт, когда будешь готов",
         "Перейди к форме депозита", "Открывай пополнение"),
    ),
    "en": (
        ("You can prepare the balance in advance.", "Keep control of the amount you set aside.",
         "You choose the amount for the first session.", "Review the terms for the payment method you pick.",
         "Funding details are available in MINT.", "Let your plan set the pace.",
         "Choose an available payment method in the form.", "Check the final amount before confirming."),
        ("Open funding in MINT", "Start with the funding form", "Open funding from Telegram",
         "Prepare your balance in MINT", "See the available funding methods", "Fund your account when you’re ready",
         "Go to the deposit form", "Open deposits"),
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
