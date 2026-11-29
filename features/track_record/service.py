"""Тонкий слой #8 для базы. База оборачивает в роуты:

    GET /api/track/{chain_id}          -> api_stats(conn, chain_id)
    GET /api/track/{chain_id}/entries  -> api_entries(conn, chain_id, limit, offset)
    GET /api/track/{chain_id}/verify   -> api_verify(conn, chain_id)
"""
from __future__ import annotations

import sqlite3

from . import store
from .ledger import LedgerError


def chain_id_for(user_id: int, mode: str) -> str:
    """Цепочка пользователя для режима. Демо и реальные сделки — разные цепочки (#8)."""
    return f"user:{user_id}:{mode}"


def api_stats(conn: sqlite3.Connection, chain_id: str) -> dict:
    s = store.stats(conn, chain_id)
    anchor_day = None
    try:
        chain = store.load_chain(conn, chain_id)
        anchor_day = chain[-1].trade.closed_at[:10] if chain else None
    except Exception:  # noqa: BLE001
        anchor_day = None
    return {"chain_id": chain_id, "stats": s.to_dict(), "last_day": anchor_day, "verifiable": True}


def api_entries(conn: sqlite3.Connection, chain_id: str, limit: int = 50, offset: int = 0) -> dict:
    chain = store.load_chain(conn, chain_id)
    total = len(chain)
    window = chain[offset:offset + limit] if limit else chain[offset:]
    return {"chain_id": chain_id, "total": total, "limit": limit, "offset": offset,
            "entries": [e.to_dict() for e in window]}


def api_verify(conn: sqlite3.Connection, chain_id: str) -> dict:
    """Пересчитывает всю цепочку. valid=False с причиной, если история нарушена."""
    chain = store.load_chain(conn, chain_id)
    try:
        store.verify(conn, chain_id)
    except LedgerError as exc:
        return {"chain_id": chain_id, "valid": False, "entries": len(chain), "error": str(exc)}
    root = chain[-1].hash if chain else None
    return {"chain_id": chain_id, "valid": True, "entries": len(chain), "head_hash": root}
