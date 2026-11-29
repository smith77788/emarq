"""PNG generation: session PROFIT card, level banners, signal charts and deposit QR codes."""
from __future__ import annotations

import io
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402
import mplfinance as mpf  # noqa: E402
import pandas as pd  # noqa: E402
import qrcode  # noqa: E402
from qrcode.image.pil import PilImage  # noqa: E402

import config  # noqa: E402

BG = config.COLORS["bg"]
CARD = config.COLORS["card"]
MINT = config.COLORS["mint"]
RED = config.COLORS["red"]
TEXT = config.COLORS["text"]
MUTED = config.COLORS["muted"]
GOLD = config.COLORS["gold"]
BLUE = "#4c8dff"
FONT = "DejaVu Sans"
MONO = "DejaVu Sans Mono"


def _to_png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def _panel(ax, x, y, w, h, color=CARD, radius=0.02, alpha=1.0, edge=None):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={radius}",
                                linewidth=1 if edge else 0, edgecolor=edge or color,
                                facecolor=color, alpha=alpha, transform=ax.transAxes))


def _money(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}{abs(v):,.2f}$"


# --------------------------------------------------------------- PROFIT card
def profit_card(*, pnl: float, pair: str, direction: str, cycles: list[dict], level_name: str,
                start_balance: float, mode_label: str, when: datetime | None = None) -> bytes:
    """
    cycles: [{"cycle": 1, "trades": [{"pnl": 1.2}, ...]}, ...]
    The equity line walks through every trade; blue dots mark the start of each cycle.
    """
    when = when or datetime.now(timezone.utc)
    fig = plt.figure(figsize=(8, 8.6), facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)

    # glow in the top-right corner
    for r, a in ((0.55, 0.05), (0.38, 0.06), (0.22, 0.07)):
        ax.add_patch(plt.Circle((0.95, 0.95), r, color=MINT if pnl >= 0 else RED, alpha=a,
                                transform=ax.transAxes))

    _panel(ax, 0.045, 0.945, 0.035, 0.032, MINT, 0.006)
    ax.text(0.0625, 0.961, "M", color=BG, fontsize=11, fontweight="bold", ha="center", va="center", family=MONO)
    ax.text(0.095, 0.961, "MINT AUTOBOT", color=TEXT, fontsize=10, va="center", family=MONO, fontweight="bold")
    ax.text(0.95, 0.961, mode_label, color=MUTED, fontsize=9, va="center", ha="right", family=MONO)

    ax.text(0.05, 0.895, "РЕЗУЛЬТАТ СЕССИИ", color=MINT, fontsize=10, family=MONO, fontweight="bold")
    title = "PROFIT" if pnl >= 0 else "LOSS"
    ax.text(0.045, 0.80, title, color="#e9fff5" if pnl >= 0 else "#ffe9e9", fontsize=58,
            fontweight="bold", family=FONT, va="center")
    ax.text(0.95, 0.825, _money(pnl), color=MINT if pnl >= 0 else RED, fontsize=30,
            fontweight="bold", ha="right", va="center", family=MONO)
    arrow = "▲ LONG" if direction == "buy" else "▼ SHORT"
    ax.text(0.95, 0.772, f"{pair}  ·  {arrow}", color=MUTED, fontsize=10, ha="right", family=MONO)

    # chart panel
    _panel(ax, 0.045, 0.285, 0.91, 0.45, "#121926", 0.02, edge="#222c3d")
    n_trades = sum(len(c["trades"]) for c in cycles)
    ax.text(0.07, 0.705, "ГРАФИК СЕССИИ", color=MUTED, fontsize=8.5, family=MONO)
    ax.text(0.93, 0.705, f"{len(cycles)} циклов · {n_trades} сделок", color=MUTED, fontsize=8.5,
            ha="right", family=MONO)

    eq_ax = fig.add_axes([0.08, 0.31, 0.76, 0.34], facecolor="#121926")
    xs, ys, colors, starts = [0], [start_balance], [BLUE], [0]
    bal = start_balance
    for c in cycles:
        for i, t in enumerate(c["trades"]):
            bal += float(t.get("pnl") or 0)
            xs.append(len(xs))
            ys.append(bal)
            colors.append(MINT if (t.get("pnl") or 0) >= 0 else RED)
        starts.append(len(xs) - 1)
    line_color = MINT if pnl >= 0 else RED
    eq_ax.plot(xs, ys, color=line_color, linewidth=2.2, zorder=2)
    eq_ax.fill_between(xs, ys, min(ys) - (max(ys) - min(ys) or 1) * 0.15, color=line_color, alpha=0.10, zorder=1)
    eq_ax.scatter(xs, ys, c=colors, s=38, zorder=3, edgecolors="#121926", linewidths=1.2)
    eq_ax.yaxis.tick_right()
    eq_ax.tick_params(colors=MUTED, labelsize=7.5, length=0)
    eq_ax.set_xticks([])
    for side in ("top", "left", "bottom", "right"):
        eq_ax.spines[side].set_visible(False)
    eq_ax.grid(axis="y", color="#222c3d", linewidth=0.6)
    span = max(ys) - min(ys) or max(1.0, abs(ys[0]) * 0.001)
    eq_ax.set_ylim(min(ys) - span * 0.25, max(ys) + span * 0.25)
    eq_ax.set_xlim(-0.3, max(1, len(xs) - 1) + 0.3)
    # cycle column labels
    for idx, c in enumerate(cycles):
        x0 = starts[idx]
        x1 = starts[idx + 1]
        mid = (x0 + x1) / 2
        eq_ax.text(mid, 1.02, f"Цикл {c['cycle']}", transform=eq_ax.get_xaxis_transform(), color=TEXT,
                   fontsize=7.5, ha="center", family=MONO)
        eq_ax.text(mid, 0.965, f"{len(c['trades'])} сделка" if len(c['trades']) == 1 else
                   f"{len(c['trades'])} сделки", transform=eq_ax.get_xaxis_transform(), color=MUTED,
                   fontsize=6.5, ha="center", family=MONO)
        if idx:
            eq_ax.axvline(x0, color="#222c3d", linewidth=0.8, zorder=0)

    # per-cycle result boxes
    k = max(1, len(cycles))
    gap = 0.012
    w = (0.91 - gap * (k - 1)) / k
    for i, c in enumerate(cycles):
        cp = sum(float(t.get("pnl") or 0) for t in c["trades"])
        x = 0.045 + i * (w + gap)
        _panel(ax, x, 0.17, w, 0.085, "#121926", 0.012, edge="#222c3d")
        ax.text(x + 0.015, 0.232, f"Цикл {c['cycle']}", color=MUTED, fontsize=7.5, family=MONO)
        ax.text(x + 0.015, 0.192, _money(cp), color=MINT if cp >= 0 else RED, fontsize=11,
                fontweight="bold", family=MONO)

    ax.scatter([0.055], [0.135], c=BLUE, s=22, transform=ax.transAxes)
    ax.text(0.068, 0.135, "старт цикла", color=MUTED, fontsize=7.5, va="center", family=MONO)
    ax.scatter([0.19], [0.135], c=MINT, s=22, transform=ax.transAxes)
    ax.text(0.203, 0.135, "плюс", color=MUTED, fontsize=7.5, va="center", family=MONO)
    ax.scatter([0.26], [0.135], c=RED, s=22, transform=ax.transAxes)
    ax.text(0.273, 0.135, "минус", color=MUTED, fontsize=7.5, va="center", family=MONO)
    ax.text(0.95, 0.135, f"Стратегия: {level_name}", color=MUTED, fontsize=7.5, va="center",
            ha="right", family=MONO)

    ax.plot([0.045, 0.955], [0.095, 0.095], color="#222c3d", linewidth=0.8, transform=ax.transAxes)
    ax.text(0.05, 0.065, "◆ MINT AUTOBOT", color=MUTED, fontsize=7.5, family=MONO)
    ax.text(0.95, 0.065, when.strftime("%d.%m.%Y · %H:%M UTC"), color=MUTED, fontsize=7.5,
            ha="right", family=MONO)
    return _to_png(fig)


# ------------------------------------------------------------- level banner
def level_banner(level: config.Level, stake: float, expiration: str, mode_label: str) -> bytes:
    fig = plt.figure(figsize=(8, 4.2), facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    for r, a in ((0.6, 0.05), (0.4, 0.06)):
        ax.add_patch(plt.Circle((0.8, 0.4), r, color=MINT, alpha=a, transform=ax.transAxes))
    _panel(ax, 0.045, 0.86, 0.04, 0.075, MINT, 0.008)
    ax.text(0.065, 0.897, "M", color=BG, fontsize=11, fontweight="bold", ha="center", va="center", family=MONO)
    ax.text(0.1, 0.897, "MINT AUTOBOT", color=TEXT, fontsize=10, va="center", family=MONO, fontweight="bold")
    ax.text(0.05, 0.74, f"{mode_label} · {level.id} / {len(config.LEVELS)}", color=MINT, fontsize=10,
            family=MONO, fontweight="bold")
    ax.text(0.045, 0.53, f"LEVEL {level.id}", color="#f2fff9", fontsize=50, fontweight="bold",
            va="center", family=FONT)
    ax.text(0.05, 0.34, f"{level.name} · ${stake:,.0f} · {expiration}", color=MUTED, fontsize=11, family=MONO)
    _panel(ax, 0.05, 0.12, 0.2, 0.1, MINT, 0.04)
    ax.text(0.15, 0.17, f"RISK {level.risk_pct:g}%", color=BG, fontsize=10, ha="center", va="center",
            fontweight="bold", family=MONO)
    # glowing bars = levels
    palette = ["#2ee59d", "#36c2ff", "#a46bff", "#f5c451", "#ff4d4f"]
    for i in range(len(config.LEVELS)):
        h = 0.18 + i * 0.13
        x = 0.56 + i * 0.08
        active = i < level.id
        ax.add_patch(FancyBboxPatch((x, 0.1), 0.055, h, boxstyle="round,pad=0,rounding_size=0.01",
                                    facecolor=palette[i], alpha=0.95 if active else 0.18,
                                    edgecolor=palette[i], linewidth=1.5, transform=ax.transAxes))
        if active:
            ax.add_patch(FancyBboxPatch((x - 0.01, 0.09), 0.075, h + 0.02,
                                        boxstyle="round,pad=0,rounding_size=0.015", facecolor=palette[i],
                                        alpha=0.12, linewidth=0, transform=ax.transAxes))
    ax.text(0.56 + (level.id - 1) * 0.08 + 0.0275, 0.1 + 0.18 + (level.id - 1) * 0.13 + 0.06, "♛",
            color=GOLD, fontsize=22, ha="center", va="center")
    return _to_png(fig)


def session_banner(pair: str, stake: float, expiration: str, level: config.Level) -> bytes:
    import math
    fig = plt.figure(figsize=(8, 4.2), facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_axis_off()
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    # square inset for the stopwatch so the circle stays round
    cax = fig.add_axes([0.56, 0.08, 0.84 * 4.2 / 8, 0.84])
    cax.set_axis_off()
    cax.set_xlim(-1.15, 1.15)
    cax.set_ylim(-1.15, 1.15)
    cax.set_aspect("equal")
    cax.add_patch(plt.Circle((0, 0), 1.1, color=MINT, alpha=0.06))
    cax.add_patch(plt.Circle((0, 0), 0.95, fill=False, edgecolor=MINT, linewidth=5, alpha=0.9))
    for k in range(60):
        a = k / 60 * 2 * math.pi
        r0 = 0.72 if k % 5 == 0 else 0.8
        cax.plot([r0 * math.cos(a), 0.86 * math.cos(a)], [r0 * math.sin(a), 0.86 * math.sin(a)],
                 color=MINT, alpha=0.8, linewidth=1.6 if k % 5 == 0 else 0.8)
    cax.plot([0, 0.45], [0, 0.55], color=TEXT, linewidth=3, solid_capstyle="round")
    cax.add_patch(plt.Circle((0, 0), 0.06, color=TEXT))
    cax.add_patch(FancyBboxPatch((-0.12, 0.97), 0.24, 0.12, boxstyle="round,pad=0,rounding_size=0.03",
                                 color=MINT))
    _panel(ax, 0.045, 0.86, 0.04, 0.075, MINT, 0.008)
    ax.text(0.065, 0.897, "M", color=BG, fontsize=11, fontweight="bold", ha="center", va="center", family=MONO)
    ax.text(0.1, 0.897, "MINT AUTOBOT", color=TEXT, fontsize=10, va="center", family=MONO, fontweight="bold")
    ax.text(0.05, 0.74, "LIVE SESSION", color=MINT, fontsize=10, family=MONO, fontweight="bold")
    ax.text(0.045, 0.6, "IN THE", color="#f2fff9", fontsize=36, fontweight="bold", va="center")
    ax.text(0.045, 0.44, "MARKET", color="#f2fff9", fontsize=36, fontweight="bold", va="center")
    ax.text(0.05, 0.3, f"{pair} · {expiration} cycles · {level.name}", color=MUTED, fontsize=10, family=MONO)
    _panel(ax, 0.05, 0.12, 0.14, 0.1, MINT, 0.04)
    ax.text(0.12, 0.17, "STOP", color=BG, fontsize=10, ha="center", va="center", fontweight="bold", family=MONO)
    return _to_png(fig)


# -------------------------------------------------------------- signal chart
def signal_chart(df: pd.DataFrame, pair: str, direction: str, entry: float, tp: float, sl: float) -> bytes:
    data = df.tail(80)[["open", "high", "low", "close", "volume"]].copy()
    data.index = data.index.tz_convert(None) if data.index.tz is not None else data.index
    mc = mpf.make_marketcolors(up=MINT, down=RED, edge="inherit", wick="inherit", volume="inherit")
    style = mpf.make_mpf_style(marketcolors=mc, facecolor=BG, figcolor=BG, edgecolor="#222c3d",
                               gridcolor="#1d2535", gridstyle="-", rc={"axes.labelcolor": MUTED,
                                                                       "xtick.color": MUTED,
                                                                       "ytick.color": MUTED,
                                                                       "font.family": FONT})
    adds = [mpf.make_addplot(df.tail(80)["ma50"].values, color="#f5c451", width=1.1),
            mpf.make_addplot(df.tail(80)["ma200"].values, color="#4c8dff", width=1.1)]
    fig, axes = mpf.plot(data, type="candle", style=style, addplot=adds, returnfig=True, figsize=(8, 4.4),
                         hlines=dict(hlines=[entry, tp, sl], colors=[TEXT, MINT, RED],
                                     linestyle=["-", "--", "--"], linewidths=[0.9, 0.9, 0.9]),
                         tight_layout=False, ylabel="", datetime_format="%d.%m", xrotation=0)
    ax = axes[0]
    arrow = "▲ BUY" if direction == "buy" else "▼ SELL"
    fig.subplots_adjust(top=0.9)
    fig.text(0.02, 0.95, f"{pair} · {arrow}", color=TEXT, fontsize=12, fontweight="bold", va="center")
    fig.text(0.98, 0.95, "MA50 ━ ", color=GOLD, fontsize=9, ha="right", va="center")
    fig.text(0.86, 0.95, "MA200 ━ ", color=BLUE, fontsize=9, ha="right", va="center")
    fig.text(0.70, 0.95, "TP ┅  SL ┅", color=MUTED, fontsize=9, ha="right", va="center")
    return _to_png(fig)


# ---------------------------------------------------------------------- QR
def qr_png(text: str) -> bytes:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(image_factory=PilImage, fill_color="black", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
