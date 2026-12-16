"""Owner-only, factual Binodex result cards. No trading or publishing side effects."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from html import escape, unescape
from pathlib import Path
import base64
import re
import os
import json


import httpx


@dataclass(frozen=True)
class Result:
    trade_id: int
    symbol: str
    demo: bool
    amount: Decimal
    profit: Decimal
    direction: str
    closed: datetime
    asset_id: int = 0
    opened: datetime | None = None
    open_price: Decimal | None = None
    close_price: Decimal | None = None

    @classmethod
    def from_broker(cls, row, asset):
        if type(row.get("is_demo")) is not bool or row.get("close_price") is None:
            raise ValueError("Unconfirmed trade")
        if int(row["asset_id"]) != int(asset["id"]):
            raise ValueError("Asset mismatch")
        try:
            amount, profit = Decimal(str(row["amount"])), Decimal(str(row["profit"]))
        except (InvalidOperation, KeyError) as exc:
            raise ValueError("Invalid money") from exc
        if not amount.is_finite() or not profit.is_finite() or amount <= 0 or profit < -amount:
            raise ValueError("Invalid settlement")
        direction = row["action"]
        if direction not in ("up", "down"):
            raise ValueError("Invalid direction")
        symbol = str(asset["symbol"]) + (" OTC" if asset.get("is_otc") else "")
        if not re.fullmatch(r"[A-Za-z0-9 /._-]{1,40}", symbol):
            raise ValueError("Invalid symbol")
        closed = datetime.fromtimestamp(int(row["close_timestamp"]) / 1000, timezone.utc)
        if closed > datetime.now(timezone.utc):
            raise ValueError("Future settlement")
        opened = None
        try:
            candidate = datetime.fromtimestamp(int(row["open_timestamp"]) / 1000, timezone.utc)
            if candidate <= closed:
                opened = candidate
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            pass
        def price(key):
            try:
                value = Decimal(str(row[key]))
                return value if value.is_finite() and value > 0 else None
            except (InvalidOperation, KeyError, ValueError, TypeError):
                return None
        return cls(int(row["id"]), symbol, row["is_demo"], amount, profit, direction, closed,
                   int(row["asset_id"]), opened, price("open_price"), price("close_price"))

    @property
    def mode(self):
        return "DEMO · учебный результат" if self.demo else "REAL · отдельная сделка"

    @property
    def signed(self):
        return f"{self.profit:+,.2f} USD"

    @property
    def outcome(self):
        return "PROFIT" if self.profit > 0 else "LOSS" if self.profit < 0 else "REFUND"


def captions(result):
    mood = "Приятный результат" if result.profit > 0 else "Фиксирую результат"
    return [
        f"{mood}! 📊 {result.symbol}: {result.signed}. Ставка {result.amount:,.2f} USD. "
        f"{result.mode}. Делюсь итогом одной закрытой сделки, а не доходностью за период. "
        "Рынок остаётся непредсказуемым, поэтому риск убытка сохраняется. 🎯 🧭",
        f"Итог сделки уже известен. 🎯 {result.symbol}, {result.signed}. "
        f"{result.mode}. Показываю подтверждённый результат при ставке {result.amount:,.2f} USD. "
        "Это отдельная сделка, а не обещание будущей прибыли. 📊 🧭",
        f"Новый результат в журнале! 📈 {result.symbol}: {result.signed}. "
        f"{result.mode}. Размер ставки {result.amount:,.2f} USD. "
        "Делюсь именно результатом этой сделки; другие сделки могут закончиться иначе. 🎯 🧭",
    ]


def card_html(result):
    logo = Path(__file__).resolve().parents[1] / "assets" / "binui" / "logo.svg"
    uri = "data:image/svg+xml;base64," + base64.b64encode(logo.read_bytes()).decode("ascii")
    color = "#4ce5ae" if result.profit > 0 else "#ff7791" if result.profit < 0 else "#e4c78c"
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><style>
*{{box-sizing:border-box}}body{{margin:0;background:#080d17;color:#f2f5fb;font:32px Arial,sans-serif}}
main{{width:1080px;height:1350px;position:relative;overflow:hidden;padding:72px;
background:radial-gradient(ellipse at 90% 20%,#203554 0,transparent 58%),linear-gradient(145deg,#111c30,#080d17 75%);
border:1px solid #35465d}}.mark{{position:absolute;width:850px;right:-180px;top:280px;opacity:.055;transform:rotate(-17deg)}}
header{{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #40516a;padding-bottom:40px}}
header img{{width:270px;max-height:90px}}small{{font-size:24px;letter-spacing:2px;color:#9eafc7}}
section{{position:relative;margin-top:100px}}h1{{font-size:64px;margin:18px 0 45px}}.amount{{font-size:94px;font-weight:700;color:{color};letter-spacing:-4px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:24px;margin-top:70px}}.tile{{border:1px solid #35465d;background:#142137aa;border-radius:24px;padding:32px}}
.tile b{{display:block;margin-top:20px;font-size:40px}}footer{{position:absolute;bottom:72px;left:72px;right:72px;border-top:1px solid #40516a;padding-top:30px;line-height:1.5}}
</style><main><img class="mark" src="{uri}"><header><img src="{uri}"><small>TRADE JOURNAL</small></header>
<section><small>{escape(result.mode)}</small><h1>{escape(result.symbol)} · {result.direction.upper()}</h1>
<small>{result.outcome} / NET RESULT</small><div class="amount">{result.signed}</div>
<div class="grid"><div class="tile"><small>STAKE</small><b>{result.amount:,.2f} USD</b></div>
<div class="tile"><small>RETURN</small><b>{result.profit/result.amount*100:+.2f}%</b></div>
<div class="tile"><small>CLOSED UTC</small><b>{result.closed:%d.%m.%Y}</b><small>{result.closed:%H:%M:%S}</small></div>
<div class="tile"><small>STATUS</small><b>SETTLED</b></div></div></section>
<footer><small>Независимая карточка по данным Broker API<br>Одна сделка не отражает общую доходность. Возможны убытки.</small></footer></main></html>"""


async def render_png(result):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
            await page.set_content(card_html(result))
            await page.evaluate("document.fonts.ready")
            return await page.screenshot(type="png")
        finally:
            await browser.close()


def next_caption(body, variants):
    """Advance within the immutable verified variants; refuse unknown content."""
    if not isinstance(variants, list) or len(variants) != 3 or not all(
            isinstance(v, str) and 0 < len(v) <= 1024 for v in variants):
        raise ValueError("Invalid stored caption variants")
    current = unescape(body)
    if current not in variants:
        raise ValueError("Caption does not belong to this settlement")
    return variants[(variants.index(current) + 1) % len(variants)]


async def author_captions(result, history=()):
    """LLM selects wording only; monetary facts and disclosures remain deterministic."""
    key = os.getenv("PROFIT_STUDIO_OPENAI_KEY")
    local = os.getenv("PROFIT_STUDIO_OLLAMA_URL", "").rstrip("/")
    fallback = captions(result)
    if not local and not key:
        return fallback
    prompt = ("Напиши три разные короткие вступительные фразы на русском, 5–9 слов каждая. "
              "Стиль уверенного трейдера, позитивный для прибыли, спокойный иначе. "
              "Без цифр, эмодзи, обещаний, заявлений о действиях автора и торговых стратегиях. "
              "Верни JSON объект с массивом lines. Результат: " + result.outcome)
    if history:
        prompt += "\\nНе повторяй предыдущие вступления: " + json.dumps(
            [re.split(r"[📊🎯📈]", text, maxsplit=1)[0][:100] for text in history[:100]], ensure_ascii=False)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=3), trust_env=False) as client:
            if local:
                # Only the private deployment address is configured by operators.
                response = await client.post(local + "/api/chat", json={
                    "model": "qwen2.5:0.5b",
                    "messages": [{"role": "user", "content": prompt}],
                    "stream": False, "format": "json",
                    "options": {"num_predict": 180, "num_ctx": 1024, "temperature": 0.7},
                    "keep_alive": "1m"})
                response.raise_for_status()
                raw = response.json()["message"]["content"]
            else:
                response = await client.post("https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": "Bearer " + key},
                    json={"model": os.getenv("PROFIT_STUDIO_MODEL", "gpt-4.1-mini"),
                          "messages": [{"role": "user", "content": prompt}],
                          "response_format": {"type": "json_object"}, "max_tokens": 250})
                response.raise_for_status()
                raw = response.json()["choices"][0]["message"]["content"]
        lines = json.loads(raw)["lines"]
        if not isinstance(lines, list) or len(lines) != 3 or not all(isinstance(line, str) for line in lines) or len(set(lines)) != 3:
            return fallback
        out = []
        for line in lines:
            if not isinstance(line, str) or not re.fullmatch(r"[А-Яа-яЁё ,.!?]{15,85}", line):
                return fallback
            if not 5 <= len(line.split()) <= 9:
                return fallback
            # Keep the complete disclosure and factual core in every variant.
            out.append(f"{line.rstrip('.!?')}! 📊 {result.symbol}: {result.signed}. "
                       f"Ставка {result.amount:,.2f} USD. {result.mode}. "
                       "Это итог одной сделки, не общая доходность. Возможны убытки. 🎯 🧭")
        return out
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return fallback
