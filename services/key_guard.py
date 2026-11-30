"""Bybit API-key permission policy (security).

Two layers:

* ``assess(result)`` — pure check of a ``/v5/user/query-api`` result. Fails closed: if the
  permissions block is missing or malformed the key is refused, and *any* permission whose
  name contains ``Withdraw`` (in any group, not only ``Wallet``) is refused.
* ``ensure_key_safe(user_id, mode)`` — re-checks a stored key before real money moves. A key
  is checked when saved, but its owner can later tick "Withdraw" on bybit.com for the same
  key; without a re-check the bot would keep holding (and using) a withdraw-capable key.
  On a violation new real trades / transfers are refused and the user is told what to fix;
  the key itself is kept so exchange-side TP/SL and the position monitor keep working.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import config
from database import db

log = logging.getLogger(__name__)

RECHECK_INTERVAL = config.KEY_RECHECK_INTERVAL   # seconds between live permission checks
OFFLINE_GRACE = config.KEY_RECHECK_GRACE         # how long a past OK check covers a failed re-check

_last_ok: dict[tuple[int, str], float] = {}


class KeyPolicyError(Exception):
    """The stored key must not be used for new real-money actions (message is user-facing)."""


@dataclass
class KeyCheck:
    ok: bool
    problem: str | None = None
    withdraw: bool = False
    read_only: bool = False
    uid: str | None = None
    ip_bound: bool = False
    permissions: dict[str, list] = field(default_factory=dict)

    def info(self) -> dict[str, Any]:
        return {"withdraw": self.withdraw, "read_only": self.read_only, "uid": self.uid,
                "ip_bound": self.ip_bound, "permissions": self.permissions}


WITHDRAW_TEXT = ("У ключа включено право Withdraw (вывод средств). В целях безопасности "
                 "создайте ключ БЕЗ права вывода и попробуйте снова.")
READ_ONLY_TEXT = "Ключ только для чтения. Нужны права «Чтение и запись» для торговли."
UNREADABLE_TEXT = "Не удалось проверить права ключа на Bybit. Попробуйте ещё раз."


def assess(result: Any) -> KeyCheck:
    """Classify a query-api ``result`` dict. Never raises; malformed input is refused."""
    if not isinstance(result, dict):
        return KeyCheck(ok=False, problem=UNREADABLE_TEXT)
    perms = result.get("permissions")
    if not isinstance(perms, dict):
        return KeyCheck(ok=False, problem=UNREADABLE_TEXT)
    clean: dict[str, list] = {}
    for group, values in perms.items():
        if values is None:
            continue
        if not isinstance(values, list):
            return KeyCheck(ok=False, problem=UNREADABLE_TEXT)
        if values:
            clean[str(group)] = [str(v) for v in values]
    withdraw = any("withdraw" in v.lower() for vals in clean.values() for v in vals)
    read_only = str(result.get("readOnly")) == "1"
    ips = result.get("ips")
    if isinstance(ips, str):
        ips = [ips]
    ip_bound = bool(ips) and not any(str(i).strip() in ("", "*") for i in ips)
    uid = result.get("userID")
    check = KeyCheck(ok=True, withdraw=withdraw, read_only=read_only,
                     uid=str(uid) if uid not in (None, "") else None, ip_bound=ip_bound, permissions=clean)
    if withdraw:
        check.ok, check.problem = False, WITHDRAW_TEXT
    elif read_only:
        check.ok, check.problem = False, READ_ONLY_TEXT
    return check


def forget(user_id: int, mode: str) -> None:
    """Drop the cached OK (call when keys are replaced or deleted)."""
    _last_ok.pop((user_id, mode), None)


def mark_ok(user_id: int, mode: str, ts: float | None = None) -> None:
    _last_ok[(user_id, mode)] = ts if ts is not None else time.time()


async def ensure_key_safe(user_id: int, mode: str) -> None:
    """Raise KeyPolicyError if the stored key may not be used for new real-money actions."""
    if mode == config.MODE_DEMO:
        return
    now = time.time()
    k = (user_id, mode)
    if now - _last_ok.get(k, 0.0) < RECHECK_INTERVAL:
        return
    keys = await db.get_api_keys(user_id, mode)
    if not keys:
        return  # callers already refuse to trade without keys
    from services import market_data as md
    stored = await db.get_api_key_info(user_id, mode) or {}
    try:
        result = await md.fetch_key_permissions(mode, keys)
    except md.ExchangeError as exc:
        last = max(_last_ok.get(k, 0.0), float(stored.get("checked_at") or 0))
        if last and now - last < OFFLINE_GRACE and not stored.get("blocked"):
            log.warning("key re-check failed for %s/%s, within grace: %s", user_id, mode, exc)
            return
        raise KeyPolicyError("Не удалось перепроверить права API-ключа Bybit — реальные операции на паузе. "
                             "Повторите позже.") from exc
    check = assess(result)
    if check.ok:
        if stored.get("blocked"):
            await db.audit(user_id, "keys.unblocked", {"mode": mode})
        await db.update_api_key_info(user_id, mode, {**check.info(), "checked_at": now, "blocked": None})
        mark_ok(user_id, mode, now)
        return
    forget(user_id, mode)
    if stored.get("blocked") != check.problem:
        await db.update_api_key_info(user_id, mode, {**check.info(), "checked_at": now, "blocked": check.problem})
        await db.audit(user_id, "keys.blocked", {"mode": mode, "reason": "withdraw" if check.withdraw else
                                                 "read_only" if check.read_only else "unreadable"})
        await db.add_notification(user_id, f"⛔ API-ключ Bybit {config.MODE_LABELS.get(mode, mode)}: "
                                           f"{check.problem} Новые сделки остановлены до исправления.", "account")
    raise KeyPolicyError(check.problem or UNREADABLE_TEXT)
