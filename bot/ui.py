"""Small UI kit shared by every bot screen: icons, premium emoji, progress bars, next-step hints.

Icons have one name ("rocket", "wallet", ...) used both for button icons (bot/keyboards.py) and
inside message text. When ``PREMIUM_EMOJI`` maps a name to a custom emoji id, the text gets a
``<tg-emoji>`` tag (shown animated when the bot owner has Telegram Premium) with the regular
emoji as its fallback, so clients that cannot show it still see the same picture.
"""
from __future__ import annotations

from dataclasses import dataclass

import config

# Icon name -> fallback glyph, shown only when no Telegram Premium custom emoji is configured for
# that name (config.PREMIUM_EMOJI). The fallbacks are a single restrained instrument-panel set
# (BRAND.md §7): functional indicators, not decorations — no joystick/video-game/busts/hourglass.
# Every message-text icon and every button icon resolves through one of these names, so configuring
# a custom-emoji pack lights the whole bot up at once (see docs: PREMIUM_EMOJI env).
ICONS = {
    "rocket": "🚀", "home": "🏠", "card": "💳", "user": "👤", "faq": "❓", "wallet": "👛",
    "coin": config.UNIT_EMOJI, "trophy": "🏆", "wheel": "🎡", "gift": "🎁", "friends": "👥",
    "back": "←", "stop": "⛔", "next": "→", "chart": "📊", "history": "🧾", "settings": "⚙️",
    "refresh": "↻", "withdraw": "↑", "bank": "🏦", "key": "🔑", "share": "↗", "copy": "⧉",
    "lock": "🔒", "check": "✓", "clock": "⏱", "lang": "🌐", "star": "⭐", "target": "◎",
    "fire": "🔥", "diamond": "💎", "demo": "🧪", "live": "●", "platform": "📱", "bell": "🔔",
    "compass": "🧭", "shield": "🛡", "party": "🎉", "warn": "⚠️", "brain": "🧠",
    # account card and other message-body structure (routed through pe(), premium-ready)
    "account": "◼", "id": "🆔", "balance": "💰", "stats": "📈", "strategy": "◎", "exp": "⏱",
    "mode": "●", "signal": "◆", "support": "✉", "feed": "⦿",
}


def pe(name: str) -> str:
    """Icon for message HTML: premium custom emoji when configured, the regular one otherwise."""
    fallback = ICONS.get(name, "")
    eid = config.PREMIUM_EMOJI.get(name)
    if eid and fallback:
        return f'<tg-emoji emoji-id="{eid}">{fallback}</tg-emoji>'
    return fallback


def bar(done: int, total: int, width: int | None = None) -> str:
    """▰▰▱▱▱ — the same look the warm-up funnel uses."""
    width = width or total
    total = max(total, 1)
    filled = max(0, min(width, round(width * done / total)))
    return "▰" * filled + "▱" * (width - filled)


@dataclass(frozen=True)
class NextStep:
    text: str            # one line for the message, already HTML
    button: str          # label of the button that performs it
    icon: str
    callback: str        # callback_data (or a webapp tab key, see ``webapp``)
    webapp: str | None = None


def next_step(*, demo_progress: int, mints: int, has_real_api: bool, real_balance: float,
              mode: str) -> NextStep:
    """The single most useful action for this user right now (onboarding → deposit → live)."""
    total = len(config.LEVELS)
    first_tier = config.LEVELS[0].min_deposit
    if mints <= 0:
        return NextStep(f"Пополни {config.UNIT_NAME}: Колесо Фортуны раз в сутки — бесплатно",
                        "Крутить Колесо", "wheel", "wheel")
    if demo_progress == 0 and mode == config.MODE_DEMO:
        return NextStep("Запусти первую сессию на DEMO — пара минут, деньги виртуальные",
                        "Запустить DEMO", "rocket", "auto:start")
    if demo_progress < total and not has_real_api:
        return NextStep(f"Пройди уровень {demo_progress + 1} из {total} на DEMO",
                        f"Пройти уровень {demo_progress + 1}", "target", "auto:start")
    if not has_real_api:
        return NextStep(f"Подключи свой счёт Bybit и забери <b>+{config.units(config.FIRST_DEPOSIT_BONUS)}</b>",
                        "Подключить Bybit", "key", "deposit", webapp="deposit")
    if real_balance < first_tier:
        return NextStep(f"Пополни счёт Bybit от ${first_tier:,.0f} — откроется реальная торговля",
                        "Получить адрес депозита", "bank", "deposit:addr")
    if mode != config.MODE_MAINNET:
        return NextStep("Счёт пополнен — переключись на MAINNET и запусти сессию",
                        "Переключить на MAINNET", "live", "mode:mainnet")
    return NextStep("Всё готово — запускай автотрейд на своём счёте",
                    "Запустить автотрейд", "rocket", "auto:start")
