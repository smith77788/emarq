"""Owner edits of a post's text (Profit Studio, /postnow, a published channel post).

The owner may rewrite a caption freely, with one rule kept by code: a post about a demo
account stays visibly marked as demo and a sample preview keeps its «sample» mark, because
readers judge deposits by these posts. A demo post whose card carries the big «Демо-счёт»
badge (``badge=True``) is marked by the card, so its text needs no demo words; any other demo
post gets a short «Демо-счёт.» line when the edited text lost it.
"""
from __future__ import annotations

import html
import re

CAPTION_LIMIT = 1024          # Telegram: caption of a photo
TEXT_LIMIT = 4096             # Telegram: text message

_DEMO_WORDS = ("демо", "demo")
_SAMPLE_WORDS = ("образец", "sample")
DEMO_MARK = {"ru": "<i>Демо-счёт.</i>", "en": "<i>Demo account.</i>"}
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


def ensure_marks(text_html: str, lang: str, *, demo: bool = False, sample: bool = False,
                 badge: bool = False) -> str:
    """Append the demo / sample mark when the edited text no longer carries it.
    ``badge``: the post's card shows the big «Демо-счёт» badge, so no demo mark in the text."""
    lang = "ru" if lang == "ru" else "en"
    low = plain(text_html).lower()
    out = text_html.rstrip()
    if demo and not badge and not any(w in low for w in _DEMO_WORDS):
        out += "\n\n" + DEMO_MARK[lang]
    if sample and not any(w in low for w in _SAMPLE_WORDS):
        out += "\n\n" + SAMPLE_MARK[lang]
    return out


_EXAMPLE_WORDS = ("пример", "example", "hypothetical", "иллюстрац")


def ensure_plain_marks(text: str, *, demo: bool = False, example: bool = False) -> str:
    """The same rule for a plain-text post (sent without parse mode): a demo selection keeps a
    short «Демо-счёт.» line, a made-up example keeps «Условный пример, не реальные сделки.»"""
    ru = bool(re.search(r"[А-Яа-яЁё]", text or ""))
    low = (text or "").lower()
    out = (text or "").rstrip()
    if demo and not any(w in low for w in _DEMO_WORDS):
        out += "\n\n" + ("Демо-счёт." if ru else "Demo account.")
    if example and not any(w in low for w in _EXAMPLE_WORDS):
        out += "\n\n" + ("Условный пример, не реальные сделки." if ru else "Hypothetical example, not real trades.")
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
