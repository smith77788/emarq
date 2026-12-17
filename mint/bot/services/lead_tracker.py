"""Трекер лида — по каждому лиду: что жал, когда, и после чего пропал.

Карточки в том же виде, что карточки трафика в Events-канале (шапка · 🤖 MINT AUTOBOT ·
━━━ · гео/время · лид · баер/метка · путь с ⏱ между шагами · статус):
  • journey_card(tg_id) — путь одного лида по секундам (/journey <tg_id>)
  • drops_card(...)     — после каких кнопок уходят (/drops [часы] [дни])
Данные — таблица lead_actions (клики/команды/сообщения из бота + шаги мини-апки реги)
и funnel_events (подшаги воронки). Время — Kyiv.
"""
from __future__ import annotations

import html
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from bot.config import settings
from bot.db.database import drop_report, get_lead, lead_journey

KYIV = ZoneInfo("Europe/Kyiv")
DIV = "━" * 16
HEAD_BOT = "🤖 MINT AUTOBOT"
_MAX_STEPS_SHOWN = 45

# Точное совпадение (kind:action) → человеческое название. Названия кнопок = русская
# локаль бота (то, что видит лид), в «ёлочках».
_EXACT: dict[str, str] = {
    "cb:reg:intro": "нажал «Создать аккаунт»",
    "cb:reg:create": "нажал «Создать аккаунт» (из пуша)",
    "cb:reg:resend": "нажал «Отправить код ещё раз»",
    "cb:reg:change_email": "нажал «Сменить почту»",
    "app:reg:open": "📝 открыл форму регистрации",
    "app:reg:code_sent": "📧 ввёл почту — код отправлен",
    "app:reg:email_bad": "❌ ввёл неверную почту",
    "app:reg:code_send_fail": "❌ код не ушёл (ошибка Binodex)",
    "app:reg:code_bad": "❌ код неверного формата",
    "app:reg:code_wrong": "❌ ввёл неверный код",
    "app:reg:done": "✅ ЗАРЕГИСТРИРОВАЛСЯ",
    "msg:email": "✉️ прислал почту в чат",
    "msg:code": "🔢 прислал код в чат",
    "msg:text": "💬 написал сообщение",
    "msg:web_app_data": "📲 данные из мини-апки",
    "cb:trade:start": "нажал «Начать торговлю / Главное меню»",
    "cb:demo:start": "нажал «Запустить АВТОТРЕЙД ДЕМО»",
    "cb:demo:cust": "нажал «Своя сумма»",
    "cb:demo:stop": "нажал «⏹ Остановить»",
    "cb:demo:share": "нажал «Поделиться результатом»",
    "cb:demo:copylink": "скопировал инвайт-ссылку",
    "cb:demo:invite": "нажал «Пригласить друзей»",
    "cb:demo:faq": "нажал «FAQ»",
    "cb:demo:levels": "нажал «Уровни»",
    "cb:demo:tokens": "нажал «Минты»",
    "cb:demo:account": "нажал «Мой аккаунт»",
    "cb:demo:settings": "нажал «Настройки»",
    "cb:real:start": "💰 нажал «Пополнить / Зарабатывать на реале»",
    "app:out:mgr": "💬 нажал «Написать менеджеру» (ушёл в чат менеджера)",
    "app:out:plat": "🌐 открыл платформу Binodex (кнопка «Платформа»)",
    "app:pay:sdk_ok": "✅ Віджет оплати: SDK завантажився",
    "app:pay:sdk_fail": "❌ Віджет оплати: SDK НЕ завантажився",
    "app:pay:mount_ok": "✅ Віджет оплати: запущено",
    "app:pay:frame_ok": "✅ Віджет оплати: вікно Binodex з'явилось",
    "app:pay:frame_timeout": "❌ Віджет оплати: вікно Binodex НЕ з'явилось (12 с)",
    "app:pay:el_fallback": "⚠️ Віджет оплати: нова форма не запустилась → запасне вікно",
    "app:pay:credited": "💎 Віджет оплати: ЗАРАХОВАНО",
    "app:pay:jserr": "❌ Віджет оплати: помилка JS",
    "app:pay:fail": "❌ Віджет оплати: збій запуску",
    "app:pay:open": "💰 открыл «Пополнить здесь» (виджет в мини-апке)",
    "app:pay:platform": "💰 нажал «Пополнить на платформе» (ушёл на Binodex)",
    "app:pay:wd_open": "💸 открыл «Вывести здесь» (виджет)",
    "app:pay:wd_platform": "💸 нажал «Вывести на платформе»",
    "cb:live:start": "нажал «Запустить АВТОТРЕЙД» (реал)",
    "cb:real:withdraw": "нажал «Вывести»",
    "cb:acc:togglemode": "переключил «Демо / Реал»",
    "cb:acc:relogin": "нажал «Перезайти»",
    "cb:set:strat": "открыл выбор стратегии",
    "cb:set:exp": "открыл выбор экспирации",
    "cb:set:lang": "открыл выбор языка",
    "cb:gift:claim": "🎁 нажал «Забрать бонус»",
}
# Префиксы (для кнопок с параметром). Значение может содержать {v} — хвост после префикса.
_PREFIX: tuple[tuple[str, str], ...] = (
    ("cb:demo:pair:", "выбрал пару"),
    ("cb:demo:dir:", "нажал ПОКУПКА/ПРОДАЖА (старая кнопка)"),
    ("cb:demo:stake:", "выбрал сумму сделки ${v}"),
    ("cb:strat:", "выбрал стратегию {v}"),
    ("cb:lock:", "тапнул закрытую стратегию {v}"),
    ("cb:set:exp:", "выбрал экспирацию {v}"),
    ("cb:set:lang:", "выбрал язык {v}"),
    ("cb:wheel:", "🎡 колесо (старая кнопка)"),
    ("cb:wu:go:", "🎮 разминка: запустил уровень {v}"),
    ("wu:done:", "🏁 разминка: прошёл уровень {v}"),
    ("cb:wu:unlock", "🔓 разминка: нажал «Открыть демо»"),
    ("cb:wu:faq", "❓ разминка: FAQ"),
    ("cb:wu:skip", "⏭ разминка: пропустил"),
    ("cb:wu:back", "↩️ разминка: назад"),
)
_STEP_NAME: dict[str, str] = {
    "A1": "увидел стартовый экран", "A2": "открыл интро регистрации", "A3": "код отправлен",
    "W0": "разминка: приветствие", "W1": "разминка: уровень 1", "W2": "разминка: уровень 2",
    "W3": "разминка: уровень 3", "W4": "разминка: уровень 4", "W5": "разминка: все 5 уровней",
    "B1": "зарегистрирован", "B2": "запустил скан", "B3": "получил сигнал",
    "B4": "дошёл до выбора суммы", "B5": "запустил демо-серию", "B6": "досмотрел демо-результат",
    "C1": "C1", "C2": "открыл окно депозита", "D1": "задепал", "D2": "D2", "D3": "D3", "D4": "D4",
}
_DIGITS = re.compile(r"[0-9]+")


def human(kind: str, action: str, *, generic: bool = False) -> str:
    """Человеческое название действия. generic=True — без конкретных значений (для сводки)."""
    if kind == "step":
        return f"📍 шаг {action}: {_STEP_NAME.get(action, action)}"
    if kind == "cmd":
        if action.startswith("/start"):
            p = action[6:].strip()
            if not p:
                return "▶️ /start"
            if p.startswith("ref_"):
                return "▶️ /start по реф-ссылке"
            if p in ("deposit", "dep"):
                return "▶️ /start по ссылке депозита"
            return "▶️ /start с меткой трафика" if generic else f"▶️ /start · метка {p.split('__')[0]}"
        return f"⌨️ команда {action}"
    key = f"{kind}:{action}"
    if key in _EXACT:
        return _EXACT[key]
    for pref, label in _PREFIX:
        if key.startswith(pref):
            if generic:
                return label.replace(" ${v}", "").replace(" {v}", "")
            return label.replace("{v}", key[len(pref):])
    if kind == "msg":
        return f"📎 прислал {action}"
    return f"нажал [{_DIGITS.sub('#', action) if generic else action}]"


def _fmt_delta(seconds: float) -> str:
    s = int(abs(seconds))
    d, r = divmod(s, 86400)
    h, r = divmod(r, 3600)
    m, s2 = divmod(r, 60)
    if d:
        return f"{d}д {h}ч" if h else f"{d}д"
    if h:
        return f"{h}ч {m}м" if m else f"{h}ч"
    if m:
        return f"{m}м {s2}с" if s2 and m < 10 else f"{m}м"
    return f"{s}с"


def _flag(code: str) -> str:
    code = (code or "").strip()
    if len(code) != 2 or not code.isalpha():
        return ""
    base = 0x1F1E6
    return chr(base + ord(code[0].upper()) - 65) + chr(base + ord(code[1].upper()) - 65)


def _kyiv(ts: int, fmt: str = "%H:%M:%S") -> str:
    return datetime.fromtimestamp(ts, KYIV).strftime(fmt)


def _buyer_lines(src: str | None) -> list[str]:
    from web.oauth_app import _parse_buyer_tag  # та же атрибуция, что в карточках трафика
    buyer, label = _parse_buyer_tag(src)
    out = [f"👤 Баер: <b>{html.escape(buyer)}</b>" if buyer else "👤 Баер: <i>не определён</i>"]
    if label:
        out.append(f"🏷 Метка: <b>{html.escape(label)}</b>")
    return out


async def journey_card(tg_id: int) -> str | None:
    rows = await lead_journey(tg_id, limit=400)
    if not rows:
        return None
    lead = await get_lead(tg_id) or {}
    now = int(time.time())
    country = str(lead.get("country") or "").upper()
    geo = f"{_flag(country)} {country}".strip() or "—"
    who = f"tg <code>{tg_id}</code>"
    if lead.get("first_name"):
        who += f" · {html.escape(str(lead['first_name']))}"
    if lead.get("email"):
        who += f" · {html.escape(str(lead['email']))}"

    if lead.get("live_unlocked"):
        stage = "💎 задепал"
    elif lead.get("access_token_enc"):
        stage = "🟡 зарегистрирован, депа нет"
    else:
        stage = "⚪️ не зарегистрирован"

    lines = ["🧭 <b>ПУТЬ ЛИДА</b>", HEAD_BOT, DIV,
             f"{geo}  ·  старт {_kyiv(rows[0][0], '%H:%M · %d.%m')}",
             f"👤 {who}", *_buyer_lines(lead.get("src")),
             f"🚦 Стадия: <b>{stage}</b>",
             f"🖱 Действий: <b>{sum(1 for r in rows if r[1] != 'step')}</b>"]

    shown = rows[-_MAX_STEPS_SHOWN:]
    path: list[str] = []
    if len(rows) > len(shown):
        path.append(f"… ещё {len(rows) - len(shown)} раньше")
    prev: int | None = None
    for ts, kind, action, detail in shown:
        label = html.escape(human(kind, action))
        if detail:
            label += f": «{html.escape(detail[:80])}»"
        if prev is None:
            path.append(f"🕐 {label}  {_kyiv(ts, '%d.%m %H:%M:%S')}")
        else:
            path.append(f"     → {label}  {_kyiv(ts)}  (⏱ {_fmt_delta(ts - prev)})")
        prev = ts
    lines.append("<blockquote expandable>" + "\n".join(path) + "</blockquote>")

    last_ts, last_kind, last_action, _ = rows[-1]
    idle = now - last_ts
    last_h = html.escape(human(last_kind, last_action))
    if idle >= 3600:
        lines.append(f"🔴 <b>Пропал после:</b> {last_h}\n      тишина {_fmt_delta(idle)}")
    else:
        lines.append(f"🟢 <i>активен — последнее действие {_fmt_delta(idle)} назад:</i> {last_h}")
    return "\n".join(lines)[:4090]


def _bar(pct: float, width: int = 10) -> str:
    n = round(pct / 100 * width)
    return "▓" * n + "░" * (width - n)


async def drops_card(idle_h: int = 1, days: int = 7, top: int = 15) -> str:
    since = int(time.time()) - days * 86400
    total, rows = await drop_report(idle_h * 3600, since,
                                    exclude=frozenset(settings.admin_ids))
    lines = ["🚪 <b>ГДЕ ТЕРЯЕМ ЛИДОВ</b>", HEAD_BOT, DIV,
             f"🗓 за {days}д  ·  ушёл = тишина ≥{idle_h}ч",
             f"👥 Лидов с действиями: <b>{total}</b>"]
    if not rows:
        lines.append("\n<i>Данных пока нет — клики копятся с момента включения трекера.</i>")
        return "\n".join(lines)
    # Склеиваем по человеческому названию (разные суммы/пары → одна строка).
    agg: dict[str, list[int]] = {}
    for key, n_did, n_left in rows:
        kind, _, action = key.partition(":") if not key.startswith("/start") else ("cmd", "", key)
        name = human(kind, action, generic=True)
        a = agg.setdefault(name, [0, 0])
        a[0] += n_did
        a[1] += n_left
    ranked = sorted(agg.items(), key=lambda x: (-x[1][1], -x[1][0]))[:top]
    lines.append("\n<b>Последнее действие перед уходом:</b>")
    for i, (name, (n_did, n_left)) in enumerate(ranked, 1):
        if not n_left:
            continue
        pct = n_left / n_did * 100 if n_did else 0.0
        dot = "🔴" if pct >= 50 else ("🟡" if pct >= 20 else "🟢")
        lines.append(f"{dot} {i}. {html.escape(name)}\n"
                     f"      ушли <b>{n_left}</b> из {n_did}  <code>{_bar(pct)}</code> {pct:.0f}%")
    lines.append("\n<i>Путь конкретного лида:</i> <code>/journey &lt;tg_id&gt;</code>")
    return "\n".join(lines)[:4090]
