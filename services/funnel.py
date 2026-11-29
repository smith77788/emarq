"""Warm-up funnel: which reminder (if any) a user should get next.

Path: /start → first DEMO session → pass demo levels → connect Bybit API → first deposit →
first real session. Each step is sent at most once, never at night, and not more often than
FUNNEL_MIN_GAP_H. The decision is a pure function so it is easy to test; bot/funnel.py
gathers the facts and sends the message.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import config

H = 3600

# Order matters: the first matching step wins.
STEPS = (
    "demo_complete",     # passed all 5 demo levels — celebrate + invite to the real account
    "first_real_trade",  # real account funded, but no real session yet
    "deposit_step",      # API key connected, balance below the first tier
    "go_real",           # passed at least one demo level, no real API key
    "next_level",        # started on demo but stopped before the next level
    "start_demo_24h",    # never launched autotrade, a day later
    "start_demo",        # never launched autotrade, shortly after /start
)

# Steps that celebrate an achievement are sent right away, without the anti-spam gap.
_NO_GAP = {"demo_complete"}


@dataclass
class Facts:
    age_s: float                    # since /start
    demo_sessions: int
    real_sessions: int
    demo_progress: int              # demo levels passed, 0..5
    has_real_api: bool
    api_age_s: float                # since the MAINNET key was connected (0 if none)
    real_balance: float             # cached MAINNET USDT
    idle_s: float                   # since the last session finished (or since /start)
    running: bool                   # a session is running right now
    sent: set[str] = field(default_factory=set)
    since_last_sent_s: float = 1e12
    opted_out: bool = False


def _wants(step: str, f: Facts) -> bool:
    funded = f.real_balance >= config.LEVELS[0].min_deposit
    total_levels = len(config.LEVELS)
    if step == "demo_complete":
        return f.demo_progress >= total_levels and not f.has_real_api
    if step == "first_real_trade":
        return f.has_real_api and funded and f.real_sessions == 0 and f.api_age_s >= 0.5 * H
    if step == "deposit_step":
        return f.has_real_api and not funded and f.api_age_s >= 1 * H
    if step == "go_real":
        return 1 <= f.demo_progress < total_levels and not f.has_real_api and f.idle_s >= 2 * H
    if step == "next_level":
        return (f.demo_sessions > 0 and f.demo_progress < total_levels and not f.has_real_api
                and f.idle_s >= 6 * H)
    if step == "start_demo_24h":
        return f.demo_sessions == 0 and f.age_s >= 24 * H
    if step == "start_demo":
        return f.demo_sessions == 0 and f.age_s >= 0.5 * H
    return False


def next_step(f: Facts, local_hour: int) -> str | None:
    if f.opted_out or f.running:
        return None
    start, end = config.FUNNEL_QUIET_HOURS
    night = local_hour >= start or local_hour < end
    for step in STEPS:
        if step in f.sent or not _wants(step, f):
            continue
        if step not in _NO_GAP and (night or f.since_last_sent_s < config.FUNNEL_MIN_GAP_H * H):
            return None
        return step
    return None


def progress_bar(passed: int, total: int | None = None) -> str:
    total = total or len(config.LEVELS)
    return "✅" * passed + "▫️" * max(0, total - passed)
