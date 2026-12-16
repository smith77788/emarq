"""Offline, deterministic editorial artwork. Six layouts, no browser dependency."""
from functools import lru_cache
from pathlib import Path
from io import BytesIO
import math


from PIL import Image, ImageDraw, ImageFont


@lru_cache(maxsize=12)
def _logo_bytes(width, dark):
    import cairosvg
    svg = (ROOT / 'mint/bot/assets/binui/logo.svg').read_bytes()
    if dark:
        svg = svg.replace(b'fill="white"', b'fill="#172536"')
    return cairosvg.svg2png(bytestring=svg, output_width=width)


def brand_logo(width, dark=False):
    return Image.open(BytesIO(_logo_bytes(width,dark))).convert('RGBA')

ROOT = Path(__file__).resolve().parents[3]
SIZE = (1080, 1350)
THEMES = {
    "premium": ("Premium Dark", "#090e17", "#142337", "#f1f5fc", "#9eafc5", "#35cbb8"),
    "neon": ("Neon Trading", "#071319", "#12343b", "#efffff", "#9dbfc5", "#38ead0"),
    "minimal": ("Minimal Black", "#090909", "#202020", "#f6f6f6", "#a8a8a8", "#dddddd"),
    "gold": ("Luxury Gold", "#15110d", "#33291b", "#fff3dc", "#c4b59b", "#d6af67"),
    "terminal": ("Professional Terminal", "#0a1420", "#172638", "#edf4ff", "#9aafc7", "#75aaff"),
    "light": ("Clean Light", "#eef2f6", "#ffffff", "#172536", "#526477", "#167e83"),
}


@lru_cache(maxsize=32)
def font(size, mono=False):
    name = "JetBrainsMono-Bold.ttf" if mono else "Onest-600.ttf"
    return ImageFont.truetype(str(ROOT / "assets" / "fonts" / name), size)


def fit(draw, text, width, size, mono=False):
    while size > 18 and draw.textlength(text, font=font(size, mono)) > width:
        size -= 2
    return font(size, mono)


def chart(draw, rows, bounds, up, down, grid):
    x0, y0, x1, y1 = bounds
    clean = []
    for row in rows or []:
        try:
            t, o, h, low, c = map(float, row[:5])
            if all(math.isfinite(v) for v in (t, o, h, low, c)) and low <= min(o, c) <= max(o, c) <= h:
                clean.append((t, o, h, low, c))
        except (ValueError, TypeError):
            continue
    clean = sorted({r[0]: r for r in clean}.values())[-40:]
    if not clean:
        return False
    for i in range(5):
        y = y0 + (y1-y0)*i/4
        draw.line((x0,y,x1,y), fill=grid, width=1)
    lo, hi = min(r[3] for r in clean), max(r[2] for r in clean)
    pad = (hi-lo)*.08 or abs(hi)*.001 or 1
    lo, hi = lo-pad, hi+pad
    def y(v):
        return y1-(v-lo)/(hi-lo)*(y1-y0)
    step = (x1-x0)/len(clean)
    for i, (_, o, h, low, c) in enumerate(clean):
        x = x0+(i+.5)*step
        color = up if c >= o else down
        draw.line((x,y(h),x,y(low)),fill=color,width=2)
        draw.rectangle((x-step*.27,min(y(o),y(c)),x+step*.27,max(y(o)+2,y(c),y(o))),fill=color)
    return True


# Each theme has its own information hierarchy and chart placement.
LAYOUTS = {
    "premium": dict(hero=(68,180,1012,502), market=(68,538,1012,930), facts=(68,960,1012,1100), center=False),
    "neon": dict(hero=(68,610,1012,930), market=(68,184,1012,574), facts=(68,965,1012,1100), center=False),
    "minimal": dict(hero=(68,180,1012,500), market=(68,706,1012,1100), facts=(68,535,1012,670), center=True),
    "gold": dict(hero=(68,184,1012,510), market=(68,710,1012,1100), facts=(68,550,1012,680), center=True),
    "terminal": dict(hero=(68,184,1012,492), market=(68,525,1012,930), facts=(68,956,1012,1100), center=False),
    "light": dict(hero=(68,184,1012,510), market=(68,685,1012,1100), facts=(68,535,1012,650), center=False),
}


def render(result, theme="premium", rows=None):
    title, bg, panel, fg, muted, accent = THEMES[theme]
    positive = "#087c59" if theme == "light" else "#50dfa6"
    negative = "#b52c48" if theme == "light" else "#ff7188"
    outcome = positive if result.profit > 0 else negative if result.profit < 0 else muted
    img = Image.new("RGB", SIZE, bg)
    d = ImageDraw.Draw(img)
    layout = LAYOUTS[theme]
    hx, hy, hr, hb = layout["hero"]
    mx, my, mr, mb = layout["market"]
    fx, fy, fr, fb = layout["facts"]

    if theme == "premium":
        d.ellipse((580,-170,1400,650),outline=panel,width=58)
        d.ellipse((655,-95,1325,575),outline=panel,width=2)
    elif theme == "neon":
        d.rectangle((0,0,12,1350),fill=accent)
        for i in range(5):
            d.line((750+i*80,110,1080,440+i*80),fill=panel,width=3)
    elif theme == "gold":
        d.rectangle((30,30,1050,1320),outline=accent,width=2)
        d.rectangle((42,42,1038,1308),outline=panel,width=2)
    elif theme == "terminal":
        for x in range(68,1013,118):
            d.line((x,160,x,1110),fill=panel,width=1)
    elif theme == "light":
        d.rounded_rectangle((50,155,1030,1120),radius=32,fill=panel)

    logo = brand_logo(260, theme == "light")
    img.paste(logo,(68,45),logo)
    mark = brand_logo(650,theme == "light")
    mark.putalpha(mark.getchannel("A").point(lambda a: int(a*.045)))
    img.paste(mark,(355,hy+20),mark)
    d.line((68,142,1012,142),fill=accent if theme=="gold" else muted,width=1)
    d.text((1012,73),"TRADE JOURNAL",font=font(21,True),fill=fg,anchor="ra")
    d.text((1012,104),title.upper(),font=font(17),fill=muted,anchor="ra")

    center = layout["center"]
    x = 540 if center else hx
    anchor = "mt" if center else "lt"
    mode = "DEMO / УЧЕБНЫЙ СЧЁТ" if result.demo else "REAL / РЕАЛЬНЫЙ СЧЁТ"
    badge_width = d.textlength(mode,font=font(22))+32
    bx = 540-badge_width/2 if center else hx
    d.rounded_rectangle((bx,hy,bx+badge_width,hy+42),radius=10,outline=accent,width=2)
    d.text((bx+16,hy+8),mode,font=font(22),fill=fg)
    d.text((x,hy+62),result.symbol,font=fit(d,result.symbol,930,64),fill=fg,anchor=anchor)
    label = {"PROFIT":"ПРИБЫЛЬ","LOSS":"УБЫТОК","REFUND":"ВОЗВРАТ"}[result.outcome]
    d.text((x,hy+142),"ЧИСТЫЙ РЕЗУЛЬТАТ / "+label,font=font(23),fill=muted,anchor=anchor)
    size = 104 if theme=="light" else 116
    d.text((x,hy+185),result.signed,font=fit(d,result.signed,930,size,True),fill=outcome,anchor=anchor)

    if theme == "minimal":
        d.line((mx,my,mr,my),fill=muted,width=1)
    else:
        d.rounded_rectangle((mx,my,mr,mb),radius=4 if theme=="terminal" else 24,
                            fill=panel if theme!="light" else bg,
                            outline=accent if theme in {"gold","terminal","neon"} else None,width=2)
    d.text((mx+30,my+25),"ИСТОРИЯ КОТИРОВОК  /  1 MIN",font=font(22),fill=fg)
    has_chart = chart(d,rows,(mx+35,my+92,mr-35,mb-65),positive,negative,muted)
    if has_chart:
        d.text((mx+35,mb-42),"До закрытия сделки · UTC",font=font(21),fill=muted)
        d.text((mr-35,mb-42),"Источник: Broker API",font=font(21),fill=muted,anchor="ra")
    else:
        d.text(((mx+mr)//2,(my+mb)//2),"История котировок недоступна",font=font(32),fill=muted,anchor="mm")
        d.text(((mx+mr)//2,(my+mb)//2+48),"Результат сделки подтверждён отдельно",font=font(22),fill=muted,anchor="mm")

    fields = [("СТАВКА",f"{result.amount:,.2f} USD"),
              ("РЕЗУЛЬТАТ / СТАВКА",f"{result.profit/result.amount*100:+.2f}%"),
              ("НАПРАВЛЕНИЕ",{"up":"ВВЕРХ","down":"ВНИЗ"}[result.direction])]
    for i,(label,value) in enumerate(fields):
        px=fx+i*318
        if theme in {"gold","terminal","light"}:
            d.rounded_rectangle((px,fy,px+300,fb),radius=8,outline=muted,width=1)
            px += 14
        d.text((px,fy+12),label,font=fit(d,label,270,19),fill=muted)
        d.text((px,fy+48),value,font=fit(d,value,270,32,True),fill=fg)

    d.line((68,1130,1012,1130),fill=muted,width=1)
    d.text((68,1155),f"{result.closed:%d.%m.%Y  %H:%M:%S} UTC",font=font(25,True),fill=fg)
    d.text((68,1200),"Независимая карточка · источник: Broker API",font=font(24),fill=muted)
    d.text((68,1240),"Одна сделка не отражает общую доходность.",font=font(24),fill=muted)
    d.text((68,1280),"Торговля связана с риском убытков.",font=font(24),fill=muted)
    buf=BytesIO()
    img.save(buf,format="PNG",optimize=True)
    return buf.getvalue()
