"""Scheduled publishing and local campaign attribution for the BinoDex App community."""
from base64 import b64decode
from collections import Counter
import asyncio
import logging
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNotFound, TelegramRetryAfter
from aiogram.types import (
    BufferedInputFile, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
    InputRichBlockBlockQuotation, InputRichBlockButtons, InputRichBlockParagraph, InputRichBlockPhoto,
    InputRichBlockSectionHeading, InputRichBlockSlideshow, InputRichMessage, Message, RichMessageButton, RichTextCustomEmoji,
)

from pydantic import BaseModel

from bot.config import settings
from bot.editor import banner_art, campaign_posts, channel_funnel, product_story, rich_posts, store, studio_art
from bot.editor.content import ARTICLES, render
from bot.premium_emoji import ROCKET

log = logging.getLogger(__name__)
_publish_lock = asyncio.Lock()


def slots(zone, hours, now=None, days=14):
    tz = ZoneInfo(zone)
    now = datetime.now(tz) if now is None else now.astimezone(tz)
    for offset in range(days):
        day = now.date() + timedelta(days=offset)
        for i, clock in enumerate(hours.split(',')):
            h, m = map(int, clock.split(':'))
            dt = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
            if dt > now:
                yield int(dt.timestamp()), 1 + (day.toordinal() * len(hours.split(',')) + i) % (len(ARTICLES) - 1)


def validate_schedule(zone, clocks, *, max_slots=3):
    ZoneInfo(zone)
    parts = sorted(set(clocks.split(',')))
    if not 1 <= len(parts) <= max_slots:
        raise ValueError(f'Укажи от 1 до {max_slots} времён через запятую')
    for clock in parts:
        if len(clock) != 5 or clock[2] != ':' or not (clock[:2]+clock[3:]).isdigit():
            raise ValueError('Формат времени: 10:00,18:00')
        h, m = map(int, clock.split(':'))
        if h > 23 or m > 59:
            raise ValueError('Неверное время')
    return ','.join(parts)


MIN_DAILY_EDITIONS = 5
MAX_DAILY_TIMES = 16


def daily_destination_counts(hours, program):
    rules = program.get("slots", {})
    channel = private = 0
    for hour in hours.split(","):
        rule = rules.get(hour, {})
        audience = rule.get("audience")
        channel += audience != "bot"
        private += audience in {"bot", "both"} or (
            bool(program.get("feed_since")) and not rule.get("channel_only")
        )
    return channel, private


def fill_daily_slots(hours, program=None):
    program = program or {}
    current = set(hours.split(","))
    preferred = ("09:00", "12:00", "15:00", "18:00", "21:00")
    extra = (f"{hour:02d}:{minute:02d}" for hour in range(8, 23) for minute in (0, 30))
    for clock in (*preferred, *extra):
        channel, private = daily_destination_counts(",".join(sorted(current)), program)
        if channel >= MIN_DAILY_EDITIONS and (not program.get("feed_since") or private >= MIN_DAILY_EDITIONS):
            break
        if clock not in current and len(current) >= MAX_DAILY_TIMES:
            raise ValueError("Для пяти выпусков на каждое направление оставь свободные слоты.")
        current.add(clock)
    return ",".join(sorted(current))


async def seed():
    cfg = await store.channel()
    if not cfg or (await store.funnel_policy(cfg) or {}).get("enabled"):
        return
    for stamp, index in slots(cfg['timezone'], cfg['hours']):
        article = ARTICLES[index]
        await store.enqueue(cfg['chat_id'], render(article), article.category, stamp, index)


def keyboard(post_id, caption=None):
    base = settings.bot_public_url.rstrip('/')
    if not base.startswith('https://t.me/'):
        raise ValueError('Actual Telegram bot identity is not initialized')
    url = f'{base}?start=bbch_{post_id}'
    if caption:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=caption, url=url, style="success",
        )]])
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='Открыть учебный режим', url=url, icon_custom_emoji_id=ROCKET)],
        [InlineKeyboardButton(text='Поделиться BinoDex App', url='https://t.me/share/url?url='+quote(url, safe='')+'&text='+quote('Знакомство с BinoDex App: учебная разминка и разбор шагов.', safe=''))],
    ])


def campaign_images(campaign, rotation):
    """Used by the Telegram sender and the owner preview."""
    if campaign.report_image:
        return [b64decode(campaign.report_image)]
    if campaign.rich:
        if campaign.rich.get("artwork") == "studio" and not campaign.expires:
            return [studio_art.render(campaign)]
        if campaign.rich.get("artwork") == "classic" and not campaign.expires:
            seed = campaign.rich["seed"]
            themes = ("premium", "neon", "terminal", "gold", "minimal")
            title = campaign.headline
            if campaign.highlight and campaign.highlight != title:
                title = f"{title} {campaign.highlight}"
            return [campaign_posts.artwork(replace(campaign, headline=title), themes[seed % len(themes)], creative=seed)]
        return [banner_art.render(campaign)]
    themes = ("premium", "neon", "terminal", "gold", "minimal")
    theme = "premium" if campaign.kind in {"mini_app", "market_grid", "copy_guide"} else themes[rotation % len(themes)]
    slides = product_story.slides(campaign) or [(campaign, "")]
    scenes = {
        "copy_guide": ("copy-leader", "platform", "copy-leader", "copy_guide", "autotrade"),
        "market_grid": ("market-cover", "feature", "withdraw", "autotrade", "contest"),
    }.get(campaign.kind, (None,))
    return [
        campaign_posts.artwork(slide, theme, creative=rotation + i, subtitle=subtitle, scene=scene)
        for i, ((slide, subtitle), scene) in enumerate(zip(slides, scenes, strict=True))
    ]


def _post_button(post_id, campaign, premium):
    """One button like the reference post: brand-green, a premium icon, opens the post's section."""
    from bot.services.channel_copy import split_icon

    url = keyboard(post_id, "BinoDex App").inline_keyboard[0][0].url
    mode = (campaign.rich or {}).get("mode")
    if mode and mode in product_story.allowed_destinations(campaign.kind):
        url = f"{url}_{mode}"
    text, icon = split_icon(campaign.button)
    if premium and icon:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=text, url=url, style="success", icon_custom_emoji_id=icon,
        )]])
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=campaign.button, url=url, style="success")]])


def campaign_buttons(post_id, campaign, *, premium=False):
    if rich_posts.is_post(campaign) and not campaign.destination:
        return _post_button(post_id, campaign, premium)
    if campaign.destination:
        return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text=campaign.button, url=campaign.destination, style="success",
        )]])
    if campaign.report_image:
        from bot.services import bot_links, channel_copy

        base = keyboard(post_id, "MINT").inline_keyboard[0][0].url
        manager = bot_links.manager_url()
        if manager and campaign.kind != "series":
            label = "JOIN US" if campaign.language == "ru" else "MESSAGE US"
            return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label, url=manager, style="success")]])
        destinations = product_story.allowed_destinations(campaign.kind)
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=channel_copy.button(label, campaign.language),
                                 url=f"{base}_{action}", style=style)]
            for action, label, style in (("autotrade", "demo", "danger"), ("deposit", "deposit", "primary"))
            if action in destinations
        ])
    if not product_story.sections(campaign):
        return keyboard(post_id, campaign_posts.channel_action(campaign))
    default = keyboard(post_id, "Открыть MINT" if campaign.language == "ru" else "Open MINT")
    modes = product_story.allowed_destinations(campaign.kind) if settings.webapp_base else ()
    if not modes:
        return default
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=campaign_posts.channel_action(campaign) if mode == "copy"
                             else product_story.mode_label(mode, campaign.language), style="success",
                             url=f"{default.inline_keyboard[0][0].url}_{mode}")]
        for mode in modes
    ])


def _rich_button(button):
    return InputRichBlockButtons(
        buttons=[RichMessageButton(text=button.text, url=button.url, style="success")],
    )


def story_message(post_id, campaign, pictures):
    """Build the single rich channel message and its native attachments."""
    photos = [
        InputRichBlockPhoto(photo=InputMediaPhoto(media=BufferedInputFile(picture, filename=f"mint-{i}.png")))
        for i, picture in enumerate(pictures, 1)
    ]
    buttons = [row[0] for row in campaign_buttons(post_id, campaign).inline_keyboard]
    sections = product_story.sections(campaign)
    blocks = [InputRichBlockSectionHeading(text=campaign.headline, size=2)]
    intro = InputRichBlockParagraph(text=product_story.introduction(campaign))
    footer = product_story.footer(campaign)

    if campaign.kind == "market_grid":
        blocks.extend((intro, InputRichBlockSlideshow(blocks=photos)))
        if len(buttons) == len(sections):
            for (_, detail), button in zip(sections, buttons, strict=True):
                blocks.extend((_rich_button(button),
                               InputRichBlockBlockQuotation(blocks=[InputRichBlockParagraph(text=detail)])))
        else:
            blocks.append(_rich_button(buttons[0]))
    else:
        blocks.extend((photos[0], intro))
        for i, ((title, detail), photo) in enumerate(zip(sections, photos[1:], strict=True), 1):
            blocks.extend((
                InputRichBlockSectionHeading(text=f"{i:02d}. {title}", size=4),
                photo,
                InputRichBlockParagraph(text=detail),
            ))
    if footer:
        blocks.append(InputRichBlockBlockQuotation(blocks=[InputRichBlockParagraph(text=footer)]))
    if campaign.kind == "copy_guide":
        blocks.append(_rich_button(buttons[0]))
    return InputRichMessage(blocks=blocks)



def _brand_keyboard(keyboard, *, verified=False):
    """Convert matching glyphs or add a decorative icon without discarding unmatched text."""
    from bot import premium_emoji
    from bot.services.channel_copy import split_icon

    if not isinstance(keyboard, InlineKeyboardMarkup):
        return keyboard
    rows = []
    for row_index, row in enumerate(keyboard.inline_keyboard):
        branded = []
        for button_index, button in enumerate(row):
            if button.icon_custom_emoji_id:
                branded.append(button)
                continue
            text, icon = split_icon(button.text, brand_only=verified)
            if verified and icon is None and row_index == button_index == 0:
                # The primary action can use a pack mark when its glyph has no exact twin.
                # An unmatched leading glyph can carry meaning: a decorative
                # mark must not replace it. Keep emoji-only labels unchanged.
                text = button.text
                if any(char.isalnum() for char in text) and (mark := premium_emoji.brand_mark()):
                    icon = mark[1]
            branded.append(button.model_copy(update={"text": text, "icon_custom_emoji_id": icon})
                           if icon and text else button)
        rows.append(branded)
    return keyboard.model_copy(update={"inline_keyboard": rows})



def _brand_rich(node):
    """Native rich-message emoji nodes; preserve photos, structure and buttons."""
    from bot.services.channel_copy import brand_spans

    changes = {}
    text = getattr(node, "text", None)
    if isinstance(text, str):
        parts, pos = [], 0
        for start, end, icon in brand_spans(text):
            if start > pos:
                parts.append(text[pos:start])
            parts.append(RichTextCustomEmoji(custom_emoji_id=icon, alternative_text=text[start:end]))
            pos = end
        if parts:
            if pos < len(text):
                parts.append(text[pos:])
            changes["text"] = parts
    for field in ("blocks", "buttons"):
        children = getattr(node, field, None)
        if isinstance(children, list):
            decorated = [_brand_rich(child) for child in children]
            if any(new is not old for new, old in zip(decorated, children, strict=True)):
                changes[field] = decorated
    return node.model_copy(update=changes) if changes else node


def _brand_eligible(campaign):
    if not campaign_posts.caption_above_media(campaign):
        return True
    if channel_funnel.is_scenario_caption(campaign.caption):
        return True
    first = campaign.caption.splitlines()[0].casefold() if campaign.caption else ""
    return first.startswith(("учебный пример · симуляция", "training example · simulation"))


async def prefers_direct_brand_delivery(bot, campaign):
    """Private messages can use a verified set even if the channel copy had to omit it."""
    from bot.premium_emoji import refresh_brand_pack
    from bot.services.channel_posts import premium_on

    return premium_on() and _brand_eligible(campaign) and await refresh_brand_pack(bot)


def _branded_story(story):
    from bot.premium_emoji import brand_mark

    decorated = _brand_rich(story)
    if decorated is not story or (mark := brand_mark()) is None:
        return decorated
    glyph, icon = mark
    heading = story.blocks[0]
    if not isinstance(heading.text, str) or not heading.text:
        return story
    label = [RichTextCustomEmoji(custom_emoji_id=icon, alternative_text=glyph), " " + heading.text]
    return story.model_copy(update={"blocks": [heading.model_copy(update={"text": label}), *story.blocks[1:]]})


_CAPTION_EMOJI = re.compile(r'<tg-emoji emoji-id="(\d+)">')


def _rich_emoji_ids(node):
    # Walk actual rich-text nodes without serializing uploaded files.
    # A valid Telegram receipt must not fail because the request contains an InputFile.
    if isinstance(node, RichTextCustomEmoji):
        yield node.custom_emoji_id
    elif isinstance(node, BaseModel):
        for field in type(node).model_fields:
            yield from _rich_emoji_ids(getattr(node, field, None))
    elif isinstance(node, (tuple, list)):
        for child in node:
            yield from _rich_emoji_ids(child)


def _verified_caption(plain):
    from bot.premium_emoji import brand_mark
    from bot.services.channel_copy import premium

    # One inaccessible legacy id can cause Telegram to reject the whole HTML payload.
    # Once Telegram has verified the pack, use only its ids for this edition.
    caption = premium(plain, brand_only=True)
    if caption == plain and (mark := brand_mark()):
        glyph, icon = mark
        return f'<tg-emoji emoji-id="{icon}">{glyph}</tg-emoji> {plain}'
    return caption


@lru_cache(maxsize=512)
def _log_brand_receipt(scope, post_id, kind, requested, retained):
    log.info("Editorial brand receipt: %s post %s %s requested=%d retained=%d",
             scope, post_id, kind, requested, retained)


def _note_brand_receipt(sent, scope, post_id, *, ids, caption="", story=None, keyboard=None):
    """Count requested IDs retained in the API receipt, not client rendering or text positions."""
    if not isinstance(sent, Message):
        return
    if story is not None:
        requested = _rich_emoji_ids(story)
        rendered = sent.rich_message
        accepted = _rich_emoji_ids(rendered) if rendered else []
        kind = "rich"
    else:
        requested = _CAPTION_EMOJI.findall(caption)
        accepted = [entity.custom_emoji_id for entity in sent.caption_entities or ()
                    if entity.type == "custom_emoji"]
        kind = "caption"
    requested_ids = Counter(icon for icon in requested if icon in ids)
    count = requested_ids.total()
    if count:
        # An accepted ID from the same pack is not evidence that the requested
        # ID survived. Multiset intersection also caps duplicate receipt IDs.
        retained = (requested_ids & Counter(accepted)).total()
        _log_brand_receipt(scope, post_id, kind, count, retained)
    if isinstance(keyboard, InlineKeyboardMarkup):
        requested_buttons = sum(button.icon_custom_emoji_id in ids
                                for row in keyboard.inline_keyboard for button in row)
        if requested_buttons:
            rows = sent.reply_markup.inline_keyboard if sent.reply_markup else ()
            accepted_buttons = sum(
                expected.icon_custom_emoji_id in ids
                and expected.icon_custom_emoji_id == actual.icon_custom_emoji_id
                for requested_row, accepted_row in zip(keyboard.inline_keyboard, rows, strict=False)
                for expected, actual in zip(requested_row, accepted_row, strict=False)
            )
            _log_brand_receipt(scope, post_id, "buttons", requested_buttons, accepted_buttons)


async def send_campaign(bot, chat_id, post_id, campaign, pictures, *, reply_markup=None):
    """Use the same Telegram layout for production and owner previews."""
    from bot.premium_emoji import verified_brand_ids
    from bot.services.channel_posts import premium_on

    branded = premium_on() and _brand_eligible(campaign)
    verified = False
    scope = "bot" if isinstance(chat_id, int) and chat_id > 0 else "channel"
    if branded:
        from bot.premium_emoji import refresh_brand_pack

        verified = await refresh_brand_pack(bot)
    if len(pictures) > 1:
        kwargs = {"reply_markup": reply_markup} if reply_markup else {}
        plain_story = story_message(post_id, campaign, pictures)
        premium_story = _branded_story(plain_story) if verified else plain_story
        stories = [premium_story, plain_story] if premium_story is not plain_story else [plain_story]
        ids = verified_brand_ids()
        for story in stories:
            try:
                sent = await bot.send_rich_message(chat_id=chat_id, rich_message=story, **kwargs)
                _note_brand_receipt(sent, scope, post_id, ids=ids, story=premium_story)
                return sent
            except TelegramNotFound:
                break
            except TelegramBadRequest:
                # Explicit rejection only: retry identical rich layout without
                # custom nodes; unknown network results are never replayed.
                continue
        log.info("Telegram rich layout unavailable for post %s; sending the cover and caption", post_id)
    picture = pictures[0]
    photo = BufferedInputFile(picture, filename="binodex-post.png") if isinstance(picture, bytes) else picture
    # Reference-form posts go with BinoDex App premium emoji first. A bot without the right to custom
    # emoji in this chat gets a Bad Request; the same post then goes with ordinary emoji.
    plain_caption = campaign_posts.publication_caption(campaign)
    plain_keyboard = reply_markup if reply_markup is not None else campaign_buttons(post_id, campaign)
    variants = [(plain_caption, plain_keyboard)]
    if branded:
        if verified:
            branded_caption = _verified_caption(plain_caption)
            branded_keyboard = _brand_keyboard(plain_keyboard, verified=True)
        else:
            branded_caption = campaign_posts.publication_caption(campaign, premium=True)
            branded_keyboard = _brand_keyboard(plain_keyboard)
        if branded_caption != plain_caption or branded_keyboard != plain_keyboard:
            variants.insert(0, (branded_caption, branded_keyboard))
    # The pack may refresh while a request is in flight or during fallback.
    ids = verified_brand_ids()
    for index, (caption, markup) in enumerate(variants):
        try:
            sent = await bot.send_photo(
                chat_id=chat_id, photo=photo, caption=caption, parse_mode="HTML", reply_markup=markup,
                show_caption_above_media=campaign_posts.caption_above_media(campaign) or None,
            )
            _note_brand_receipt(sent, scope, post_id, ids=ids, caption=variants[0][0], keyboard=variants[0][1])
            return sent
        except TelegramBadRequest as exc:
            if index == len(variants) - 1:
                raise
            # An explicit rejection of the keyboard does not require losing
            # the verified emoji in the caption. Try the same text with plain buttons.
            error = exc.message.lower()
            button_rejected = any(word in error for word in ("button", "reply markup", "icon_custom_emoji_id"))
            if markup != plain_keyboard and caption != plain_caption and button_rejected:
                variants.insert(index + 1, (caption, plain_keyboard))
            log.info("Editorial emoji fallback for %s post %s (button rejected: %s)", scope, post_id, button_rejected)
    raise RuntimeError("unreachable")


async def notify_owner(bot, text):
    cfg = await store.channel()
    if cfg:
        try:
            await bot.send_message(cfg['owner_id'], text + '\nПанель: /channel')
        except Exception:
            log.warning('Could not notify channel owner')


async def deliver(bot, post_id=None, *, profit_revision=None, profit_owner=None, allow_legacy=None,
                  manual_binding_owner=None, manual_revision=None, allow_queued_funnel=False):
    from bot.services.runtime_flags import pushes_halted

    if pushes_halted():
        return False
    allow_legacy = settings.editor_posts_enabled if allow_legacy is None else allow_legacy
    if post_id is not None:
        queued = await store.launch_bot_only(post_id, owner=manual_binding_owner, revision=manual_revision)
        if queued is not None:
            return queued
    async with _publish_lock:
        post = await store.claim(post_id, profit_revision=profit_revision, profit_owner=profit_owner,
                                 allow_legacy=allow_legacy, allow_funnel=True, manual_binding_owner=manual_binding_owner,
                                 manual_revision=manual_revision, allow_queued_funnel=allow_queued_funnel)
        if post is None:
            return False
        try:
            funnel = post.get("media_type") == "funnel"
            kb = None if funnel or post["category"] == "profit" else keyboard(post["id"])
            image = Path(__file__).resolve().parents[3] / 'assets/cards/in-market.jpg'
            if funnel:
                campaign, rotation = channel_funnel.unpack(post)
                if campaign.expires and campaign.expires <= time.time():
                    await store.finish(post["id"], "missed", error="offer expired")
                    return False
                pictures = await asyncio.to_thread(campaign_images, campaign, rotation)
                # Recheck after rendering, so a delayed offer is never sent.
                if campaign.expires and campaign.expires <= time.time():
                    await store.finish(post["id"], "missed", error="offer expired")
                    return False
                sent = await send_campaign(bot, post["chat_id"], post["id"], campaign, pictures)
            elif post.get('media_type') == 'photo':
                sent = await bot.send_photo(post['chat_id'], post['media_id'], caption=post['body'], parse_mode='HTML', reply_markup=kb)
            elif post.get('media_type') == 'video':
                sent = await bot.send_video(post['chat_id'], post['media_id'], caption=post['body'], parse_mode='HTML', reply_markup=kb)
            elif image.exists() and len(post['body']) < 900:
                sent = await bot.send_photo(post['chat_id'], FSInputFile(image), caption=post['body'], parse_mode='HTML', reply_markup=kb)
            else:
                sent = await bot.send_message(post['chat_id'], post['body'], parse_mode='HTML', reply_markup=kb)
        except TelegramRetryAfter as exc:
            if post.get("media_type") == "funnel":
                status = "draft" if post["status"] == "draft" else "queued"
                await store.retry_funnel(post["id"], int(time.time()) + exc.retry_after + 2, status=status)
                return False
            # Telegram explicitly rejected this request; no message was accepted.
            async with store.connection() as db:
                if post['category'] == 'profit':
                    await db.execute("UPDATE editor_post SET status='draft',error='rate_limited' WHERE id=? AND status='sending'", (post['id'],))
                else:
                    await db.execute("UPDATE editor_post SET status='queued',due_at=? WHERE id=? AND status='sending'", (int(time.time()) + exc.retry_after + 2, post['id']))
                await db.commit()
            return False
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            await store.finish(post['id'], 'failed', error=type(exc).__name__, pause_reason="telegram_rejected")
            log.warning('Channel editor paused after explicit Telegram rejection: %s', type(exc).__name__)
            await notify_owner(bot, 'Редактор канала на паузе: Telegram отклонил публикацию. Проверь права бота и очередь.')
            return False
        except asyncio.CancelledError:
            await store.finish(post['id'], 'uncertain', error='cancelled during send; review channel')
            raise
        except Exception as exc:
            await store.finish(post['id'], 'uncertain', error=type(exc).__name__, pause_reason="uncertain")
            log.warning('Channel delivery uncertain; automatic retry disabled: %s', type(exc).__name__)
            await notify_owner(bot, 'Редактор канала на паузе: доставка поста не подтверждена. Проверь сам канал и отметь проверку в очереди. Автоматического повтора нет.')
            return False
        await store.finish(post['id'], 'sent', message_id=sent.message_id)
        if post['category'] == 'welcome':
            try:
                await bot.pin_chat_message(post['chat_id'], sent.message_id, disable_notification=True)
            except Exception as exc:
                log.warning('Welcome sent but could not pin it: %s', type(exc).__name__)
        return True


async def tick(bot, *, legacy=False, seed_legacy=False, now=None):
    from bot import admin_access
    from bot.services.runtime_flags import pushes_halted

    if pushes_halted():
        return
    cfg = await store.channel()
    if not cfg or not cfg["enabled"]:
        return
    autopilot = await store.funnel_policy(cfg)
    if autopilot and autopilot["enabled"]:
        if not await admin_access.allowed(cfg["owner_id"], "owner"):
            return
        await channel_funnel.enqueue_due({**cfg, "policy": autopilot}, autopilot["language"], now or datetime.now(timezone.utc))
    elif legacy:
        if seed_legacy:
            await seed()
    else:
        return
    await deliver(bot, allow_legacy=legacy)


async def scheduler(bot, *, legacy_enabled=False):
    last_seed = 0
    log.info("BinoDex App channel editor scheduler started")
    while True:
        try:
            legacy = legacy_enabled and settings.editor_posts_enabled
            reseed = legacy and time.time() - last_seed >= 3600
            await tick(bot, legacy=legacy, seed_legacy=reseed)
            if reseed:
                last_seed = time.time()
        except Exception:
            log.exception("Channel editor tick failed")
        await asyncio.sleep(30)
