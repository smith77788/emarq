"""Single-message navigation (root-message pattern, ported from phantom).

The home hub and every sub-screen (Аккаунт / Токены / FAQ / Пригласить /
Коммьюнити) live inside ONE message per lead. A click edits it in place via
``edit_message_text`` / ``edit_message_media`` — no new bubbles pile up.

``leads.root_message_id`` stores the id (migration in db/database.py).

    show_screen(bot, chat_id, tg_id, text, kb, source_message_id, photo)
        click came FROM the root  → edit it in place
        click came from elsewhere → strip the source's keyboard, respawn home below
"""
from __future__ import annotations

import json
import logging
import subprocess
from pathlib import Path

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import (
    FSInputFile, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo,
    LinkPreviewOptions, Message,
)

from bot.db.database import get_root_id, save_root_id

logger = logging.getLogger("binodex.root")

_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

ASSETS = Path(__file__).resolve().parent.parent / "assets"
_FILE_IDS_PATH = Path(__file__).resolve().parents[2] / "var" / "screen_file_ids.json"


def _load_file_ids() -> dict[str, dict]:
    try:
        return json.loads(_FILE_IDS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_file_ids: dict[str, dict] = _load_file_ids()


def _asset_file(name: str) -> Path | None:
    """Banner source for ``name``: prefer an .mp4 (video), fall back to .jpg."""
    mp4 = ASSETS / f"{name}.mp4"
    if mp4.exists():
        return mp4
    jpg = ASSETS / f"{name}.jpg"
    from bot.media import image
    jpg = image(jpg)
    return jpg if jpg.exists() else None


def _is_video(name: str) -> bool:
    return (ASSETS / f"{name}.mp4").exists()


# Video dimensions/duration, read once per file via ffprobe and cached. Telegram
# stretches a video when it isn't told width/height — passing the real values
# keeps the original aspect ratio (vertical banners stay vertical).
_video_meta_cache: dict[str, dict | None] = {}


def _video_meta(name: str) -> dict | None:
    if name in _video_meta_cache:
        return _video_meta_cache[name]
    meta: dict | None = None
    mp4 = ASSETS / f"{name}.mp4"
    if mp4.exists():
        try:
            out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,duration",
                 "-of", "csv=p=0:s=,", str(mp4)],
                capture_output=True, text=True, timeout=10, check=True,
            ).stdout.strip()
            w, h, dur = (out.split(",") + ["", "", ""])[:3]
            meta = {"width": int(w), "height": int(h),
                    "duration": int(float(dur)) if dur else None}
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            logger.info("ffprobe failed for %s: %s", name, exc)
            meta = None
    _video_meta_cache[name] = meta
    return meta


def video_meta(name: str) -> dict | None:
    return _video_meta(name)


def _asset_mtime(name: str) -> float | None:
    f = _asset_file(name)
    try:
        return f.stat().st_mtime if f else None
    except OSError:
        return None


def _save_file_ids() -> None:
    try:
        _FILE_IDS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _FILE_IDS_PATH.write_text(json.dumps(_file_ids, indent=1), encoding="utf-8")
    except OSError as exc:
        logger.warning("file_id cache write failed: %s", exc)


def _cached_id(name: str) -> str | None:
    """Cached file_id — only if the asset on disk isn't newer and the media kind
    (photo vs video) still matches (swapping .jpg↔.mp4 invalidates the record)."""
    v = _file_ids.get(name)
    if not isinstance(v, dict):
        return None
    fid, mt, kind = v.get("id"), v.get("mtime"), v.get("kind", "photo")
    want = "video" if _is_video(name) else "photo"
    cur = _asset_mtime(name)
    if not fid or mt is None or kind != want or (cur is not None and cur > mt + 0.5):
        _file_ids.pop(name, None)
        _save_file_ids()
        return None
    return str(fid)


def _remember_file_id(name: str, msg: Message | bool | None) -> None:
    if not isinstance(msg, Message):
        return
    if msg.video:
        fid, kind = msg.video.file_id, "video"
    elif msg.photo:
        fid, kind = msg.photo[-1].file_id, "photo"
    else:
        return
    if _file_ids.get(name, {}).get("id") == fid:
        return
    _file_ids[name] = {"id": fid, "mtime": _asset_mtime(name), "kind": kind}
    _save_file_ids()


def banner_exists(name: str | None) -> bool:
    return bool(name) and _asset_file(name) is not None


def _media_input(name: str) -> str | FSInputFile:
    cached = _cached_id(name)
    if cached:
        return cached
    return FSInputFile(str(_asset_file(name)))


# Public helpers for banners sent outside the root message (e.g. the one-off
# "registered" celebration bubble) — reuse the same file_id cache to avoid
# re-uploading the video on every registration.
def is_video(name: str) -> bool:
    return _is_video(name)


def media_input(name: str) -> str | FSInputFile:
    return _media_input(name)


def remember_banner(name: str, msg: Message | bool | None) -> None:
    _remember_file_id(name, msg)


async def send_or_edit_root(
    bot: Bot,
    chat_id: int,
    tg_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    parse_mode: str = "HTML",
    from_root_message: bool = True,
    photo: str | None = None,
) -> Message | None:
    """Render the lead's root screen.

    from_root_message=True  → edit the current root in place (navigation inside
                              one bubble).
    from_root_message=False → delete the old root, send a fresh one below (so
                              the lead sees it right under their current focus).
    Edit failure (not found / can't edit / photo↔text switch) → respawn too.
    """
    root_id = await get_root_id(tg_id)

    # Telegram caption limit = 1024; message text limit = 4096. Текст длиннее
    # подписи нельзя слать как caption к фото — иначе и edit, и respawn падают,
    # экран пропадает без замены. Длинный текст → без баннера, обычным сообщением.
    if photo and len(text) > 1024:
        photo = None

    if from_root_message and root_id is not None:
        try:
            if photo and banner_exists(photo):
                if _is_video(photo):
                    vm = _video_meta(photo) or {}
                    media = InputMediaVideo(media=_media_input(photo), caption=text,
                                            parse_mode=parse_mode, supports_streaming=True,
                                            width=vm.get("width"), height=vm.get("height"),
                                            duration=vm.get("duration"))
                else:
                    media = InputMediaPhoto(media=_media_input(photo), caption=text,
                                            parse_mode=parse_mode)
                edited = await bot.edit_message_media(
                    chat_id=chat_id, message_id=root_id,
                    media=media, reply_markup=reply_markup,
                )
                _remember_file_id(photo, edited)
            else:
                await bot.edit_message_text(
                    chat_id=chat_id, message_id=root_id, text=text,
                    reply_markup=reply_markup, parse_mode=parse_mode,
                    link_preview_options=_NO_PREVIEW,
                )
            return None
        except TelegramBadRequest as exc:
            if "message is not modified" in str(exc).lower():
                return None
            logger.info("root edit failed tg=%s root=%s — respawning: %s", tg_id, root_id, exc)
        except TelegramForbiddenError:
            return None

    if root_id is not None:
        try:
            await bot.delete_message(chat_id, root_id)
        except (TelegramBadRequest, TelegramForbiddenError):
            pass

    try:
        if photo and banner_exists(photo):
            async def _send_banner():
                if _is_video(photo):
                    vm = _video_meta(photo) or {}
                    return await bot.send_video(
                        chat_id, _media_input(photo), caption=text,
                        reply_markup=reply_markup, parse_mode=parse_mode,
                        supports_streaming=True,
                        width=vm.get("width"), height=vm.get("height"),
                        duration=vm.get("duration"))
                return await bot.send_photo(
                    chat_id, _media_input(photo), caption=text,
                    reply_markup=reply_markup, parse_mode=parse_mode)

            try:
                sent = await _send_banner()
            except TelegramBadRequest as exc:
                if photo not in _file_ids:
                    raise
                logger.info("cached file_id for %s rejected: %s", photo, exc)
                _file_ids.pop(photo, None)
                sent = await _send_banner()
            _remember_file_id(photo, sent)
        else:
            sent = await bot.send_message(chat_id, text, reply_markup=reply_markup,
                                          parse_mode=parse_mode, link_preview_options=_NO_PREVIEW)
    except TelegramForbiddenError:
        return None
    await save_root_id(tg_id, sent.message_id)
    return sent


async def show_screen(
    bot: Bot, chat_id: int, tg_id: int, text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    source_message_id: int | None = None, photo: str | None = None,
) -> None:
    """Show a screen in the lead's root message.

    Click from the root → edit in place. Otherwise strip the source message's
    keyboard (its buttons go dead) and respawn the root below — live keyboard
    only on the freshest screen.
    """
    root_id = await get_root_id(tg_id)
    from_root = root_id is not None and source_message_id == root_id
    if source_message_id is not None and not from_root:
        try:
            await bot.edit_message_reply_markup(
                chat_id=chat_id, message_id=source_message_id, reply_markup=None,
            )
        except (TelegramBadRequest, TelegramForbiddenError):
            pass
    await send_or_edit_root(
        bot=bot, chat_id=chat_id, tg_id=tg_id, text=text, reply_markup=reply_markup,
        from_root_message=from_root, photo=photo,
    )
