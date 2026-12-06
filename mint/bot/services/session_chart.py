"""Render a session-summary chart image (matplotlib, headless).

Mirrors the reference end-of-session card: a price line over the whole session
with cycle markers (start / win / loss), a header (pair + direction + total
P&L + status), a top strip of per-cycle results (steps + P&L), a real price
ladder on the right, a legend and brand watermark. Dark theme, phone-friendly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

_BG = "#0b1220"
_PANEL = "#0e1830"
_GREEN = "#17c964"
_RED = "#f31260"
_BLUE = "#3b82f6"
_GRID = "#1b2742"
_TEXT = "#eef3fb"
_MUTE = "#8aa0c6"


@dataclass(slots=True)
class TradePoint:
    cycle: int
    step: int
    price: float      # settlement (close) price
    won: bool
    is_start: bool    # first step of a cycle
    pnl: float = 0.0  # account delta of this trade: +winnings on win, −stake on loss


_CHART_L = {
    "ru": {"up": "▲ ВВЕРХ", "down": "▼ ВНИЗ", "pair": "Торговая пара", "total": "Итог сессии",
           "done": "✓ Сессия завершена", "cycle": "Цикл",
           "l_start": "Старт цикла", "l_win": "Плюс", "l_lose": "Минус",
           "cyc": ("цикл", "цикла", "циклов"), "trd": ("сделка", "сделки", "сделок"),
           "stp": ("шаг", "шага", "шагов")},
    "en": {"up": "▲ UP", "down": "▼ DOWN", "pair": "Pair", "total": "Session result",
           "done": "✓ Session complete", "cycle": "Cycle",
           "l_start": "Cycle start", "l_win": "Win", "l_lose": "Loss",
           "cyc": ("cycle", "cycles", "cycles"), "trd": ("trade", "trades", "trades"),
           "stp": ("step", "steps", "steps")},
    "uk": {"up": "▲ ВГОРУ", "down": "▼ ВНИЗ", "pair": "Торгова пара", "total": "Підсумок сесії",
           "done": "✓ Сесію завершено", "cycle": "Цикл",
           "l_start": "Старт циклу", "l_win": "Плюс", "l_lose": "Мінус",
           "cyc": ("цикл", "цикли", "циклів"), "trd": ("угода", "угоди", "угод"),
           "stp": ("крок", "кроки", "кроків")},
}


def _plural_n(n: int, forms: tuple[str, str, str], lang: str) -> str:
    if lang == "en":
        return forms[0] if n == 1 else forms[2]
    if 11 <= n % 100 <= 14:
        return forms[2]
    d = n % 10
    if d == 1:
        return forms[0]
    if 2 <= d <= 4:
        return forms[1]
    return forms[2]


def render(
    out_path: str | Path,
    *,
    pair: str,
    direction: str,          # "up" / "down"
    total: float,
    cycles: list[float],     # per-cycle net P&L
    points: list[TradePoint],
    trades: int,
    lang: str = "en",
) -> str:
    L = _CHART_L.get(lang, _CHART_L["en"])
    out_path = str(out_path)
    prices = [p.price for p in points] or [0.0, 0.0]
    xs = list(range(len(prices)))
    win_total = total >= 0
    line_c = _GREEN if win_total else _RED

    fig, ax = plt.subplots(figsize=(9, 5), dpi=160)
    fig.patch.set_facecolor(_BG)
    ax.set_facecolor(_PANEL)

    ax.plot(xs, prices, color=line_c, linewidth=2.6, zorder=3, solid_capstyle="round")
    lo = min(prices)
    ax.fill_between(xs, prices, lo, color=line_c, alpha=0.13, zorder=2)

    for i, p in enumerate(points):
        if p.is_start:
            ax.scatter(i, p.price, s=52, color=_BLUE, edgecolors="white", linewidths=0.7, zorder=5)
        else:
            ax.scatter(i, p.price, s=44, color=_GREEN if p.won else _RED,
                       edgecolors="white", linewidths=0.6, zorder=5)

    for s in ax.spines.values():
        s.set_visible(False)
    ax.grid(color=_GRID, linewidth=0.6, alpha=0.7)
    ax.set_xticks([])
    # real price ladder on the RIGHT (no scientific offset)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _pos: f"{v:.5f}"))
    ax.tick_params(colors=_MUTE, labelsize=7.5, length=0)
    if len(prices) > 1 and max(prices) > min(prices):
        pad = (max(prices) - min(prices)) * 0.18
        ax.set_ylim(min(prices) - pad, max(prices) + pad)

    # ── header ──
    arrow = L["up"] if direction == "up" else L["down"]
    fig.text(0.035, 0.945, f"{L['pair']}  {pair}", color=_TEXT, fontsize=12.5, fontweight="bold")
    fig.text(0.035, 0.905, arrow, color=line_c, fontsize=10, fontweight="bold")
    fig.text(0.90, 0.945, f"{L['total']}  {total:+.2f}$", color=line_c, fontsize=13.5,
             fontweight="bold", ha="right")
    fig.text(0.90, 0.905, L["done"], color=_MUTE, fontsize=9, ha="right")
    fig.text(0.90, 0.875, f"{len(cycles)} {_plural_n(len(cycles), L['cyc'], lang)} · "
             f"{trades} {_plural_n(trades, L['trd'], lang)}", color=_MUTE, fontsize=8.5, ha="right")

    # ── top strip: per-cycle result, positioned above where the cycle begins ──
    starts = [i for i, p in enumerate(points) if p.is_start]
    denom = max(len(prices) - 1, 1)
    ax_l, ax_r = 0.06, 0.90  # must track subplots_adjust below
    for ci, pnl in enumerate(cycles):
        steps = sum(1 for p in points if p.cycle == ci + 1) or 1
        sx = starts[ci] if ci < len(starts) else 0
        fx = ax_l + (ax_r - ax_l) * (sx / denom)
        fx = min(fx, 0.86)
        fig.text(fx, 0.83, f"{L['cycle']} {ci+1}", color=_TEXT, fontsize=8.5, fontweight="bold")
        fig.text(fx, 0.805, f"{steps} {_plural_n(steps, L['stp'], lang)}", color=_MUTE, fontsize=7)
        fig.text(fx, 0.778, f"{pnl:+.2f}$", color=_GREEN if pnl >= 0 else _RED, fontsize=9, fontweight="bold")

    # ── legend + watermark + timestamp ──
    handles = [
        Line2D([0], [0], marker="o", color="none", markerfacecolor=_BLUE, markersize=7, label=L["l_start"]),
        Line2D([0], [0], marker="o", color="none", markerfacecolor=_GREEN, markersize=7, label=L["l_win"]),
        Line2D([0], [0], marker="o", color="none", markerfacecolor=_RED, markersize=7, label=L["l_lose"]),
    ]
    leg = ax.legend(handles=handles, loc="lower left", frameon=False, ncol=3,
                    fontsize=8, handletextpad=0.3, columnspacing=1.2, labelcolor=_MUTE)
    for t in leg.get_texts():
        t.set_color(_MUTE)
    fig.text(0.5, 0.022, "◆ MINT AUTOBOT", color=_MUTE, fontsize=9, ha="center", fontweight="bold", alpha=0.85)
    ts = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC")
    fig.text(0.965, 0.022, ts, color=_MUTE, fontsize=7, ha="right")

    fig.subplots_adjust(left=0.06, right=0.90, top=0.74, bottom=0.10)
    fig.savefig(out_path, facecolor=_BG)
    plt.close(fig)
    return out_path
