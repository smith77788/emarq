"""Тумблеры рассылок из «Администрирования» (ШЕФ 05.12: флаги кнопками, а не переменными Railway).

Два вида флагов:
- settings-флаги (warm/result/wheel/wheel_announce): значение из БД перекрывает .env, «сброс» = .env;
- файловые флаги (var/<имя>.on): их уже читают сервисы, тумблер создаёт/удаляет файл.
Плюс стоп-кран `pushes_halted`: пока включён, ни один планировщик пушей не делает тик."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from bot.config import settings
from bot.editor.store import connection

_VAR = Path(__file__).resolve().parents[2] / "var"


@dataclass(frozen=True)
class Flag:
    key: str
    title: str
    attr: str | None = None   # settings-атрибут
    file: str | None = None   # имя файла в var/


FLAGS: tuple[Flag, ...] = (
    Flag("warm", "Прогрев по воронке", attr="warm_push_enabled"),
    Flag("result", "Итоги дня (2×/день)", attr="result_push_enabled"),
    Flag("wheel", "Колесо: «снова открыто»", attr="wheel_push_enabled"),
    Flag("wheel_announce", "Колесо: разовый анонс всем", attr="wheel_announce_enabled"),
    Flag("channel_posts", "Автопосты в канал", attr="channel_posts_enabled"),
    Flag("channel_repost", "Репост из канала-источника", attr="channel_repost_enabled"),
    Flag("channel_premium", "Премиум-эмодзи в постах канала", attr="channel_premium_emoji"),
    Flag("dispatch", "Диспетчер основы", file="push_dispatch.on"),
    Flag("silent", "Фидбек после 24ч тишины", file="silent_push.on"),
    Flag("relaunch", "Перезапуск на новую версию", file="relaunch.on"),
)
BY_KEY = {f.key: f for f in FLAGS}
HALT = "pushes_halted"
_ENV = {f.attr: bool(getattr(settings, f.attr)) for f in FLAGS if f.attr}
_state: dict[str, bool] = {}

SCHEMA = """CREATE TABLE IF NOT EXISTS bot_flag(
 key TEXT PRIMARY KEY, value INTEGER NOT NULL, updated_by INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""


def _path(flag: Flag) -> Path:
    return _VAR / flag.file


def is_on(key: str) -> bool:
    if key == HALT:
        return _state.get(HALT, False)
    flag = BY_KEY[key]
    if flag.attr:
        return bool(getattr(settings, flag.attr))
    return _path(flag).exists()


def pushes_halted() -> bool:
    return _state.get(HALT, False)


async def guarded(tick, bot):
    """Тик планировщика пушей, если стоп-кран не опущен. Возвращает результат тика или 0."""
    from bot.services import push_health
    name = push_health.engine_name(tick)
    if pushes_halted():
        push_health.note(name, "halted", "стоп-кран")
        return 0
    push_health.state(name).notes.pop("halted", None)
    try:
        result = await tick(bot)
    except Exception as exc:  # планировщик сам пишет её в лог; здесь — для /pushdiag
        push_health.note_error(name, f"{type(exc).__name__}: {exc}")
        raise
    push_health.note_tick(name, result)
    return result


async def _save(key: str, value: bool, uid: int) -> None:
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("INSERT INTO bot_flag(key,value,updated_by,updated_at) VALUES(?,?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_by=excluded.updated_by,"
                         "updated_at=excluded.updated_at", (key, int(value), uid, int(time.time())))
        await db.commit()


async def init() -> None:
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.commit()
        rows = await (await db.execute("SELECT key,value FROM bot_flag")).fetchall()
    for row in rows:
        key, value = row["key"], bool(row["value"])
        if key == HALT:
            _state[HALT] = value
        elif key in BY_KEY and BY_KEY[key].attr:
            setattr(settings, BY_KEY[key].attr, value)


async def set_flag(key: str, value: bool, uid: int) -> None:
    if key == HALT:
        _state[HALT] = value
        await _save(HALT, value, uid)
        return
    flag = BY_KEY[key]
    if flag.attr:
        setattr(settings, flag.attr, value)
        await _save(key, value, uid)
    else:
        path = _path(flag)
        if value:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        else:
            path.unlink(missing_ok=True)


async def reset_flag(key: str) -> None:
    """settings-флаг обратно к значению из переменных сервера."""
    flag = BY_KEY[key]
    if not flag.attr:
        return
    setattr(settings, flag.attr, _ENV[flag.attr])
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("DELETE FROM bot_flag WHERE key=?", (key,))
        await db.commit()


def summary() -> str:
    lines = [("🛑 СТОП-КРАН: все рассылки на паузе" if pushes_halted() else "Стоп-кран: не активен")]
    lines += [f"{'🟢' if is_on(f.key) else '⚪️'} {f.title}" for f in FLAGS]
    return "\n".join(lines)
