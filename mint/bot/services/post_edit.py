"""Owner edits of a post's text (Profit Studio, /postnow, a published channel post).

The owner may rewrite a caption freely, with one rule kept by code: a post about a demo
account keeps a visible demo mark and a sample preview keeps its «sample» mark, because
readers judge deposits by these posts. If the edited text lost the mark, it is appended.
"""
from __future__ import annotations

import html
import re

CAPTION_LIMIT = 1024          # Telegram: caption of a photo
TEXT_LIMIT = 4096             # Telegram: text message

_DEMO_WORDS = ("демо", "demo")
_SAMPLE_WORDS = ("образец", "sample")
DEMO_MARK = {"ru": "<i>Демо-счёт: виртуальные деньги, не реальная торговля.</i>",
             "en": "<i>Demo account: virtual money, not real trading.</i>"}
SAMPLE_MARK = {"ru": "<i>ОБРАЗЕЦ: не сделки какого-либо счёта.</i>",
               "en": "<i>SAMPLE: not trades of any account.</i>"}


def plain(text_html: str) -> str:
    """Telegram HTML → the text a reader sees (tags dropped, entities decoded)."""
    return html.unescape(re.sub(r"<[^>]+>", "", text_html or ""))


def from_plain(text: str) -> str:
    """Owner's plain text → safe Telegram HTML."""
    return html.escape((text or "").strip(), quote=False)


def tg_len(text_html: str) -> int:
    """Length as Telegram counts it (UTF-16 units of the visible text)."""
    return len(plain(text_html).encode("utf-16-le")) // 2


def ensure_marks(text_html: str, lang: str, *, demo: bool = False, sample: bool = False) -> str:
    """Append the demo / sample mark when the edited text no longer carries it."""
    lang = "ru" if lang == "ru" else "en"
    low = plain(text_html).lower()
    out = text_html.rstrip()
    if demo and not any(w in low for w in _DEMO_WORDS):
        out += "\n\n" + DEMO_MARK[lang]
    if sample and not any(w in low for w in _SAMPLE_WORDS):
        out += "\n\n" + SAMPLE_MARK[lang]
    return out


def check(text_html: str, *, photo: bool) -> str | None:
    """Error message for Telegram limits, or None."""
    n = tg_len(text_html)
    if not plain(text_html).strip():
        return "Текст пуст."
    limit = CAPTION_LIMIT if photo else TEXT_LIMIT
    if n > limit:
        return f"Текст длиннее {limit} символов ({n}); сократи его."
    return None
