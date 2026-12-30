"""Recipient-specific copies of editorial publications."""
from collections import Counter
from dataclasses import replace
from datetime import datetime
import json
import logging
from pathlib import Path
import re

from bot.editor import product_story, rich_posts
from bot.i18n import SUPPORTED_LANGS, detect_lang, resolve_lang, t

COPY = json.loads((Path(__file__).parents[1] / "i18n" / "editorial_locales.json").read_text(encoding="utf-8"))
PRODUCTS = {
    "mini_app": ("📱", "btn_chan_open"),
    "feature": ("📱", "btn_chan_open"),
    "market_grid": ("📈", "btn_start_trading"),
    "copy_guide": ("⚡", None),
    "autotrade": ("🚀", "btn_launch_demo"),
    "deposit": ("💰", "btn_topup"),
    "withdraw": ("💸", "btn_withdraw"),
    "referral": ("🎁", "btn_invite"),
}
_TOPICS = {kind: topic for topic, kind in rich_posts.KINDS.items()}
_FACTS = re.compile(r"https?://[^\s]+|@[\w]+|[0-9]+(?:[.,][0-9]+)*%?")
log = logging.getLogger(__name__)


def recipient_language(saved, country=None, *, locked=False):
    saved = saved if saved in SUPPORTED_LANGS else detect_lang(saved) if saved else None
    if locked and saved:
        return saved
    if not saved or saved == "ru":
        return resolve_lang(saved, country)
    return saved


def _translated_product(campaign, language, rotation):
    kind = campaign.kind
    key = "mini_app" if kind == "feature" else kind
    rich = dict(campaign.rich or {})
    mode = rich.get("mode")
    topic = _TOPICS.get(key)
    if language in {"ru", "en"} and kind == "market_grid" and not mode:
        return replace(product_story.market_story(language, edition=rotation), audience=campaign.audience,
                       channel_only=campaign.channel_only)
    if language in {"ru", "en"} and kind == "copy_guide" and product_story.sections(campaign):
        title = "Копитрейдинг" if language == "ru" else "Copy trading"
        return product_story.copy_story(replace(campaign, language=language, headline=title, highlight=title),
                                        edition=rotation)
    if language in {"ru", "en"} and topic:
        edition = rich.get("edition", rotation)
        if mode and kind == "market_grid":
            pools = rich_posts.POOLS[topic][language]
            index = next(i for i, pool in enumerate(pools) if pool.mode == mode)
            edition = edition // len(pools) * len(pools) + index
        post = rich_posts.campaign(topic, language, edition)
        return replace(campaign, language=language, headline=post.headline, highlight=post.highlight,
                       caption=post.caption, button=post.button, story_text=None, rich={**post.rich, **rich, "style": "post"})

    copy = COPY.get(language)
    if not copy:
        return None
    emoji, button_key = PRODUCTS[kind]
    name = t(button_key, lang=language) if button_key else ""
    description = copy["markets" if kind == "market_grid" else key]
    title = name
    if kind == "mini_app" or kind == "feature":
        title = "BinoDex App"
    if kind == "copy_guide":
        title, description = description
        name = title
        rich["mode"] = "copy"
    if kind == "market_grid":
        market = product_story.mode_label(mode, language) if mode else "BinoDex App"
        title = market if mode else name
        description = description.format(market=market)
    rich.update(style="post", visual=rich.get("visual") or rich_posts.VISUALS[key], seed=rich.get("seed", rotation))
    return replace(campaign, language=language, headline=title, highlight="", story_text=None,
                   caption=f"{emoji} {title}\n\n{description}", button=f"{emoji} {name}", rich=rich)


def _stock_product(campaign):
    if campaign.kind not in PRODUCTS or campaign.expires or campaign.destination or campaign.story_text:
        return False
    if (campaign.rich or {}).get("owner_edited"):
        return False
    if rich_posts.is_post(campaign):
        parts = campaign.caption.split("\n\n")
        return len(parts) == 3 and parts[-1].startswith("✅ ")
    return campaign.kind in {"market_grid", "copy_guide"} and bool(product_story.sections(campaign))


async def localize(campaign, language, rotation):
    if language == campaign.language:
        return campaign
    if campaign.report_image and campaign.report_source and language in {"ru", "en"}:
        from bot.editor import channel_funnel

        at, edition = campaign.report_source
        try:
            report = await channel_funnel.report_campaign(campaign.kind, language, datetime.fromisoformat(at), edition)
        except (OSError, ValueError):
            log.warning("Could not render editorial report in %s; trying caption translation", language, exc_info=True)
        else:
            return replace(campaign, language=language, headline=report.headline, highlight=report.highlight,
                           caption=report.caption, report_image=report.report_image)
    if _stock_product(campaign):
        stock = _translated_product(campaign, language, rotation)
        if stock:
            return stock

    # Owner text and time-limited terms need a translation of the actual edition.
    from bot.services import translate

    fields = {"caption": campaign.caption, "headline": campaign.headline}
    if campaign.highlight and campaign.highlight != campaign.headline and not campaign.expires:
        fields["highlight"] = campaign.highlight
    if campaign.button:
        fields["button"] = campaign.button
    translated = await translate.editorial(fields, campaign.language, language)
    if not translated or any(Counter(_FACTS.findall(value)) != Counter(_FACTS.findall(translated[key]))
                             for key, value in fields.items()):
        return None
    caption = translated["caption"]
    if caption == campaign.caption or len(caption.encode("utf-16-le")) // 2 > 1024:
        return None
    if campaign.badge and campaign.expires and campaign.badge in campaign.caption and campaign.badge not in caption:
        return None
    if campaign.language == "ru" and language not in {"uk", "mk", "sr"} and re.search(r"[А-Яа-яЁё]", caption):
        return None
    # Old rich slides and report images contain text in the source language.
    rich = dict(campaign.rich or {})
    if campaign.report_image or rich.get("training_example"):
        rich["training_example"] = True
    rich.update(style="banner" if campaign.expires else "post",
                visual=rich.get("visual") or rich_posts.VISUALS.get(campaign.kind, "chart"),
                seed=rich.get("seed", rotation))
    if campaign.kind == "copy_guide":
        rich["mode"] = "copy"
    return replace(campaign, language=language, headline=translated["headline"],
                   highlight=campaign.highlight if campaign.expires else translated.get("highlight", ""),
                   caption=translated["caption"], button=translated.get("button", ""), story_text=None,
                   report_image=None, rich=rich)


def private_buttons(post_id, campaign, source):
    from bot.editor import service

    if source.expires and campaign is not source:
        keyboard = service.campaign_buttons(post_id, source)
        keyboard.inline_keyboard[0][0].text = campaign.button
        return keyboard
    if source.report_image and campaign is not source:
        keyboard = service.campaign_buttons(post_id, source)
        for row in keyboard.inline_keyboard:
            for button in row:
                if button.url.endswith("_autotrade"):
                    button.text = t("btn_launch_demo", lang=campaign.language)
                elif button.url.endswith("_deposit"):
                    button.text = t("btn_topup", lang=campaign.language)
        return keyboard
    if source.kind == "market_grid" and product_story.sections(source):
        from bot.config import settings
        from bot.registration import cabinet_url
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

        if settings.webapp_base:
            label = {"ru": "Открыть торговлю", "en": "Open trading"}.get(campaign.language)
            label = label or t("btn_start_trading", lang=campaign.language)
            return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
                text=label, style="success", web_app=WebAppInfo(url=f"{cabinet_url(campaign.language)}&tab=trade"),
            )]])
    return service.campaign_buttons(post_id, campaign)
