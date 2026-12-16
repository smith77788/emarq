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
    for i in range(5):
        y = y0 + (y1-y0)*i/4
        draw.line((x0,y,x1,y), fill=grid, width=1)
    if not clean:
        return False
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


def render(result, theme="premium", rows=None):
    title, bg, panel, fg, muted, accent = THEMES[theme]
    positive = "#087c59" if theme == "light" else "#50dfa6"
    negative = "#b52c48" if theme == "light" else "#ff7188"
    outcome = positive if result.profit > 0 else negative if result.profit < 0 else muted
    img = Image.new("RGB", SIZE, bg)
    d = ImageDraw.Draw(img)
    # Restrained geometric watermark, never a simulated broker interface.
    d.ellipse((530,-180,1420,710),outline=panel,width=90)
    d.ellipse((650,-60,1300,590),outline=panel,width=2)
    d.line((68,148,1012,148),fill=panel,width=2)
    logo = brand_logo(270, theme == "light")
    img.paste(logo,(68,45),logo)
    mark = brand_logo(760, theme == "light")
    mark.putalpha(mark.getchannel("A").point(lambda a: int(a*.06)))
    img.paste(mark,(290,165),mark)
    d.text((1012,78),"TRADE JOURNAL  /  01",font=font(20,True),fill=muted,anchor="ra")
    d.text((68,188),"DEMO / УЧЕБНЫЙ СЧЁТ" if result.demo else "REAL / РЕАЛЬНЫЙ СЧЁТ",font=font(25),fill=accent)
    d.text((68,246),result.symbol,font=fit(d,result.symbol,940,72),fill=fg)
    d.text((68,340),"ЧИСТЫЙ РЕЗУЛЬТАТ · "+result.outcome,font=font(25),fill=muted)
    d.text((68,386),result.signed,font=fit(d,result.signed,940,112,True),fill=outcome)
    if theme == "terminal":
        d.rectangle((68,535,1012,945),fill=panel,outline=accent,width=1)
    elif theme == "minimal":
        d.line((68,535,1012,535),fill=muted,width=1)
    elif theme == "gold":
        d.rounded_rectangle((68,535,1012,945),radius=8,fill=panel,outline=accent,width=2)
    else:
        d.rounded_rectangle((68,535,1012,945),radius=28,fill=panel)
    d.text((100,560),"РЫНОЧНЫЕ ДАННЫЕ",font=font(22),fill=muted)
    if not chart(d,rows,(104,625,976,893),positive,negative,muted):
        d.text((540,754),"Свечи недоступны",font=font(32),fill=muted,anchor="mm")
    fields = [("СТАВКА",f"{result.amount:,.2f} USD"),("РЕЗУЛЬТАТ / СТАВКА",f"{result.profit/result.amount*100:+.2f}%"),("НАПРАВЛЕНИЕ",result.direction.upper())]
    for i,(label,value) in enumerate(fields):
        x=68+i*318
        d.text((x,987),label,font=fit(d,label,300,19),fill=muted)
        d.text((x,1024),value,font=fit(d,value,300,32,True),fill=fg)
    d.line((68,1110,1012,1110),fill=panel,width=2)
    d.text((68,1144),f"{result.closed:%d.%m.%Y  %H:%M:%S} UTC",font=font(25,True),fill=fg)
    d.text((68,1200),"Независимая карточка · источник: Broker API",font=font(24),fill=muted)
    d.text((68,1240),"Одна сделка не отражает общую доходность.",font=font(24),fill=muted)
    d.text((68,1280),"Торговля связана с риском убытков.",font=font(24),fill=muted)
    buf=BytesIO()
    img.save(buf,format="PNG",optimize=True)
    return buf.getvalue()
