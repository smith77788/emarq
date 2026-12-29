"""Ссылки бота, редактируемые из «Администрирования» (ШЕФ 04.12: менеджер и все ссылки — без деплоя).

Значение из БД перекрывает .env/Railway-переменную; «сброс» возвращает значение из окружения.
Применяем прямо на объект settings: все места, которые читают settings.<поле> при показе
экрана, сразу видят новое значение (бот и веб живут в одном процессе, см. mint/serve.py)."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass

from bot.config import settings
from bot.editor.store import connection


@dataclass(frozen=True)
class Link:
    key: str
    title: str
    hint: str


LINKS: tuple[Link, ...] = (
    Link("manager", "Менеджер",
         "кнопки «Помощь с оплатой», «Написать менеджеру», «Поддержка», FAQ и пуши. "
         "Отправь @ник или ссылку https://t.me/…"),
    Link("partner_ref_url", "Платформа (реф-ссылка)",
         "кнопки «Пополнить/Вывести на платформе» и переходы на Binodex"),
    Link("platform_deposit_url", "Пополнение на платформе",
         "окно депозита картой на Binodex"),
    Link("binodex_support_url", "Поддержка Binodex",
         "пункт «Поддержка Binodex» в кабинете MINT; открывается во внешнем браузере. "
         "Только официальный адрес поддержки Binodex (https://…)"),
    Link("community_url", "Канал / сообщество",
         "пуши «Подпишись на канал»"),
    Link("bot_public_url", "Ссылка на бота",
         "t.me-ссылка самого бота: рефералка, кнопки из канала и чатов"),
)
BY_KEY = {link.key: link for link in LINKS}
_ATTRS = ("support_url", "manager_username", "partner_ref_url", "platform_deposit_url",
          "community_url", "bot_public_url", "binodex_support_url")
# Значения из окружения на момент старта — к ним возвращает «сброс».
_ENV: dict[str, str] = {a: getattr(settings, a) for a in _ATTRS}
_overrides: dict[str, str] = {}

_NICK = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{3,31})$")
_TME = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,31})/?$", re.I)
_URL = re.compile(r"^https://[^\s<>\"']{3,500}$")

SCHEMA = """CREATE TABLE IF NOT EXISTS bot_link(
 key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_by INTEGER NOT NULL, updated_at INTEGER NOT NULL)"""


_TME_ANY = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,31})(?:[/?#].*)?$", re.I)


def tg_nick(url_or_nick: str) -> str:
    """'@Nick' / 't.me/Nick' / 'https://t.me/Nick?start=x' → 'nick' (lower); иначе ''."""
    s = (url_or_nick or "").strip()
    m = _NICK.match(s) or _TME_ANY.match(s)
    return m.group(1).lower() if m else ""


def normalize(key: str, raw: str) -> str:
    """Проверка ввода из админки. Возвращает каноничное значение или бросает ValueError."""
    s = (raw or "").strip()
    if key not in BY_KEY:
        raise ValueError("Неизвестная ссылка")
    if key == "manager" or key == "bot_public_url":
        m = _NICK.match(s) or _TME.match(s)
        if m:
            return f"https://t.me/{m.group(1)}"
        if key == "bot_public_url":
            raise ValueError("Нужна ссылка вида https://t.me/имя_бота")
    if s.lower().startswith("t.me/"):
        s = "https://" + s
    if not _URL.match(s):
        raise ValueError("Нужна ссылка, начинающаяся с https:// (или @ник для менеджера)")
    return s


def _apply(key: str, value: str | None) -> None:
    if key == "manager":
        if value is None:
            settings.support_url = _ENV["support_url"]
            settings.manager_username = _ENV["manager_username"]
        else:
            nick = tg_nick(value)
            settings.support_url = value
            # В текстах («напиши {manager}») — @ник, если это t.me-ссылка, иначе сама ссылка.
            settings.manager_username = f"@{_TME.match(value).group(1)}" if nick else value
    else:
        setattr(settings, key, _ENV[key] if value is None else value)


async def init() -> None:
    """Создать таблицу и применить сохранённые значения (зовётся на старте бота)."""
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.commit()
        rows = await (await db.execute("SELECT key,value FROM bot_link")).fetchall()
    for row in rows:
        if row["key"] in BY_KEY:
            _overrides[row["key"]] = row["value"]
            _apply(row["key"], row["value"])


async def set_link(key: str, value: str, uid: int) -> None:
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("INSERT INTO bot_link(key,value,updated_by,updated_at) VALUES(?,?,?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_by=excluded.updated_by,"
                         "updated_at=excluded.updated_at", (key, value, uid, int(time.time())))
        await db.commit()
    _overrides[key] = value
    _apply(key, value)


async def reset_link(key: str) -> None:
    async with connection() as db:
        await db.execute(SCHEMA)
        await db.execute("DELETE FROM bot_link WHERE key=?", (key,))
        await db.commit()
    _overrides.pop(key, None)
    _apply(key, None)


def current(key: str) -> str:
    if key == "manager":
        return manager_url()
    return getattr(settings, key) or ""


def source(key: str) -> str:
    if key in _overrides:
        return "админка"
    return "переменная сервера" if current(key) else "не задана"


def manager_url() -> str:
    """Куда ведёт «менеджер». '' — менеджер не задан или все варианты ведут на самого бота.

    Порядок: ссылка из админки → MANAGER_USERNAME → SUPPORT_URL. Ссылка на самого бота
    (в т.ч. с ?start=…) пропускается: из-за неё «Помощь с оплатой» открывала бот (ШЕФ 05.12)."""
    nick = settings.manager_username.strip().lstrip("@")
    if "manager" in _overrides:
        candidates = [settings.support_url]
    else:
        candidates = [f"https://t.me/{nick}" if nick and "/" not in nick else settings.manager_username.strip(),
                      settings.support_url]
    own = tg_nick(settings.bot_public_url)
    for url in candidates:
        url = (url or "").strip()
        if not url:
            continue
        if url.lower().startswith("t.me/"):
            url = "https://" + url
        if own and tg_nick(url) == own:
            continue
        return url
    return ""


def is_telegram_link(url: str) -> bool:
    return bool(_TME_ANY.match(url or ""))


def main_mini_app_url() -> str:
    """Open the configured bot's Main Mini App from a channel URL button."""
    bot = _TME.fullmatch((settings.bot_public_url or "").strip())
    return f"https://t.me/{bot.group(1)}?startapp" if bot else ""


def manager_label() -> str:
    """Как назвать менеджера в тексте («напиши {manager}»)."""
    url = manager_url()
    m = _TME.match(url)
    return f"@{m.group(1)}" if m else url
