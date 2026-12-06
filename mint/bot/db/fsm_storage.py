"""Persistent FSM storage (SQLite) — state survives bot restarts.

MemoryStorage terял «жду сумму» / выбранную пару при каждом рестарте сервиса:
лид писал сумму в пустоту (кейс tg 9095977908, 23.11.2026). Тут state+data
лежат в той же mint.db, таблица fsm.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

import aiosqlite
from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fsm (
    k      TEXT PRIMARY KEY,
    state  TEXT,
    data   TEXT NOT NULL DEFAULT '{}'
)
"""


def _k(key: StorageKey) -> str:
    return f"{key.bot_id}:{key.chat_id}:{key.user_id}:{key.thread_id or 0}:{key.destiny}"


class SQLiteStorage(BaseStorage):
    def __init__(self, path: str) -> None:
        self._path = path
        self._ready = False

    async def _db(self) -> aiosqlite.Connection:
        db = await aiosqlite.connect(self._path, timeout=10)
        if not self._ready:
            await db.execute(_SCHEMA)
            await db.commit()
            self._ready = True
        return db

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        val = state.state if isinstance(state, State) else state
        db = await self._db()
        try:
            await db.execute(
                "INSERT INTO fsm (k, state) VALUES (?, ?) "
                "ON CONFLICT(k) DO UPDATE SET state=excluded.state", (_k(key), val))
            await db.commit()
        finally:
            await db.close()

    async def get_state(self, key: StorageKey) -> str | None:
        db = await self._db()
        try:
            async with db.execute("SELECT state FROM fsm WHERE k=?", (_k(key),)) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        return row[0] if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        blob = json.dumps(dict(data), ensure_ascii=False, default=str)
        db = await self._db()
        try:
            await db.execute(
                "INSERT INTO fsm (k, data) VALUES (?, ?) "
                "ON CONFLICT(k) DO UPDATE SET data=excluded.data", (_k(key), blob))
            await db.commit()
        finally:
            await db.close()

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        db = await self._db()
        try:
            async with db.execute("SELECT data FROM fsm WHERE k=?", (_k(key),)) as cur:
                row = await cur.fetchone()
        finally:
            await db.close()
        if not row or not row[0]:
            return {}
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            logger.warning("fsm data corrupt for %s — reset", _k(key))
            return {}

    async def close(self) -> None:
        return None
