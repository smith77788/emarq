"""FastAPI REST API for the Telegram Mini App + static SPA hosting.

Every /api request is authenticated with Telegram WebApp ``initData`` (HMAC-SHA256
with the bot token), sent by the SPA in the ``X-Telegram-Init-Data`` header.
"""
from __future__ import annotations

import asyncio
import base64
import contextvars
import hashlib
import hmac
import ipaddress
import json
import logging
import time
from pathlib import Path
from typing import Any, Literal
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import parse_qsl

import pandas as pd
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import config
from database import db
from features import integration
from services import autotrader as at
from services import chart_generator as charts
from services import key_guard, money, trading_controls, strategy_health
from services import market_data as md
from services import tasks
from services.market_data import ExchangeError, market
from webapp import ratelimit

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(title="BinoDex App API", docs_url=None, redoc_url=None)
app.state.bot = None  # set by run.py
app.add_middleware(GZipMiddleware, minimum_size=1024)

# Background tasks started from request handlers keep a strong reference (audit P1-7).
spawn = tasks.spawn


CSP = ("default-src 'self'; script-src 'self' https://telegram.org; "
       "style-src 'self' 'unsafe-inline'; font-src 'self'; "
       "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'self' https://web.telegram.org https://*.telegram.org")


def client_ip(request: Request) -> str:
    """Caller IP for rate limits and the audit log.

    uvicorn runs with ``forwarded_allow_ips="*"`` (Railway's edge IPs are not fixed), which makes
    ``request.client`` the *leftmost* X-Forwarded-For entry, a value the caller controls. A
    client could then rotate fake IPs to dodge the per-IP limits and poison the audit log. Proxies
    append to the right, so the rightmost public address is the one our edge actually saw.
    """
    xff = request.headers.get("x-forwarded-for")
    if xff and config.TRUST_FORWARDED_FOR:
        for part in reversed([p.strip() for p in xff.split(",")]):
            try:
                addr = ipaddress.ip_address(part)
            except ValueError:
                continue
            if addr.is_global:
                return str(addr)
    return request.client.host if request.client else "?"


_request_ip: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_ip", default=None)


async def audit(user: dict, action: str, payload: dict | None = None) -> None:
    """Audit-log an action that moves money or changes risk, with the caller's IP (audit P1-26)."""
    await db.audit(user["id"], action, payload, _request_ip.get())


@app.middleware("http")
async def guard_requests(request: Request, call_next):
    """Per-IP rate limit for the API and security headers on every response."""
    path = request.url.path
    _request_ip.set(client_ip(request))
    if path.startswith("/api/") and path != "/api/health":
        try:
            ratelimit.check("ip", client_ip(request))
        except HTTPException as exc:
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
    response = await call_next(request)
    h = response.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Content-Security-Policy", CSP)
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if path.startswith("/api/"):
        h.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(at.TradeError)
async def trade_error_handler(_req: Request, exc: at.TradeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(ExchangeError)
async def exchange_error_handler(_req: Request, exc: ExchangeError):
    return JSONResponse({"detail": str(exc)}, status_code=502)


# ---------------------------------------------------------------------- auth
def verify_init_data(init_data: str, max_age: int | None = None) -> dict:
    """Validate Telegram WebApp initData; returns the user dict with ``_auth_date`` added."""
    max_age = config.INIT_DATA_MAX_AGE if max_age is None else max_age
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
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError as exc:
        raise HTTPException(401, "Некорректная дата авторизации") from exc
    now = time.time()
    if auth_date > now + 60:
        raise HTTPException(401, "Некорректная дата авторизации")
    if max_age and now - auth_date > max_age:
        raise HTTPException(401, "Сессия Mini App устарела, откройте её заново")
    try:
        user = json.loads(pairs.get("user", "{}"))
    except json.JSONDecodeError as exc:
        raise HTTPException(401, "Некорректные данные пользователя") from exc
    if not isinstance(user, dict):
        raise HTTPException(401, "Некорректные данные пользователя")
    user["_auth_date"] = auth_date
    return user


async def current_user(x_telegram_init_data: str = Header(default=""),
                       x_dev_uid: str = Header(default="")) -> dict:
    if x_telegram_init_data:
        tg = verify_init_data(x_telegram_init_data)
        uid = int(tg.get("id", 0))
        if not uid:
            raise HTTPException(401, "Нет пользователя")
        user, _ = await db.create_user(uid, tg.get("username"), tg.get("first_name"))
        user["_auth_date"] = tg["_auth_date"]
        return user
    # DEV_MODE lets a raw X-Dev-Uid header impersonate any user — only ever allowed on a
    # local build with no bot token configured, never on a real (production) deployment.
    if config.DEV_MODE and not config.BOT_TOKEN and x_dev_uid.isdigit():
        user, _ = await db.create_user(int(x_dev_uid), "dev", "Developer")
        user["_auth_date"] = time.time()
        return user
    raise HTTPException(401, "Откройте приложение из Telegram")


def require_fresh(user: dict) -> None:
    """Money / risk actions need a recently opened Mini App, so a leaked initData is not enough."""
    if time.time() - float(user.get("_auth_date") or 0) > config.SENSITIVE_AUTH_MAX_AGE:
        raise HTTPException(401, "Для этого действия переоткройте Mini App из бота (защита аккаунта)")


def limit(scope: str):
    """Dependency: per-user rate limit for one class of endpoints."""
    async def dep(user: dict = Depends(current_user)) -> dict:
        ratelimit.check(scope, user["id"])
        return user
    return dep


def limit_ip(scope: str):
    async def dep(request: Request) -> None:
        ratelimit.check(scope, client_ip(request))
    return dep


def ping_pin(user_id: int) -> None:
    try:
        from bot.handlers import schedule_pin_update
        spawn(schedule_pin_update(user_id))
    except Exception:  # noqa: BLE001 - bot may be disabled
        pass


# -------------------------------------------------------------------- models
class ModeIn(BaseModel):
    mode: str


class ChartPrefs(BaseModel):
    height: int = Field(default=360, ge=220, le=800)
    type: Literal["candles", "line", "bars"] = "candles"
    grid: bool = True
    positions: bool = True
    order_lines: bool = True
    log_scale: bool = False
    indicators: list[Literal["ma50", "ma200", "ema20", "bb", "rsi", "volume", "macd"]] = Field(default_factory=list, max_length=7)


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
    hide_balance: bool | None = None
    confirm_orders: bool | None = None
    default_leverage: int | None = Field(default=None, ge=1, le=config.MAX_LEVERAGE)
    chart: ChartPrefs | None = None


class KeysIn(BaseModel):
    mode: str
    api_key: str = Field(min_length=8, max_length=128)
    api_secret: str = Field(min_length=8, max_length=128)


class TradeIn(BaseModel):
    pair: str
    side: str
    amount: Decimal = Field(gt=0, allow_inf_nan=False)
    expiration: str | None = None
    level: int | None = Field(default=None, ge=1, le=5)
    leverage: int | None = Field(default=None, ge=1, le=config.MAX_LEVERAGE)
    tp: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    sl: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    order_type: Literal["market", "above", "below"] = "market"
    trigger_price: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)


class ProtectionIn(BaseModel):
    tp: Decimal = Field(gt=0, allow_inf_nan=False)
    sl: Decimal = Field(gt=0, allow_inf_nan=False)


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
    result = {k: t.get(k) for k in keep}
    result["synthetic"] = t.get("source") == "synthetic"
    if t.get("entry") and t.get("qty"):
        x = t.get("exit_price") or t["entry"]
        gross, fees, _ = money.pnl_breakdown(t["side"], t["entry"], x, t["qty"], at.TAKER_FEE)
        result.update({"gross_pnl": str(gross), "fees_estimate": str(fees)})
    return result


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
def _task_alive(worker) -> bool:
    task = getattr(worker, "_task", None)
    return bool(task) and not task.done()


@app.get("/api/health")
async def health():
    """Liveness for Railway + an operator view. 503 when trading can't be supervised."""
    feed = market.status()
    # "live" | "degraded" (some configured pairs missing on Bybit) | "offline" (synthetic prices,
    # real trading refused). Not a 503: a Bybit outage must not fail the deploy health check.
    checks: dict[str, Any] = {"feed": market.source, "feed_state": feed["state"],
                              "feed_missing_pairs": feed["missing_pairs"], "feed_last_live_at": feed["last_live_at"],
                              "feed_last_error": feed["last_error"]}
    try:
        await db.fetchone("SELECT 1 AS ok")
        checks["db"] = True
    except Exception:  # noqa: BLE001
        checks["db"] = False
    checks["monitor"] = _task_alive(at.monitor)
    checks["copy_worker"] = _task_alive(at.copy_worker)
    checks["bot"] = app.state.bot is not None
    checks["halted"] = bool(await db.trading_halted()) if checks["db"] else None
    checks["db_on_volume"] = config.DB_ON_VOLUME or not config.ON_RAILWAY
    ok = checks["db"] and checks["monitor"]
    body = {"ok": ok, **checks, "time": time.time()}
    return body if ok else JSONResponse(body, status_code=503)


@app.get("/api/config")
async def get_config():
    await market.tickers()
    return {
        "brand": config.BRAND, "pairs": market.pairs, "timeframes": config.TIMEFRAMES,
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
async def set_mode(body: ModeIn, user: dict = Depends(limit("exchange"))):
    if body.mode not in config.MODES:
        raise HTTPException(400, "Неизвестный режим")
    if at.is_running(user["id"]):
        raise HTTPException(409, "Дождитесь окончания автотрейд-сессии")
    if body.mode != config.MODE_DEMO and not await db.get_api_keys(user["id"], body.mode):
        raise HTTPException(400, f"Сначала подключите API-ключ Bybit {config.MODE_LABELS[body.mode]}")
    if body.mode == config.MODE_MAINNET:
        require_fresh(user)
    await db.update_user(user["id"], mode=body.mode)
    await audit(user, "mode.set", {"from": user["mode"], "to": body.mode})
    if body.mode != config.MODE_DEMO:
        await at.get_balance(await db.get_user(user["id"]), body.mode, refresh=True)
    ping_pin(user["id"])
    return await user_payload(user)


@app.post("/api/user/settings")
async def set_settings(body: SettingsIn, user: dict = Depends(limit("write"))):
    fields: dict[str, Any] = {}
    if body.lang in ("ru", "en"):
        fields["lang"] = body.lang
    if body.timezone:
        try:
            ZoneInfo(body.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(400, "Неизвестный часовой пояс") from exc
        fields["timezone"] = body.timezone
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
             if k in ("notifications", "sound", "onboarding_done", "assistants", "pyramiding",
                      "hide_balance", "confirm_orders", "default_leverage", "chart") and v is not None}
    if body.onboarding:
        extra["onboarding_done"] = False
    if extra:
        await db.update_settings(user["id"], **extra)
    return await user_payload(user)


@app.post("/api/balance/refresh")
async def refresh_balance(user: dict = Depends(limit("exchange"))):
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
async def reset_kill(user: dict = Depends(limit("write"))):
    if user["mode"] != config.MODE_DEMO:
        require_fresh(user)
    rs = await at.risk_state(user, user["mode"])
    await at.reset_kill_switch(user["id"], user["mode"])
    await audit(user, "kill.reset", {"mode": user["mode"], "drawdown": rs.get("drawdown"), "peak": rs.get("peak")})
    await db.add_notification(user["id"], f"Kill switch сброшен вручную ({config.MODE_LABELS[user['mode']]})", "account")
    return await user_payload(user)


@app.get("/api/funding", dependencies=[Depends(limit_ip("public"))])
async def funding():
    """Market-neutral scanner: funding carry of each perpetual (long spot + short perp when funding > 0)."""
    rows = await market.funding_rates()
    for r in rows:
        r["side"] = "long spot + short perp" if r["rate"] > 0 else "short spot (margin) + long perp"
        # 4 taker legs (open + close, spot + perp) ~0.22% per round trip; assume one rotation a month
        r["net_apr"] = round(abs(r["apr"]) - 0.22 * 12, 2)
    return {"rates": rows, "note": "Ставки фандинга меняются каждые несколько часов; доходность не гарантирована."}


@app.post("/api/demo/reset")
async def reset_demo(user: dict = Depends(limit("write"))):
    if await db.open_trades(user["id"], config.MODE_DEMO):
        raise HTTPException(400, "Сначала закройте открытые демо-позиции")
    await db.set_demo_balance(user["id"], config.DEMO_START_BALANCE, "reset")
    await at.reset_kill_switch(user["id"], config.MODE_DEMO)
    ping_pin(user["id"])
    return await user_payload(user)


# --------------------------------------------------------------- API keys
@app.post("/api/keys")
async def save_keys(body: KeysIn, user: dict = Depends(limit("exchange"))):
    if body.mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Ключи нужны только для TESTNET или MAINNET")
    require_fresh(user)
    keys = (body.api_key.strip(), body.api_secret.strip())
    info = await md.validate_keys(body.mode, keys)
    uid = str(info.get("uid") or "")
    owner = await db.find_key_owner(body.mode, uid) if uid else None
    if owner is not None and owner != user["id"]:
        # one Bybit account = one BinoDex App account: blocks tier/referral bonus farming (audit P1-3)
        await audit(user, "keys.rejected_uid_taken", {"mode": body.mode, "uid": uid})
        raise HTTPException(409, "Этот счёт Bybit уже подключён к другому аккаунту. Для бота нужен отдельный "
                                 "субаккаунт Bybit со своим API-ключом.")
    if info.get("withdraw"):
        await audit(user, "keys.rejected_withdraw", {"mode": body.mode, "uid": uid})
        raise HTTPException(400, key_guard.WITHDRAW_TEXT)
    if info.get("read_only"):
        raise HTTPException(400, key_guard.READ_ONLY_TEXT)
    checked = time.time()
    await db.save_api_keys(user["id"], body.mode, *keys,
                           info={**{k: v for k, v in info.items() if k != "balance"}, "checked_at": checked})
    key_guard.mark_ok(user["id"], body.mode, checked)
    await audit(user, "keys.save", {"mode": body.mode, "uid": uid, "key": keys[0][:4] + "…" + keys[0][-4:],
                                    "permissions": info.get("permissions")})
    await db.set_real_balance(user["id"], body.mode, info.get("balance", 0))
    await db.add_notification(user["id"], f"🔑 API-ключ Bybit {config.MODE_LABELS[body.mode]} подключён", "account")
    if body.mode == config.MODE_MAINNET:
        await at.get_balance(await db.get_user(user["id"]), body.mode, refresh=True)
    return {"ok": True, "balance": info.get("balance", 0), "user": await user_payload(user)}


@app.delete("/api/keys/{mode}")
async def delete_keys(mode: str, user: dict = Depends(limit("write"))):
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Неизвестный режим")
    if await db.open_trades(user["id"], mode):
        raise HTTPException(400, "Сначала закройте открытые позиции этого счёта")
    await db.delete_api_keys(user["id"], mode)
    key_guard.forget(user["id"], mode)
    await audit(user, "keys.delete", {"mode": mode})
    if user["mode"] == mode:
        await db.update_user(user["id"], mode=config.MODE_DEMO)
        ping_pin(user["id"])
    return await user_payload(user)


@app.get("/api/deposit-networks")
async def deposit_networks(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(limit("exchange"))):
    """Networks Bybit actually offers for USDT deposits on this account (falls back to the full list)."""
    if mode != config.MODE_MAINNET:
        raise HTTPException(400, "Депозит в блокчейне доступен только для счёта Bybit MAINNET")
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
async def deposit_funding(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(limit("exchange"))):
    """How much USDT is waiting in the Funding wallet (on-chain deposits land there first)."""
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Доступно только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    funding = await md.fetch_funding_balance(mode, keys)
    return {"funding": round(funding, 4), "unified": await at.get_balance(user, mode, refresh=True)}


@app.post("/api/deposit/sync")
async def deposit_sync(mode: str = Query(config.MODE_MAINNET), user: dict = Depends(limit("exchange"))):
    """Move any deposited USDT from Funding to the Unified Trading account, then refresh the balance."""
    if mode not in (config.MODE_TESTNET, config.MODE_MAINNET):
        raise HTTPException(400, "Доступно только для счетов Bybit")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    require_fresh(user)
    await at.ensure_key_safe(user["id"], mode)
    res = await md.sweep_funding_to_unified(mode, keys)
    moved = res["moved"]  # Decimal; serialised as a string, never as float
    if res["status"] != "none":
        await audit(user, "deposit.sync", {"mode": mode, "amount": format(res["moved"], "f"),
                                           "status": res["status"], "transfer_id": res["transfer_id"]})
        verb = "Переведено" if res["status"] == "ok" else "Отправлен перевод"
        await db.add_notification(user["id"], f"💸 {verb} {moved:.2f} USDT из Funding в Unified Trading "
                                              f"({config.MODE_LABELS[mode]}) — доступно для торговли", "account")
    balance = await at.get_balance(user, mode, refresh=True)
    ping_pin(user["id"])
    return {"moved": format(moved, "f"), "status": res["status"], "balance": balance, "user": await user_payload(user)}


@app.get("/api/deposit-address")
async def deposit_address(network: str = Query("TRC20"), mode: str = Query(config.MODE_MAINNET),
                          user: dict = Depends(limit("exchange"))):
    if mode != config.MODE_MAINNET:
        raise HTTPException(400, "Депозит в блокчейне доступен только для счёта Bybit MAINNET")
    if network not in config.DEPOSIT_NETWORKS:
        raise HTTPException(400, "Неизвестная сеть")
    keys = await db.get_api_keys(user["id"], mode)
    if not keys:
        raise HTTPException(400, f"Подключите API-ключ Bybit {config.MODE_LABELS[mode]}")
    addr = await md.fetch_deposit_address(mode, keys, network)
    if not addr.get("address"):
        raise HTTPException(502, "Bybit не вернул адрес для этой сети")
    try:
        png = await asyncio.to_thread(charts.qr_png, addr["address"])
        addr["qr"] = "data:image/png;base64," + base64.b64encode(png).decode()
    except Exception:  # noqa: BLE001 — the address itself is what matters; QR is a convenience
        log.exception("deposit QR render failed")
        addr["qr"] = None
    return addr


# ------------------------------------------------------------- market data
@app.get("/api/tickers")
async def tickers():
    return {"tickers": await market.tickers(), "pairs": market.pairs, "feed": market.source}


@app.get("/api/candles", dependencies=[Depends(limit_ip("public"))])
async def candles(pair: str = Query("BTC/USDT"), tf: str = Query("1m"), limit: int = Query(300, ge=50, le=1000),
                  before: int | None = Query(None, description="unix seconds; return bars ending before this time")):
    if pair not in market.pairs:
        raise HTTPException(400, "Неизвестная пара")
    if tf not in config.TIMEFRAMES:
        raise HTTPException(400, "Неизвестный таймфрейм")
    df = await market.frame(pair, tf, limit, end_ts=float(before) if before else None)
    rows = _candle_rows(df)
    return {"pair": pair, "tf": tf, "candles": rows, "feed": market.source}


def _candle_rows(df) -> list[dict]:
    """Vectorised serialisation (iterrows over 1000 bars was ~50 ms of blocked event loop)."""
    out = df[["open", "high", "low", "close", "volume"]].copy()
    epoch = pd.Timestamp(0, tz=df.index.tz) if df.index.tz is not None else pd.Timestamp(0)
    out.insert(0, "time", ((df.index - epoch) // pd.Timedelta(seconds=1)).astype("int64"))
    out["ma50"] = df["ma50"].round(8)
    out["ma200"] = df["ma200"].round(8)
    out["rsi"] = df["rsi"].round(2)
    for key in ("macd", "macd_signal", "macd_hist"):
        out[key] = df[key].round(10)
    out = out.astype(object).where(out.notna(), None)
    return out.to_dict("records")


@app.get("/api/signal", dependencies=[Depends(limit_ip("public"))])
async def signal(pair: str = Query("BTC/USDT")):
    if pair not in market.pairs:
        raise HTTPException(400, "Неизвестная пара")
    return (await market.analyze(pair)).as_dict()


# ----------------------------------------------------------------- trading
@app.post("/api/trade")
async def place_trade(body: TradeIn, user: dict = Depends(limit("trade"))):
    if user["mode"] != config.MODE_DEMO:
        require_fresh(user)
    level = body.level or user["level"]
    if body.pair not in market.pairs or body.side.lower() not in ("buy", "sell"):
        raise HTTPException(400, "Неизвестная пара или направление")
    expiration = body.expiration or user["expiration"]
    if expiration not in config.EXPIRATIONS:
        raise HTTPException(400, "Неизвестная экспирация")
    if body.order_type != "market":
        if body.trigger_price is None:
            raise HTTPException(400, "Укажите цену срабатывания")
        payload = {**body.model_dump(mode="json"), "side": body.side.lower(), "level": level, "expiration": expiration}
        ticket = await trading_controls.queue_entry(user, payload)
        await audit(user, "order.queue", {"ticket_id": ticket["id"], "mode": user["mode"]})
        return {"order": ticket, "user": await user_payload(user)}
    trade = await at.open_trade(user["id"], pair=body.pair, side=body.side.lower(), level_id=level,
                                expiration=expiration, source="manual", stake=money.usd(body.amount),
                                leverage=body.leverage, tp=body.tp, sl=body.sl)
    await audit(user, "trade.open", {"trade_id": trade.get("id"), "mode": trade.get("mode"), "pair": body.pair,
                                    "side": body.side, "stake": str(body.amount)})
    ping_pin(user["id"])
    return {"trade": trade_dict(trade), "user": await user_payload(user)}


@app.get("/api/orders")
async def order_list(user: dict = Depends(current_user)):
    rows = await db.fetchall("SELECT * FROM order_tickets WHERE user_id = ? AND mode = ? "
                            "ORDER BY id DESC LIMIT 100", (user["id"], user["mode"]))
    return {"orders": rows}


@app.delete("/api/orders/{order_id}")
async def order_cancel(order_id: int, user: dict = Depends(limit("write"))):
    row = await db.fetchone("SELECT * FROM order_tickets WHERE id = ? AND user_id = ?", (order_id, user["id"]))
    if not row:
        raise HTTPException(404, "Заявка не найдена")
    if row["status"] != "waiting":
        raise HTTPException(409, "Заявка уже обрабатывается или завершена")
    if not await db.transition_ticket(order_id, user["id"], "waiting", "cancelled"):
        raise HTTPException(409, "Заявка уже начала исполняться")
    return {"ok": True}


@app.post("/api/trade/{trade_id}/protection")
async def trade_protection(trade_id: int, body: ProtectionIn, user: dict = Depends(limit("trade"))):
    if user["mode"] != config.MODE_DEMO:
        require_fresh(user)
    trade = await trading_controls.protection(user, trade_id, body.tp, body.sl)
    return {"trade": trade_dict(trade)}


@app.post("/api/trade/{trade_id}/close")
async def close_trade(trade_id: int, user: dict = Depends(limit("trade"))):
    owned = await db.get_trade(trade_id)
    if not owned or owned["user_id"] != user["id"]:
        raise HTTPException(404, "Позиция не найдена")
    if owned["mode"] != config.MODE_DEMO:
        require_fresh(user)
    trade = await at.close_trade(user["id"], trade_id, "manual")
    if trade.get("mode") != config.MODE_DEMO:
        await audit(user, "trade.close", {"trade_id": trade_id, "pnl": trade.get("pnl")})
    return {"trade": trade_dict(trade), "user": await user_payload(user)}


@app.get("/api/trades/open")
async def trades_open(user: dict = Depends(current_user)):
    return {"trades": [trade_dict(t) for t in await db.open_trades(user["id"], user["mode"])]}


@app.get("/api/trades/history")
async def trades_history(limit: int = Query(30, ge=1, le=200), offset: int = Query(0, ge=0),
                         mode: str | None = Query(None), pair: str = Query(""), side: str = Query(""),
                         source: str = Query(""), days: int = Query(0, ge=0, le=365),
                         user: dict = Depends(current_user)):
    mode = mode or user["mode"]
    if mode not in config.MODES:
        raise HTTPException(400, "Неизвестный счёт")
    sql = " FROM trades WHERE user_id = ? AND status = 'closed' AND mode = ?"
    args: list[Any] = [user["id"], mode]
    for name, val, allowed in (("pair", pair, market.candidates), ("side", side, ("buy", "sell")),
                                ("source", source, ("manual", "auto", "copy", "synthetic", "training"))):
        if val:
            if val not in allowed:
                raise HTTPException(400, "Неизвестный фильтр")
            sql += " AND " + name + " = ?"  # names come exclusively from the tuple above
            args.append(val)
    if days:
        sql += " AND closed_at >= ?"
        args.append(time.time() - days * 86400)
    rows = await db.fetchall("SELECT *" + sql + " ORDER BY closed_at DESC, id DESC LIMIT ? OFFSET ?", (*args, limit, offset))
    totals = await db.fetchone("SELECT COUNT(*) AS trades, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) AS wins, "
                              "COALESCE(SUM(pnl), 0) AS pnl" + sql, args)
    totals["winrate"] = round((totals["wins"] or 0) / totals["trades"] * 100, 1) if totals["trades"] else 0
    return {"trades": [trade_dict(t) for t in rows], "stats": totals, "has_more": offset + len(rows) < totals["trades"]}


@app.get("/api/autotrade/progress")
async def autotrade_progress(user: dict = Depends(current_user)):
    return at.session_progress(user["id"])


@app.get("/api/strategy/health")
async def strategy_report(user: dict = Depends(current_user)):
    return await strategy_health.report(user["id"], user["mode"])


@app.get("/api/user/activity")
async def user_activity(user: dict = Depends(current_user)):
    return {"items": await db.audit_tail(user["id"], 30)}


# -------------------------------------------------------------- autotrade
@app.post("/api/autotrade/start")
async def autotrade_start(user: dict = Depends(limit("trade"))):
    bot = app.state.bot
    if bot is None:
        raise HTTPException(503, "Бот не запущен")
    from bot.handlers import launch_autotrade
    halted = await db.trading_halted()
    if halted:
        raise HTTPException(503, f"Торговля временно остановлена: {halted}")
    await at.preflight(await db.get_user(user["id"]))
    chat_id = user.get("chat_id") or user["id"]
    spawn(launch_autotrade(bot, chat_id, user["id"]))
    return {"ok": True, "message": "Сессия запускается — следите за ходом в чате с ботом"}


@app.post("/api/autotrade/stop")
async def autotrade_stop(user: dict = Depends(current_user)):
    return {"ok": at.request_stop(user["id"])}


@app.post("/api/wheel/spin")
async def wheel_spin(user: dict = Depends(limit("write"))):
    res = await at.try_spin(user["id"])
    if not res["ok"]:
        raise HTTPException(429, f"Следующая попытка через {res['wait'] // 3600} ч {(res['wait'] % 3600) // 60} мин")
    return res


# ------------------------------------------------------------- copytrading
PERIODS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


def _badge(r: dict) -> str:
    from services import sample_traders
    if r.get("is_system"):
        r["demo_only"] = True
    if int(r["is_system"] or 0) == sample_traders.SAMPLE_FLAG:
        r["synthetic"] = True
        r["avatar"] = sample_traders.avatar_for(r["id"])
        return "Demo"
    if r["is_system"]:
        return "AI"
    return "Diamond" if r["pnl"] > 1000 else "Pro"


@app.get("/api/copytrade")
async def copytrade(period: str = Query("24h"), search: str = Query("", max_length=40),
                    user: dict = Depends(current_user)):
    since = time.time() - PERIODS.get(period, 86400)
    rows = await db.leaderboard(since, search.strip())
    mine = set(await db.following(user["id"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
        r["following"] = r["id"] in mine
        r["badge"] = _badge(r)
        r["is_me"] = r["id"] == user["id"]
    return {"leaders": rows, "following_count": len(mine)}


@app.get("/api/copytrade/mine")
async def copytrade_mine(user: dict = Depends(current_user)):
    ids = await db.following(user["id"])
    rows = [r for r in await db.leaderboard(0, limit=1000) if r["id"] in ids]
    for r in rows:
        r["following"] = True
        r["badge"] = _badge(r)
    return {"leaders": rows}


@app.get("/api/copytrade/{leader_id}")
async def trader_card(leader_id: int, period: str = Query("30d"), user: dict = Depends(current_user)):
    since = int(time.time()) - PERIODS.get(period, 30 * 86400)  # whole seconds
    r = await db.trader_profile(leader_id, since)
    if not r:
        raise HTTPException(404, "Трейдер не найден")
    r["badge"] = _badge(r)
    r["following"] = leader_id in set(await db.following(user["id"]))
    r["is_me"] = leader_id == user["id"]
    r["period"] = period if period in PERIODS else "30d"
    return r


@app.post("/api/copytrade/{leader_id}/follow")
async def follow(leader_id: int, user: dict = Depends(limit("trade"))):
    leader = await db.get_user(leader_id)
    if not leader or not leader["public_profile"]:
        raise HTTPException(404, "Трейдер не найден")
    if leader_id == user["id"]:
        raise HTTPException(400, "Нельзя копировать самого себя")
    if leader.get("is_system") and user["mode"] != config.MODE_DEMO:
        raise HTTPException(400, "Это демо-профиль: копировать его можно только на демо-счёте")
    if user["mode"] != config.MODE_DEMO:
        require_fresh(user)
    await db.follow(user["id"], leader_id)
    await audit(user, "copy.follow", {"leader_id": leader_id})
    name = leader.get("nickname") or leader.get("username") or leader.get("first_name")
    await db.add_notification(user["id"], f"📋 Вы копируете {name}", "copy")
    # Historical trades are training examples, never replayed at historical fill prices.
    # DEMO followers get an immediate fresh-price execution; live follows wait for new entries.
    example = None
    if leader.get("is_system") and user["mode"] == config.MODE_DEMO:
        from services import sample_traders
        example = await sample_traders.entry_signal(leader_id)
    else:
        current = await db.open_trades(leader_id)
        example = current[0] if current else None
    copied, warning = None, None
    if example:
        try:
            copied = trade_dict(await at.copy_one(user["id"], leader_id, example))
        except (at.TradeError, ExchangeError) as exc:
            warning = str(exc)
    return {"ok": True, "trade": copied, "warning": warning,
            "message": "Копирование включено" if copied else "Подписка сохранена; ожидаем следующий вход трейдера"}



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
async def support_post(body: SupportIn, user: dict = Depends(limit("write"))):
    await db.add_support_message(user["id"], "user", body.text.strip(), body.category)
    try:
        from bot.handlers import notify_admins_support
        spawn(notify_admins_support(user, body.text.strip(), body.category))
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


async def _track_access(user: dict, chain_id: str) -> None:
    """Трек-рекорд публичен только для публичных профилей; свою цепочку видно всегда."""
    parts = chain_id.split(":")
    if len(parts) >= 2 and parts[0] == "user" and parts[1].isdigit():
        owner_id = int(parts[1])
        if owner_id == user["id"]:
            return
        owner = await db.get_user(owner_id)
        if owner and owner.get("public_profile"):
            return
    raise HTTPException(403, "Этот трек-рекорд не публичный")


@app.get("/api/track/{chain_id}")
async def track_stats(chain_id: str, user: dict = Depends(current_user)):
    await _track_access(user, chain_id)
    from features.track_record import service as tr
    conn = integration._feature_conn()
    try:
        return tr.api_stats(conn, chain_id)
    finally:
        conn.close()


@app.get("/api/track/{chain_id}/entries")
async def track_entries(chain_id: str, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                        user: dict = Depends(current_user)):
    await _track_access(user, chain_id)
    from features.track_record import service as tr
    conn = integration._feature_conn()
    try:
        return tr.api_entries(conn, chain_id, limit, offset)
    finally:
        conn.close()


@app.get("/api/track/{chain_id}/verify")
async def track_verify(chain_id: str, user: dict = Depends(current_user)):
    await _track_access(user, chain_id)
    from features.track_record import service as tr
    conn = integration._feature_conn()
    try:
        return tr.api_verify(conn, chain_id)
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


@app.post("/api/battles")
async def battle_create(body: dict, _user: dict = Depends(current_user)):
    # Валидация и расчёт победителя — в чистом слое #4 (service/battle), не в роуте.
    from features.battle_leagues import service as leagues
    conn = integration._feature_conn()
    try:
        return leagues.api_create_battle(conn, body)
    except (KeyError, TypeError, ValueError) as exc:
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


# --------------------------------------------------- #10 кошелёк доверия / копитрейд
@app.get("/api/strategies/{strategy_id}/trust")
async def strategy_trust(strategy_id: int, _user: dict = Depends(current_user)):
    from features.trust_wallet import service as tw
    conn = integration._feature_conn()
    try:
        return tw.api_trust(conn, strategy_id)
    finally:
        conn.close()


@app.post("/api/copy/{strategy_id}")
async def copy_start(strategy_id: int, body: dict, user: dict = Depends(current_user)):
    from features.trust_wallet import service as tw
    allocation = body.get("allocation_usd")
    if not isinstance(allocation, (int, float)) or isinstance(allocation, bool) or allocation <= 0:
        raise HTTPException(422, "allocation_usd должен быть положительным числом")
    if int(strategy_id) == int(user["id"]):
        raise HTTPException(422, "Нельзя копировать собственную стратегию")
    conn = integration._feature_conn()
    try:
        history = integration.build_trust_history(conn, strategy_id, "mainnet")
        if history is None:
            raise HTTPException(404, "У стратегии нет истории сделок")
        return tw.api_copy_start(conn, user["id"], strategy_id, allocation, history)
    except tw.CopyNotAllowed as exc:
        raise HTTPException(409, str(exc)) from exc
    finally:
        conn.close()


@app.delete("/api/copy/{strategy_id}")
async def copy_stop(strategy_id: int, user: dict = Depends(current_user)):
    from features.trust_wallet import service as tw
    conn = integration._feature_conn()
    try:
        return tw.api_copy_stop(conn, user["id"], strategy_id)
    finally:
        conn.close()


@app.get("/api/author/earnings")
async def author_earnings(user: dict = Depends(current_user)):
    from features.trust_wallet import service as tw
    conn = integration._feature_conn()
    try:
        # Стратегия автора = его реальная (mainnet) цепочка трек-рекорда.
        return tw.api_author_earnings(conn, [str(user["id"])])
    finally:
        conn.close()


# --------------------------------------------------- #5 фонд взаимной поддержки (Orbis)
@app.get("/api/pool")
async def pool_status(_user: dict = Depends(current_user)):
    from features.support_pool import service as pool
    conn = integration._feature_conn()
    try:
        return pool.api_pool(conn)
    finally:
        conn.close()


@app.get("/api/pool/eligibility")
async def pool_eligibility(user: dict = Depends(current_user)):
    from features.support_pool import service as pool
    conn = integration._feature_conn()
    try:
        inp = integration.pool_claim_inputs(conn, user["id"])
        return pool.eligibility(conn, user["id"], inp["drawdown_pct"], inp["loss_usd"], inp["conduct"])
    finally:
        conn.close()


@app.post("/api/pool/claims")
async def pool_claim(user: dict = Depends(current_user)):
    from features.support_pool import service as pool
    conn = integration._feature_conn()
    try:
        inp = integration.pool_claim_inputs(conn, user["id"])
        result = pool.submit_claim(conn, user["id"], inp["drawdown_pct"], inp["loss_usd"], inp["conduct"])
    finally:
        conn.close()
    # Начисляем Orbis только за впервые одобренную заявку (идемпотентно).
    credit = result.get("credit_mints") or 0
    if result.get("recorded") and credit > 0:
        await db.add_mints(user["id"], int(round(credit)), "support_pool")
    return result


# ------------------------------------------------------------------- static
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})

