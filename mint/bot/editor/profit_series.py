"""Verified selected trades and visibly hypothetical illustrations, never mixed."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from io import BytesIO
import re

from PIL import Image, ImageDraw
from bot.editor.profit_design import THEMES, SIZE, brand_logo, font, fit


@dataclass(frozen=True)
class Entry:
    symbol: str
    profit: Decimal


def example_entries(text):
    entries = []
    for item in text.split(";"):
        try:
            symbol, amount = item.strip().rsplit(maxsplit=1)
            symbol = symbol.upper()
            if not re.fullmatch(r"[A-Z0-9 /._-]{1,40}", symbol):
                raise ValueError("Invalid symbol")
            if not re.fullmatch(r"[+-]?\d{1,12}(?:[.,]\d{1,2})?", amount):
                raise ValueError("Invalid amount")
            profit = Decimal(amount.replace(",", "."))
            entries.append(Entry(symbol, profit))
        except (ValueError, InvalidOperation) as exc:
            raise ValueError("Use PAIR +123.45; PAIR -10") from exc
    if not 1 <= len(entries) <= 8:
        raise ValueError("Choose 1–8 entries")
    return entries


def verified_entries(results, mode, symbol=None, count=5):
    if mode not in {"real", "demo"} or not 1 <= count <= 8:
        raise ValueError("Invalid selection")
    seen = set()
    entries = []
    for r in sorted(results, key=lambda r: r.closed, reverse=True):
        if r.trade_id in seen or r.demo != (mode == "demo"):
            continue
        if symbol and r.symbol.upper() != symbol.upper():
            continue
        seen.add(r.trade_id)
        entries.append(Entry(r.symbol, r.profit))
        if len(entries) == count:
            break
    if not entries:
        raise ValueError("No matching verified trades")
    return entries


def series_caption(entries, mode, language="ru"):
    total = sum((e.profit for e in entries), Decimal("0"))
    if language=="en":
        label={"real":"REAL account","demo":"DEMO practice account","example":"Hypothetical example, not real trades"}[mode]
        return f"📊 {label}. {len(entries)} selected results: {total:+,.2f} USD in total. Not an account-wide or period return. Losses are possible. 🎯 🧭"
    if mode == "example":
        return f"🧮 Условный пример: {len(entries)} поз., сумма {total:+,.2f} USD. Не реальные сделки, не подтверждение доходности. 📊 ⚠️"
    label = "Учебный счёт DEMO" if mode == "demo" else "Реальный счёт"
    return f"📊 {label}. {len(entries)} выбранных закрытых сделок: {total:+,.2f} USD суммарно. Не итог всего счёта или периода. Возможны убытки. 🎯 🧭"


def render_series(entries, mode, theme="premium", language="ru"):
    if mode not in {"real", "demo", "example"} or not 1 <= len(entries) <= 8:
        raise ValueError("Invalid card")
    en=language=="en"
    title,bg,panel,fg,muted,accent = THEMES[theme]
    positive = "#087c59" if theme == "light" else "#50dfa6"
    negative = "#b52c48" if theme == "light" else "#ff7188"
    img = Image.new("RGB",SIZE,bg)
    d = ImageDraw.Draw(img)
    if mode != "example":
        logo = brand_logo(250, theme == "light")
        img.paste(logo,(68,50),logo)
    else:
        d.text((68,65),"ILLUSTRATIVE SCENARIO" if en else "СЦЕНАРИЙ / ИЛЛЮСТРАЦИЯ",font=font(28),fill=fg)
    d.text((1012,78),title.upper(),font=font(19),fill=muted,anchor="ra")
    d.line((68,145,1012,145),fill=muted,width=1)
    status = {"real":"REAL · ВЫБРАННЫЕ СДЕЛКИ","demo":"DEMO · УЧЕБНЫЙ СЧЁТ",
              "example":"УСЛОВНЫЙ ПРИМЕР · НЕ РЕАЛЬНЫЕ СДЕЛКИ"}[mode]
    if en:
        status={"real":"REAL · SELECTED TRADES","demo":"DEMO · PRACTICE ACCOUNT","example":"HYPOTHETICAL · NOT REAL TRADES"}[mode]
    d.rounded_rectangle((68,178,1012,233),radius=10,fill=panel,outline=accent,width=2)
    d.text((540,206),status,font=fit(d,status,900,25),fill=fg,anchor="mm")
    total = sum((e.profit for e in entries),Decimal("0"))
    label = "УСЛОВНАЯ СУММА" if mode=="example" else "СУММА ВЫБРАННЫХ СДЕЛОК"
    if en:
        label="HYPOTHETICAL TOTAL" if mode=="example" else "TOTAL OF SELECTED TRADES"
    d.text((68,270),label,font=font(24),fill=muted)
    value = f"{total:+,.2f} USD"
    d.text((68,310),value,font=fit(d,value,940,96,True),fill=positive if total>0 else negative if total<0 else fg)
    d.text((68,440),f"{'POSITIONS' if en else 'ПОЗИЦИИ'} / {len(entries):02}",font=font(23,True),fill=muted)
    for i,e in enumerate(entries):
        y = 488+i*79
        d.rounded_rectangle((68,y,1012,y+68),radius=12,fill=panel)
        d.text((90,y+34),f"{i+1:02}",font=font(22,True),fill=muted,anchor="lm")
        d.text((152,y+34),e.symbol,font=fit(d,e.symbol,400,32),fill=fg,anchor="lm")
        value = f"{e.profit:+,.2f} USD"
        d.text((987,y+34),value,font=fit(d,value,410,32,True),fill=positive if e.profit>0 else negative if e.profit<0 else fg,anchor="rm")
    d.line((68,1150,1012,1150),fill=muted,width=1)
    if mode=="example":
        d.rectangle((68,1180,1012,1285),outline=accent,width=3)
        d.text((540,1210),"HYPOTHETICAL DATA" if en else "ГИПОТЕТИЧЕСКИЕ ДАННЫЕ",font=font(32),fill=fg,anchor="mm")
        d.text((540,1252),"Not trading results or a promise of returns" if en else "Не результат торговли и не обещание доходности",font=font(23),fill=fg,anchor="mm")
    else:
        d.text((68,1180),"Source: Broker API · selected closed trades" if en else "Источник: Broker API · выбранные закрытые сделки",font=font(23),fill=muted)
        d.text((68,1220),"Not an account-wide or period return." if en else "Не отражает общую доходность счёта или периода.",font=font(23),fill=muted)
        d.text((68,1260),"Trading involves a risk of loss." if en else "Торговля связана с риском убытков.",font=font(23),fill=muted)
    buf=BytesIO()
    img.save(buf,format="PNG",optimize=True)
    return buf.getvalue()
