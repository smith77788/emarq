"""FastAPI REST API for the Telegram Mini App + static SPA hosting.

Every /api request is authenticated with Telegram WebApp ``initData`` (HMAC-SHA256
with the bot token), sent by the SPA in the ``X-Telegram-Init-Data`` header.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
from database import db
from features import integration
from services import autotrader as at
from services import chart_generator as charts
from services import market_data as md
from services.market_data import ExchangeError, market

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="BLACKBOX API", docs_url=None, redoc_url=None)
app.state.bot = None  # set by run.py


@app.exception_handler(at.TradeError)
async def trade_error_handler(_req: Request, exc: at.TradeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ExchangeError)
async def exchange_error_handler(_req: Request, exc: ExchangeError):
    return JSONResponse({"detail": str(exc)}, status_code=502)


# ---------------------------------------------------------------------- auth
def verify_init_data(init_data: str, max_age: int = 86400) -> dict:
    if not config.BOT_TOKEN:
        raise HTTPException(503, "BOT_TOKEN is not configured")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        raise HTTPException(401, "Нет подписи Telegram")
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise HTTPException(401, "Неверная подпись Telegram")
    if max_age and time.time() - int(pairs.get("auth_date", "0")) > max_age:
        raise HTTPException(401, "Сессия Mini App устарела, откройте её заново")
    try:
        return json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise HTTPException(401, "Некорректные данные пользователя") from exc


async def current_user(x_telegram_init_data: str = Header(default=""),
                       x_dev_uid: str = Header(default="")) -> dict:
    if x_telegram_init_data:
        tg = verify_init_data(x_telegram_init_data)
        uid = int(tg.get("id", 0))
        if not uid:
            raise HTTPException(401, "Нет пользователя")
        user, _ = await db.create_user(uid, tg.get("username"), tg.get("first_name"))
        return user
    # DEV_MODE lets a raw X-Dev-Uid header impersonate any user — only ever allowed on a
    # local build with no bot token configured, never on a real (production) deployment.
    if config.DEV_MODE and not config.BOT_TOKEN and x_dev_uid.isdigit():
        user, _ = await db.create_user(int(x_dev_uid), "dev", "Developer")
        return user
    raise HTTPException(401, "Откройте приложение из Telegram")


def ping_pin(user_id: int) -> None:
    try:
        from bot.handlers import schedule_pin_update
        asyncio.create_task(schedule_pin_update(user_id))
    except Exception:  # noqa: BLE001 - bot may be disabled
        pass


# -------------------------------------------------------------------- models
class ModeIn(BaseModel):
    mode: str


class SettingsIn(BaseModel):
    lang: str | None = None
    timezone: str | None = None
    theme: str | None = None
    level: int | None = None
    expiration: str | None = None
    public_profile: bool | None = None
    nickname: str | None = Field(default=None, max_length=24)
    notifications: bool | None = None
    sound: bool | None = None
    onboarding: bool | None = None       # show the tour again
    onboarding_done: bool | None = None
    assistants: bool | None = None       # tooltips / hints
    pyramiding: bool | None = None       # add to winners only (DEMO autotrade)


class KeysIn(BaseModel):
    mode: str
    api_key: str = Field(min_length=8, max_length=128)
    api_secret: str = Field(min_length=8, max_length=128)


class TradeIn(BaseModel):
    pair: str
    side: str
    amount: float = Field(gt=0)
    expiration: str | None = None
    level: int | None = None


class SupportIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    category: str | None = Field(default=None, max_length=64)


class PrefsIn(BaseModel):
    mode: str | None = None
    digest_time: str | None = None
    timezone: str | None = Field(default=None, max_length=64)
    tilt_lock_hours: int | None = Field(default=None, ge=0, le=72)


class RiskAnswersIn(BaseModel):
    answers: dict[str, str]


class ShadowAnswerIn(BaseModel):
    answer: str = Field(max_length=32)


class EnrollIn(BaseModel):
    enabled: bool


class EventPrefsIn(BaseModel):
    enabled: bool | None = None
    action: str | None = Field(default=None, max_length=16)
    min_impact: str | None = Field(default=None, max_length=8)


# ------------------------------------------------------------------- helpers
def level_dict(lv: config.Level) -> dict:
    return {"id": lv.id, "code": lv.code, "name": lv.name, "emoji": lv.emoji, "risk_pct": lv.risk_pct,
            "tp_pct": lv.tp_pct, "sl_pct": lv.sl_pct, "cycles": lv.cycles, "leverage": lv.leverage,
            "min_deposit": lv.min_deposit, "tier": lv.tier, "tier_emoji": lv.tier_emoji,
            "tier_bonus": lv.tier_bonus, "tagline": lv.tagline}


def trade_dict(t: dict) -> dict:
    keep = ("id", "mode", "pair", "side", "stake", "qty", "leverage", "entry", "tp", "sl", "exit_price", "pnl",
            "pnl_pct", "status", "source", "session_id", "cycle", "leader_id", "close_reason", "opened_at",
            "expires_at", "closed_at", "init_sl", "risk_usd", "be_moved", "parent_id")
    return {k: t.get(k) for k in keep}


async def user_payload(user: dict) -> dict:
    user = await db.get_user(user["id"]) or user
    mode = user["mode"]
    balance = await at.get_balance(user, mode)
    locked = await at.locked_margin(user["id"], mode)
    wheel_wait = max(0, int(user["last_wheel_at"] + config.WHEEL_COOLDOWN_HOURS * 3600 - time.time()))
    bot_name = ""
    try:
        from bot.handlers import bot_username
        bot_name = bot_username()
    except Exception:  # noqa: BLE001
        pass
    return {
        "id": user["id"], "username": user.get("username"), "first_name": user.get("first_name"),
        "nickname": user.get("nickname"), "mode": mode, "balance": balance, "available": round(balance - locked, 2),
        "demo_balance": round(float(user["demo_balance"]), 2), "real_balance": user["real_balance"],
        "mints": user["mints"], "level": user["level"], "unlocked": await at.unlocked_levels(user, mode),
        "demo_progress": user["demo_progress"], "expiration": user["expiration"], "lang": user["lang"],
        "timezone": user["timezone"], "theme": user["theme"], "settings": user["settings"],
        "public_profile": bool(user["public_profile"]), "api": await db.api_key_status(user["id"]),
        "unread": await db.unread_count(user["id"]), "wheel_wait": wheel_wait,
        "stats": await db.user_stats(user["id"], mode=mode), "running": at.is_running(user["id"]),
        "referrals": await db.count_referrals(user["id"]),
        "ref_link": f"https://t.me/{bot_name}?start=ref_{user['id']}" if bot_name else "",
        "feed": market.source,
        "risk": await at.risk_state(user, mode, balance),
    }


# ---------------------------------------------------------------- endpoints
@app.get("/api/health")
async def health():
    return {"ok": True, "feed": market.source, "time": time.time()}


@app.get("/api/config")
async def get_config():
    return {
        "brand": config.BRAND, "pairs": config.PAIRS, "timeframes": config.TIMEFRAMES,
        "levels": [level_dict(lv) for lv in config.LEVELS], "expirations": list(config.EXPIRATIONS),
        "modes": [{"id": m, "label": config.MODE_LABELS[m]} for m in config.MODES],
        "networks": [{"id": k, "label": v["label"]} for k, v in config.DEPOSIT_NETWORKS.items()],
        "packages": config.MINT_PACKAGES, "wheel": config.WHEEL_SECTORS,
        "support": config.SUPPORT_USERNAME, "max_stake_pct": config.MANUAL_MAX_STAKE_PCT,
        "min_order": config.MIN_ORDER_USD,
    }


@app.get("/api/user")
async def get_user(user: dict = Depends(current_user)):
    return await user_payload(user)


@app.post("/api/user/mode")
async def set_mode(body: ModeIn, user: dict = Depends(current_user)):
    if body.mode not in config.MODES:
        raise HTTPException(400, "Неизвестный режим")
    if at.is_running(user["id"]):
        raise HTTPException(409, "Дождитесь окончания автотрейд-сессии")
    if body.mode != config.MODE_DEMO and not await db.get_api_keys(user["id"], body.mode):
        raise HTTPException(400, f"Сначала подключите API-ключ Bybit {config.MODE_LABELS[body.mode]}")
    await db.update_user(user["id"], mode=body.mode)
    if body.mode != config.MODE_DEMO:
        await at.get_balance(await db.get_user(user["id"]), body.mode, refresh=True)
    ping_pin(user["id"])
    return await user_payload(user)


@app.post("/api/user/settings")
async def set_settings(body: SettingsIn, user: dict = Depends(current_user)):
    fields: dict[str, Any] = {}
    if body.lang in ("ru", "en"):
        fields["lang"] = body.lang
    if body.timezone:
        fields["timezone"] = body.timezone[:40]
    if body.theme in ("dark", "oled", "light"):
        fields["theme"] = body.theme
    if body.expiration in config.EXPIRATIONS:
        fields["expiration"] = body.expiration
    if body.level is not None:
        if body.level > await at.unlocked_levels(user):
            raise HTTPException(400, "Этот уровень ещё не открыт")
        fields["level"] = int(body.level)
    if body.public_profile is not None:
        fields["public_profile"] = int(body.public_profile)
    if body.nickname is not None:
        fields["nickname"] = body.nickname.strip() or None
    if fields:
        await db.update_user(user["id"], **fields)
    extra = {k: v for k, v in body.model_dump().items()
             if k in ("notifications", "sound", "onboarding_done", "assistants", "pyramiding") and v is not None}
    if body.onboarding:
        extra["onboarding_done"] = False
    if extra:
        await db.update_settings(user["id"], **extra)
    return await user_payload(user)


@app.post("/api/balance/refresh")
async def refresh_balance(user: dict = Depends(current_user)):
    out = {"demo": round(float(user["demo_balance"]), 2)}
    for mode in (config.MODE_TESTNET, config.MODE_MAINNET):
        if await db.get_api_keys(user["id"], mode):
            out[mode] = await at.get_balance(user, mode, refresh=True)
    ping_pin(user["id"])
    return {"balances": out, "user": await user_payload(user)}


@app.get("/api/risk")
async def risk(user: dict = Depends(current_user)):
    rs = await at.risk_state(user, user["mode"])
    open_risk = sum(at.trade_risk(t) for t in await db.open_trades(user["id"], user["mode"]))
    return {**rs, "open_risk": round(open_risk, 2),
            "limits": {"max_risk_pct": config.MAX_RISK_PCT, "max_leverage": config.MAX_LEVERAGE,
                       "max_open_risk_pct": config.MAX_OPEN_RISK_PCT, "daily_loss_pct": config.DAILY_LOSS_LIMIT_PCT,
                       "halve_at_pct": config.DRAWDOWN_HALVE_PCT, "kill_pct": config.KILL_SWITCH_PCT,
                       "atr_percentile": config.ATR_PERCENTILE_LIMIT, "correlation": config.CORRELATION_LIMIT}}


@app.post("/api/risk/reset-kill")
async def reset_kill(user: dict = Depends(current_user)):
    await at.reset_kill_switch(user["id"], user["mode"])
    await db.add_notification(user["id"], f"Kill switch сброшен вручную ({config.MODE_LABELS[user['mode']]})", "account")
    return await user_payload(user)


@app.get("/api/funding")
async def funding():
    """Market-neutral scanner: funding carry of each perpetual (long spot + short perp when funding > 0)."""
    rows = await market.funding_rates()
    for r in rows:
        r["side"] = "long spot + short perp" if r["rate"] > 0 else "short spot (margin) + long perp"
        # 4 taker legs (open + close, spot + perp) ~0.22% per round trip; assume one rotation a month
        r["net_apr"] = round(abs(r["apr"]) - 0.22 * 12, 2)
    return {"rates": rows, "note": "Ставки фандинга меняются каждые несколько часов; доходность не гарантирована."}


@app.post("/api/demo/reset")
async def reset_demo(user: dict = Depends(current_user)):
    if await db.open_trades(user["id"], config.MODE_DEMO):
        raise HTTPException(400, "Сначала закройте открытые демо-позиции")
    await db.update_user(user["id"], demo_balance=config.DEMO_START_BALANCE)
    await at.reset_kill_switch(user["id"], config.MODE_DEMO)
    ping_pin(user["id"])
    return await user_payload(user)


# --------------------------------------------------------------- API keys
@app.post("/api/keys")
async def save_keys(body: KeysIn, user: dict = Depends(current_user)):
    if body.mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Ключи нужны только для TESTNET или MAINNET")
    keys = (body.api_key.strip(), body.api_secret.strip())
    info = await md.validate_keys(body.mode, keys)
    if info.get("withdraw"):
        raise HTTPException(400, "У ключа включено право Withdraw (вывод средств). В целях безопасности "
                                 "создайте ключ БЕЗ права вывода и попробуйте снова.")
    if info.get("read_only"):
        raise HTTPException(400, "Ключ только для чтения. Нужны права «Чтение и запись» для торговли.")
    await db.save_api_keys(user["id"], body.mode, *keys, info={k: v for k, v in info.items() if k != "balance"})
    await db.set_real_balance(user["id"], body.mode, info.get("balance", 0))
    await db.add_notification(user["id"], f"🔑 API-ключ Bybit {config.MODE_LABELS[body.mode]} подключён", "account")
    if body.mode == config.MODE_MAINNET:
        await at.get_balance(await db.get_user(user["id"]), body.mode, refresh=True)
    return {"ok": True, "balance": info.get("balance", 0), "user": await user_payload(user)}


@app.delete("/api/keys/{mode}")
async def delete_keys(mode: str, user: dict = Depends(current_user)):
    if await db.open_trades(user["id"], mode):
        raise HTTPException(400, "Сначала закройте открытые позиции этого счёта")
    await db.delete_api_keys(user["id"], mode)
    if user["mode"] == mode:
        await db.update_user(user["id"], mode=config.MODE_DEMO)
        ping_pin(user["id"])
    return await user_payload(user)


@app.get("/api/deposit-networks")
async def deposit_networks(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(current_user)):
    """Networks Bybit actually offers for USDT deposits on this account (falls back to the full list)."""
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Доступно только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    nets = await md.available_deposit_networks(mode, keys)
    if not nets:
        nets = [{"id": k, "label": v["label"], "min": 0, "confirmations": None}
                for k, v in config.DEPOSIT_NETWORKS.items()]
        verified = False
    else:
        verified = True
    return {"networks": nets, "verified": verified}


@app.get("/api/deposit/funding")
async def deposit_funding(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(current_user)):
    """How much USDT is waiting in the Funding wallet (on-chain deposits land there first)."""
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Доступно только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    funding = await md.fetch_funding_balance(mode, keys)
    return {"funding": round(funding, 4), "unified": await at.get_balance(user, mode, refresh=True)}


@app.post("/api/deposit/sync")
async def deposit_sync(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(current_user)):
    """Move any deposited USDT from Funding to the Unified Trading account, then refresh the balance."""
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Доступно только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    funding = await md.fetch_funding_balance(mode, keys)
    moved = 0.0
    if funding >= 0.01:
        await md.transfer_funding_to_unified(mode, keys, round(funding, 4))
        moved = round(funding, 4)
        await db.add_notification(user["id"], f"💸 Переведено {moved:.2f} USDT из Funding в Unified Trading "
                                              f"({config.MODE_LABELS[mode]}) — доступно для торговли", "account")
    balance = await at.get_balance(user, mode, refresh=True)
    ping_pin(user["id"])
    return {"moved": moved, "balance": balance, "user": await user_payload(user)}


@app.get("/api/deposit-address")
async def deposit_address(network: str = Query("TRC20"), mode: str = Query(config.MODE_MAINNET),
                          user: dict = Depends(current_user)):
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Депозит доступен только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    addr = await md.fetch_deposit_address(mode, keys, network)
    if not addr.get("address"):
        raise HTTPException(502, "Bybit не вернул адрес для этой сети")
    png = await asyncio.to_thread(charts.qr_png, addr["address"])
    addr["qr"] = "data:image/png;base64," + base64.b64encode(png).decode()
    return addr


# ------------------------------------------------------------- market data
@app.get("/api/tickers")
async def tickers():
    return {"tickers": await market.tickers(), "feed": market.source}


@app.get("/api/candles")
async def candles(pair: str = Query("BTC/USDT"), tf: str = Query("1m"), limit: int = Query(300, ge=50, le=1000),
                  before: int | None = Query(None, description="unix seconds; return bars ending before this time")):
    if pair not in config.PAIRS:
        raise HTTPException(400, "Неизвестная пара")
    if tf not in config.TIMEFRAMES:
        raise HTTPException(400, "Неизвестный таймфрейм")
    df = await market.frame(pair, tf, limit, end_ts=float(before) if before else None)
    rows = []
    for ts, r in df.iterrows():
        rows.append({"time": int(ts.timestamp()), "open": r["open"], "high": r["high"], "low": r["low"],
                     "close": r["close"], "volume": r["volume"],
                     "ma50": None if r["ma50"] != r["ma50"] else round(float(r["ma50"]), 8),
                     "ma200": None if r["ma200"] != r["ma200"] else round(float(r["ma200"]), 8),
                     "rsi": None if r["rsi"] != r["rsi"] else round(float(r["rsi"]), 2)})
    return {"pair": pair, "tf": tf, "candles": rows, "feed": market.source}


@app.get("/api/signal")
async def signal(pair: str = Query("BTC/USDT")):
    if pair not in config.PAIRS:
        raise HTTPException(400, "Неизвестная пара")
    return (await market.analyze(pair)).as_dict()


# ----------------------------------------------------------------- trading
@app.post("/api/trade")
async def place_trade(body: TradeIn, user: dict = Depends(current_user)):
    level = body.level or user["level"]
    trade = await at.open_trade(user["id"], pair=body.pair, side=body.side.lower(), level_id=level,
                                expiration=body.expiration or user["expiration"], source="manual",
                                stake=body.amount)
    ping_pin(user["id"])
    return {"trade": trade_dict(trade), "user": await user_payload(user)}


@app.post("/api/trade/{trade_id}/close")
async def close_trade(trade_id: int, user: dict = Depends(current_user)):
    trade = await at.close_trade(user["id"], trade_id, "manual")
    return {"trade": trade_dict(trade), "user": await user_payload(user)}


@app.get("/api/trades/open")
async def trades_open(user: dict = Depends(current_user)):
    return {"trades": [trade_dict(t) for t in await db.open_trades(user["id"])]}


@app.get("/api/trades/history")
async def trades_history(limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0),
                         mode: str | None = Query(None), user: dict = Depends(current_user)):
    rows = await db.trade_history(user["id"], mode, limit, offset)
    return {"trades": [trade_dict(t) for t in rows], "stats": await db.user_stats(user["id"], mode=mode)}


# -------------------------------------------------------------- autotrade
@app.post("/api/autotrade/start")
async def autotrade_start(user: dict = Depends(current_user)):
    bot = app.state.bot
    if bot is None:
        raise HTTPException(503, "Бот не запущен")
    from bot.handlers import launch_autotrade
    await at.preflight(await db.get_user(user["id"]))
    chat_id = user.get("chat_id") or user["id"]
    asyncio.create_task(launch_autotrade(bot, chat_id, user["id"]))
    return {"ok": True, "message": "Сессия запускается — следите за ходом в чате с ботом"}


@app.post("/api/autotrade/stop")
async def autotrade_stop(user: dict = Depends(current_user)):
    return {"ok": at.request_stop(user["id"])}


@app.post("/api/wheel/spin")
async def wheel_spin(user: dict = Depends(current_user)):
    res = await at.try_spin(user["id"])
    if not res["ok"]:
        raise HTTPException(429, f"Следующая попытка через {res['wait'] // 3600} ч {(res['wait'] % 3600) // 60} мин")
    return res


# ------------------------------------------------------------- copytrading
PERIODS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


@app.get("/api/copytrade")
async def copytrade(period: str = Query("24h"), search: str = Query("", max_length=40),
                    user: dict = Depends(current_user)):
    since = time.time() - PERIODS.get(period, 86400)
    rows = await db.leaderboard(since, search.strip())
    mine = set(await db.following(user["id"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r["following"] = r["id"] in mine
        r["badge"] = "AI" if r["is_system"] else ("Diamond" if r["pnl"] > 1000 else "Pro")
        r["is_me"] = r["id"] == user["id"]
    return {"leaders": rows, "following_count": len(mine)}


@app.get("/api/copytrade/mine")
async def copytrade_mine(user: dict = Depends(current_user)):
    ids = await db.following(user["id"])
    rows = [r for r in await db.leaderboard(0, limit=1000) if r["id"] in ids]
    for r in rows:
        r["following"] = True
        r["badge"] = "AI" if r["is_system"] else "Pro"
    return {"leaders": rows}


@app.post("/api/copytrade/{leader_id}/follow")
async def follow(leader_id: int, user: dict = Depends(current_user)):
    leader = await db.get_user(leader_id)
    if not leader or not leader["public_profile"]:
        raise HTTPException(404, "Трейдер не найден")
    if leader_id == user["id"]:
        raise HTTPException(400, "Нельзя копировать самого себя")
    await db.follow(user["id"], leader_id)
    name = leader.get("nickname") or leader.get("username") or leader.get("first_name")
    await db.add_notification(user["id"], f"📋 Вы копируете {name}", "copy")
    return {"ok": True}


@app.delete("/api/copytrade/{leader_id}/follow")
async def unfollow(leader_id: int, user: dict = Depends(current_user)):
    await db.unfollow(user["id"], leader_id)
    return {"ok": True}


# ------------------------------------------------------------ notifications
@app.get("/api/notifications")
async def notifications(user: dict = Depends(current_user)):
    return {"items": await db.list_notifications(user["id"])}


@app.post("/api/notifications/read")
async def notifications_read(user: dict = Depends(current_user)):
    await db.mark_notifications_read(user["id"])
    return {"ok": True}


# ------------------------------------------------------------------ support
@app.get("/api/support")
async def support_get(user: dict = Depends(current_user)):
    return {"messages": await db.support_thread(user["id"]), "online": bool(config.ADMIN_IDS),
            "username": config.SUPPORT_USERNAME}


@app.post("/api/support")
async def support_post(body: SupportIn, user: dict = Depends(current_user)):
    await db.add_support_message(user["id"], "user", body.text.strip(), body.category)
    try:
        from bot.handlers import notify_admins_support
        asyncio.create_task(notify_admins_support(user, body.text.strip(), body.category))
    except Exception:  # noqa: BLE001
        pass
    return {"messages": await db.support_thread(user["id"])}


# ---------------------------------------------------- features (notifications/risk/demo/leagues)
async def _digest_input_for(user: dict):
    """Собирает DigestInput из данных пользователя для превью дайджеста (#11)."""
    from datetime import datetime, timezone

    from features.quiet_mode.digest import DigestInput

    mode = user["mode"]
    balance_end = await at.get_balance(user, mode)
    balance_start = max(0.01, balance_end - await db.daily_pnl(user["id"], mode))
    return DigestInput(day=datetime.now(timezone.utc).date(),
                       balance_start=balance_start, balance_end=balance_end, currency="USDT")


@app.get("/api/notifications/prefs")
async def notif_prefs(user: dict = Depends(current_user)):
    from features.quiet_mode import service as quiet
    conn = integration._feature_conn()
    try:
        return quiet.api_get_prefs(conn, user["id"])
    finally:
        conn.close()


@app.put("/api/notifications/prefs")
async def notif_prefs_put(body: PrefsIn, user: dict = Depends(current_user)):
    from features.quiet_mode import service as quiet
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    conn = integration._feature_conn()
    try:
        return quiet.api_put_prefs(conn, user["id"], patch)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/notifications/digest/preview")
async def notif_digest_preview(user: dict = Depends(current_user)):
    from features.quiet_mode import service as quiet
    inp = await _digest_input_for(await db.get_user(user["id"]) or user)
    conn = integration._feature_conn()
    try:
        return quiet.api_digest_preview(conn, user["id"], inp)
    finally:
        conn.close()


@app.get("/api/risk-profile/questions")
async def risk_profile_questions(_user: dict = Depends(current_user)):
    from features.risk_profile import service as rp
    return rp.api_questions()


@app.get("/api/risk-profile")
async def risk_profile_get(user: dict = Depends(current_user)):
    from features.risk_profile import service as rp
    conn = integration._feature_conn()
    try:
        return rp.api_get(conn, user["id"])
    finally:
        conn.close()


@app.post("/api/risk-profile")
async def risk_profile_submit(body: RiskAnswersIn, user: dict = Depends(current_user)):
    from features.risk_profile import service as rp
    conn = integration._feature_conn()
    try:
        return rp.api_submit(conn, user["id"], body.answers)
    except rp.RetakeTooSoon as exc:
        raise HTTPException(429, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/shadow/summary")
async def shadow_summary(period: str = Query("7d", max_length=8), user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        return shadow.api_summary(conn, user["id"], period)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/shadow/trades")
async def shadow_trades(period: str = Query("7d", max_length=8), user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        return shadow.api_trades(conn, user["id"], period)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.post("/api/shadow/trades/{trade_id}/answer")
async def shadow_answer(trade_id: int, body: ShadowAnswerIn, user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        res = shadow.api_answer(conn, user["id"], trade_id, body.answer)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()
    if not res["ok"]:
        raise HTTPException(404, "Сделка не найдена")
    return res


@app.get("/api/shadow/enroll")
async def shadow_enroll_get(user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        return shadow.api_enroll_get(conn, user["id"])
    finally:
        conn.close()


@app.post("/api/shadow/enroll")
async def shadow_enroll_set(body: EnrollIn, user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        return shadow.api_enroll(conn, user["id"], body.enabled)
    finally:
        conn.close()


@app.get("/api/shadow/lesson/next")
async def shadow_lesson_next(user: dict = Depends(current_user)):
    from features.demo_shadow import service as shadow
    conn = integration._feature_conn()
    try:
        return shadow.api_lesson_next(conn, user["id"])
    finally:
        conn.close()


@app.get("/api/events/upcoming")
async def events_upcoming(pair: str | None = Query(None, max_length=20), user: dict = Depends(current_user)):
    from features.news_autostop import service as news
    conn = integration._feature_conn()
    try:
        return news.api_upcoming(conn, pair)
    finally:
        conn.close()


@app.get("/api/events/prefs")
async def events_prefs_get(user: dict = Depends(current_user)):
    from features.news_autostop import service as news
    conn = integration._feature_conn()
    try:
        return news.api_get_prefs(conn, user["id"])
    finally:
        conn.close()


@app.put("/api/events/prefs")
async def events_prefs_put(body: EventPrefsIn, user: dict = Depends(current_user)):
    from features.news_autostop import service as news
    conn = integration._feature_conn()
    try:
        return news.api_put_prefs(conn, user["id"], body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/autostop/status")
async def autostop_status(pair: str = Query("BTC/USDT", max_length=20), user: dict = Depends(current_user)):
    from features.news_autostop import service as news
    conn = integration._feature_conn()
    try:
        return news.guard_decision(conn, user["id"], pair).to_dict()
    finally:
        conn.close()


@app.get("/api/leagues/current")
async def leagues_current(_user: dict = Depends(current_user)):
    from features.battle_leagues import service as leagues
    conn = integration._feature_conn()
    try:
        return leagues.api_current(conn)
    finally:
        conn.close()


@app.get("/api/leagues/{league}/table")
async def leagues_table(league: str, _user: dict = Depends(current_user)):
    from features.battle_leagues import service as leagues
    conn = integration._feature_conn()
    try:
        return leagues.api_table(conn, league)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        conn.close()


@app.get("/api/battles/{battle_id}")
async def battle_get(battle_id: int, _user: dict = Depends(current_user)):
    from features.battle_leagues import service as leagues
    conn = integration._feature_conn()
    try:
        battle = leagues.api_get_battle(conn, battle_id)
    finally:
        conn.close()
    if battle is None:
        raise HTTPException(404, "Battle не найден")
    return battle


# ------------------------------------------------------------------- static
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
