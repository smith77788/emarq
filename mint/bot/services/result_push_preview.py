"""Owner-only diagnostics for the synthetic lead result notification.

No renderer process, Telegram bot, recipients, provider data or scheduler state
are written. This displays synthetic sample fields, not the marketing caption.
"""
from datetime import datetime
from importlib.util import find_spec
from zoneinfo import ZoneInfo

from bot.services import push_dispatch, runtime_flags

_KYIV = ZoneInfo("Europe/Kyiv")
_SLOTS = {"morning": 0, "evening": 1}


def diagnose(slot: str, now: datetime | None = None) -> dict:
    if slot not in _SLOTS:
        return {"error": "Выбери утренний или вечерний пример"}
    halted = runtime_flags.pushes_halted()
    dispatcher = push_dispatch.enabled()
    legacy = runtime_flags.is_on("result")
    route = "halted" if halted else "dispatcher" if dispatcher else "legacy" if legacy else "off"
    diagnostic = {
        "mode": "synthetic_preview",
        "label": "Синтетический пример · не история сделок",
        "slot": slot,
        "route": route,
        "delivery_tested": False,
        "playwright_installed": find_spec("playwright") is not None,
    }
    try:
        from bot.services import result_shot_mobile as shot
    except (OSError, ValueError):
        return diagnostic | {"example": None, "assets_unavailable": True,
                             "missing_fonts": []}
    missing = [name for name in shot.RESULT_FONTS if not (shot.ASSETS / "binfonts" / name).is_file()]
    local = now if now is not None else datetime.now(_KYIV)
    base, quote, rows = shot._gen(int(local.strftime("%Y%m%d")), _SLOTS[slot], shot.CYCLES, local)
    return diagnostic | {
        "assets_unavailable": False,
        "missing_fonts": missing,
        "example": {
            "pair": f"{base}/{quote}",
            "cycles": len(rows),
            "simulated_total_cents": sum(round(row["profit"] * 100) for row in rows),
        },
    }
