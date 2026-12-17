"""Трекаемые ссылки: url/web_app-кнопки Telegram боту не репортит, поэтому ведём их через
наш редирект /out/<kind>, который пишет клик в lead_actions и форвардит на цель (ШЕФ 23.11:
«видеть каждый пук»). Подпись HMAC — чтобы нельзя было слать чужой tg_id в трекер.

tg_id берётся явно или из contextvar (его ставит ActionLog-middleware на каждый апдейт, а
фоновые пуши — перед сборкой клавиатуры). Нет tg_id → прямая ссылка (fail-open, кнопка живая)."""
from __future__ import annotations

import contextvars
import re
import hashlib
import hmac
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bot.config import settings

KINDS = ("mgr", "plat")
_cur_tg: contextvars.ContextVar[int | None] = contextvars.ContextVar("track_tg", default=None)


_CODE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")


def ref_code() -> str:
    """Our partner link code: PARTNER_CODE, else the code inside PARTNER_REF_URL
    (``…/smart/<code>`` on bdclick.app / binodex.app, or ``?r=`` / ``?ref=``).

    The uploaded MINT sent «Платформа» straight to PARTNER_REF_URL, so a deployment
    that only filled the ref link (no PARTNER_CODE) must keep crediting us."""
    code = (settings.partner_code or "").strip()
    if code:
        return code
    raw = (settings.partner_ref_url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    segs = [s for s in parts.path.split("/") if s]
    if len(segs) >= 2 and segs[0] == "smart" and _CODE.match(segs[1]):
        return segs[1]
    for k, v in parse_qsl(parts.query):
        if k in ("r", "ref") and _CODE.match(v):
            return v
    return ""


def with_ref(url: str) -> str:
    """Pin our partner link code (``r=<PARTNER_CODE>``) on a Binodex platform URL.

    Any visitor who registers from such a link is credited to us, even when they
    are not signed in yet (e.g. the terminal opened in Telegram's browser, or a
    channel button). Only URLs on the platform host are touched; a URL that already
    carries ``r``/``ref`` or a ``/smart/<code>`` link, a third-party tracker, and the
    case with no code at all (see ``ref_code``) are returned unchanged."""
    code = ref_code()
    if not url or not code:
        return url
    try:
        parts = urlsplit(url)
        plat_host = (urlsplit(settings.broker_platform_url).hostname or "").lower()
        host = (parts.hostname or "").lower()
    except ValueError:
        return url
    if not plat_host or host.removeprefix("www.") != plat_host.removeprefix("www."):
        return url
    query = parse_qsl(parts.query, keep_blank_values=True)
    if parts.path.startswith("/smart/") or any(k in ("r", "ref") for k, _ in query):
        return url
    return urlunsplit(parts._replace(query=urlencode([*query, ("r", code)])))


def set_current_tg(tg_id: int | None) -> None:
    _cur_tg.set(tg_id)


def target(kind: str) -> str:
    if kind == "mgr":
        # Менеджер задаётся в «Администрирование → Ссылки» (bot_links). Пусто/ссылка на самого
        # бота → прежний запасной вариант (бот), чтобы url-кнопка не ломала клавиатуру; экран
        # оплаты в этом случае кнопку «Помощь с оплатой» вообще не показывает.
        from bot.services.bot_links import manager_url
        return manager_url() or settings.bot_public_url
    if kind == "plat":
        # «Платформа» видна только зарегистрированным (set_platform_menu) → сразу терминал.
        # Реф-ссылка вела на лендинг с «Начать торговать» — лишний шаг для уже нашего лида.
        raw = (settings.platform_app_url or settings.broker_platform_url).strip()
        try:
            dest = urlsplit(raw)
            if dest.scheme != "https" or not dest.hostname or dest.username is not None or dest.fragment:
                return ""
            if any(ch.isspace() or ch == "\\" for ch in raw):
                return ""
            if dest.port is not None and not 0 < dest.port <= 65535:
                return ""
        except ValueError:
            return ""
        # Older overrides sometimes contain only the domain. Never send the
        # menu to the marketing root or forward a URL fragment.
        # No ?r= here (17.12): «Платформа» is shown only to leads registered through our form, so they
        # are already credited to us, and since ?r= was added the Binodex sections (Digital Options,
        # Profile, Withdraw) stopped loading from this button. The bare terminal URL is what worked.
        return urlunsplit(dest._replace(path=dest.path if dest.path not in ("", "/") else "/trade"))
    return ""


def _secret() -> bytes:
    return (settings.token_encryption_secret or settings.postback_secret or "mint-out").encode()


def sign(tg_id: int, kind: str) -> str:
    return hmac.new(_secret(), f"{tg_id}:{kind}".encode(), hashlib.sha256).hexdigest()[:16]


def verify(tg_id: int, kind: str, sig: str) -> bool:
    return hmac.compare_digest(sign(tg_id, kind), sig or "")


def tracked(kind: str, tg_id: int | None = None) -> str:
    """URL кнопки: через /out/<kind> если знаем лида, иначе прямая цель."""
    dst = target(kind)
    if kind == "mgr":
        # ШЕФ 24.11: через наш /out/mgr кнопка открывалась как ССЫЛКА в браузере Telegram, а не чат
        # менеджера. t.me-кнопка открывает диалог нативно — лид сразу в чате. Клик не трекаем.
        return dst
    tg = tg_id or _cur_tg.get()
    if kind == "plat" and dst and settings.webapp_base:
        # /out/plat keeps signed click attribution and opens the terminal in
        # the same document. Already-issued menu buttons keep working.
        base = f"{settings.webapp_base.rstrip('/')}/out/plat"
        return f"{base}?u={tg}&h={sign(tg, kind)}" if tg else base
    if not tg or not dst:
        return dst
    return f"{settings.webapp_base.rstrip('/')}/out/{kind}?u={tg}&h={sign(tg, kind)}"
