"""Брендо-нейтральный презентационный слой карточек фич (стиль «приборной панели»).

features/ не импортирует базу: по BRAND.md тексты фич остаются брендо-нейтральными,
а бренд (имя, слоган, единица Orbis, строка риска) передаёт база через адаптер
`features/integration.py` из `config.py`. Здесь — общий формат подачи:

- служебные метки капслоком моноширинным (бортовая маркировка): РЕЗУЛЬТАТ СЕССИИ;
- эмодзи только как индикаторы панели, не украшения (BRAND.md §7);
- суммы и проценты моноширинным, честные знаки, убыток так же заметен, как прибыль;
- семантические роли цвета для Mini App (SPA красит их токенами --up/--red/--accent),
  чтобы прибыль была зелёной, убыток красным, а оранжевый оставался только брендом.

Telegram HTML поддерживает <b>, <i>, <code>; межбуквенного интервала нет, поэтому
«приборные» метки даём через <code> капслоком.
"""
from __future__ import annotations

import html
from dataclasses import dataclass

# Индикаторы как на панели (BRAND.md §7): 🟢 прибыль/BUY, 🔴 убыток/SELL, 🟠 единица, ⚠️ риск, ⏸ пауза.
UP = "🟢"
DOWN = "🔴"
UNIT = "🟠"
WARN = "⚠️"
PAUSE = "⏸"


@dataclass(frozen=True)
class Brand:
    """Брендинг, который база собирает из config и передаёт в рендереры фич.

    По умолчанию всё пусто — карточка остаётся полностью брендо-нейтральной.
    """

    name: str = ""            # config.BRAND, напр. "BinoDex App"
    slogan: str = ""          # config.SLOGAN
    mark: str = "◼"           # знак бренда в подвале
    unit_emoji: str = ""      # config.UNIT_EMOJI, напр. "🟠"
    risk_note: str = ""       # строка риска для экранов реального счёта

    def footer_html(self) -> str:
        """Подвал карточки: «◼ BinoDex App · Записывает всё. Не врёт никогда.»"""
        if not self.name:
            return ""
        base = f"<code>{html.escape(self.mark)} {html.escape(self.name)}</code>"
        if self.slogan:
            base += f" · <i>{html.escape(self.slogan)}</i>"
        return base

    def risk_line_html(self) -> str:
        return f"<i>{html.escape(self.risk_note)}</i>" if self.risk_note else ""


NEUTRAL = Brand()


# ── Telegram HTML ──────────────────────────────────────────────────────────

def label(text: str) -> str:
    """Служебная метка в стиле бортовой маркировки: капслок, моноширинный."""
    return f"<code>{html.escape(text.upper())}</code>"


def money(x: float, currency: str = "", signed: bool = True) -> str:
    """Денежная сумма моноширинным, с честным знаком (− для убытка, тем же весом)."""
    sign = ("+" if x > 0 else "−" if x < 0 else "") if signed else ("−" if x < 0 else "")
    body = f"{abs(x):,.2f}".replace(",", " ")
    tail = f" {currency}" if currency else ""
    return f"{sign}{body}{tail}"


def pct(x: float, signed: bool = True) -> str:
    """Проценты из доли (0.012 → +1.2%). 0 печатается как 0.0%, не ±."""
    body = f"{abs(x) * 100:.1f}%"
    if round(abs(x) * 100, 1) == 0:
        return "0.0%"
    sign = ("+" if x > 0 else "−") if signed else ("−" if x < 0 else "")
    return f"{sign}{body}"


def indicator(x: float) -> str:
    """Индикатор знака: 🟢 плюс, 🔴 минус, ничего для нуля."""
    return UP if x > 0 else DOWN if x < 0 else ""


# ── Mini App JSON ──────────────────────────────────────────────────────────

def role(x: float) -> str:
    """Семантическая роль цвета для SPA: up (зелёный) / down (красный) / flat (нейтр.)."""
    return "up" if x > 0 else "down" if x < 0 else "flat"


def money_cell(x: float, currency: str = "") -> dict:
    """Готовая ячейка суммы для таблиц Mini App: значение, роль цвета, строка показа."""
    return {"value": round(x, 2), "role": role(x), "display": money(x, currency)}


def pct_cell(x: float) -> dict:
    return {"value": x, "role": role(x), "display": pct(x)}
