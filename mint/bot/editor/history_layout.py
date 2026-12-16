"""Compact EMARQ settlement journal. Only verified Result records; not a broker UI replica."""
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re

import cairosvg
from PIL import Image, ImageDraw, ImageFont

ROOT=Path(__file__).resolve().parents[3]
WIDTH=1080
TOP=174
ROW=284
BOTTOM=122
BG="#222939"
PANEL="#1e2532"
LOWER="#232c3b"
LINE="#394454"
FG="#f2f5fb"
MUTED="#a1b2cd"
UP="#83efba"
DOWN="#ff8993"
FLAGS=frozenset(("AUD","CAD","CHF","EUR","GBP","JPY","NZD","USD"))


@lru_cache(maxsize=64)
def ui_font(size,weight=500):
    return ImageFont.truetype(str(ROOT/"assets"/"fonts"/f"Onest-{weight}.ttf"),size)


def text(d,x,y,value,size=30,color=FG,weight=500,anchor=None,max_width=None):
    value=str(value)
    f=ui_font(size,weight)
    while max_width and d.textlength(value,font=f)>max_width and size>12:
        size-=1
        f=ui_font(size,weight)
    if max_width and d.textlength(value,font=f)>max_width:
        while value and d.textlength(value+"…",font=f)>max_width:
            value=value[:-1]
        value+="…"
    d.text((x,y),value,font=f,fill=color,anchor=anchor)


@lru_cache(maxsize=16)
def flag(code):
    path=ROOT/"mint"/"bot"/"assets"/"binflags"/f"{code}.svg"
    return Image.open(BytesIO(cairosvg.svg2png(bytestring=path.read_bytes(),
                      output_width=60,output_height=60))).convert("RGBA")


def symbol_icon(im,d,symbol,x,y):
    match=re.fullmatch(r"([A-Z]{3})/([A-Z]{3})(?: OTC)?",symbol)
    if match and all(c in FLAGS for c in match.groups()):
        for i,code in enumerate(match.groups()):
            xx=x+i*38
            d.ellipse((xx-3,y-3,xx+63,y+63),fill=PANEL)
            f=flag(code)
            im.paste(f,(xx,y),f)
        return x+116
    token=symbol.split()[0][:3].upper()
    d.ellipse((x,y,x+60,y+60),fill="#344559")
    text(d,x+30,y+30,token,18,MUTED,600,"mm",50)
    return x+82


def cash(value,signed=False):
    prefix=("+" if value>0 else "-" if value<0 else "") if signed else ""
    return f"{prefix}${abs(value):,.2f}"


def clock(d,x,y):
    d.ellipse((x,y,x+32,y+32),fill="#46566d")
    d.line((x+16,y+7,x+16,y+17,x+23,y+22),fill=MUTED,width=3,joint="curve")


def time_text(value, reference=None):
    if not value:
        return "—"
    return value.strftime("%d %b %H:%M:%S" if reference and value.date()!=reference.date() else "%H:%M:%S")


def elapsed(r):
    if not r.opened:
        return "—"
    seconds=int((r.closed-r.opened).total_seconds())
    return f"{seconds} sec" if seconds<60 else f"{seconds//60}m {seconds%60:02}s"


def render(rows,mode):
    if mode not in ("real","demo") or not 1<=len(rows)<=8:
        raise ValueError("Invalid settlement journal")
    if any(r.demo!=(mode=="demo") for r in rows) or len({r.trade_id for r in rows})!=len(rows):
        raise ValueError("Mixed or duplicate settlements")
    if any(r.amount<=0 or not r.amount.is_finite() or not r.profit.is_finite() for r in rows):
        raise ValueError("Invalid settlement amounts")
    height=TOP+ROW*len(rows)+BOTTOM
    im=Image.new("RGB",(WIDTH,height),BG)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((42,34,111,103),radius=19,fill="#305c54")
    d.line((77,49,77,69,91,81),fill=UP,width=5,joint="curve")
    text(d,132,30,"Trade History",48,FG,700)
    text(d,132,91,"Selected closed positions · UTC",25,MUTED,400)
    label="DEMO ACCOUNT" if mode=="demo" else "REAL ACCOUNT"
    text(d,1038,44,label,24,UP if mode=="real" else "#f0cf91",700,"ra")
    text(d,1038,91,"EMARQ journal",22,MUTED,500,"ra")
    for i,r in enumerate(sorted(rows,key=lambda r:(r.closed,r.trade_id),reverse=True)):
        y=TOP+i*ROW
        d.rounded_rectangle((42,y,1038,y+264),radius=15,fill=PANEL,outline=LINE,width=2)
        x=symbol_icon(im,d,r.symbol,69,y+23)
        otc=r.symbol.endswith(" OTC")
        pair=r.symbol[:-4] if otc else r.symbol
        text(d,x,y+30,pair,38,FG,600,max_width=500 if otc else 620)
        if otc:
            f=ui_font(38,600)
            tag_x=min(744,x+int(d.textlength(pair,font=f))+17)
            d.rounded_rectangle((tag_x,y+29,tag_x+77,y+67),radius=19,fill=LOWER,outline=LINE,width=2)
            text(d,tag_x+38,y+48,"OTC",22,MUTED,500,"mm")
        text(d,x,y+72,r.closed.strftime("%d %b %Y"),20,MUTED,400)
        side=UP if r.direction=="up" else DOWN
        # Simple direction arrow, not a verification icon.
        yy=y+45
        d.line((874,yy+12 if r.direction=="up" else yy-12,898,yy-12 if r.direction=="up" else yy+12),fill=side,width=4)
        tip=yy-12 if r.direction=="up" else yy+12
        d.line((883,tip,898,tip,898,tip+15 if r.direction=="up" else tip-15),fill=side,width=4,joint="curve")
        text(d,1006,y+30,r.direction.upper(),29,side,600,"ra")
        text(d,69,y+101,"Sum",25,MUTED,400)
        text(d,69,y+137,cash(r.amount),37,FG,600,max_width=293)
        d.line((389,y+102,389,y+181),fill=LINE,width=2)
        text(d,415,y+101,"Profit",25,MUTED,400)
        c=UP if r.profit>0 else DOWN if r.profit<0 else MUTED
        text(d,415,y+137,cash(r.profit,True),37,c,600,max_width=365)
        pct=f"{r.profit/r.amount*Decimal(100):+.1f}".removesuffix(".0")+"%"
        d.rounded_rectangle((808,y+132,1008,y+181),radius=24,fill=LOWER,outline=LINE,width=2)
        text(d,908,y+157,pct,25,c,600,"mm",178)
        d.line((43,y+196,1037,y+196),fill=LINE,width=2)
        # Times and duration are strictly sourced, with missing fields shown as unavailable.
        for j,(label,value) in enumerate((("Opening",time_text(r.opened,r.closed)),("Closing",time_text(r.closed)),("Duration",elapsed(r)))):
            xx=69+j*325
            if j:
                d.line((xx-14,y+208,xx-14,y+252),fill=LINE,width=2)
            clock(d,xx,y+214)
            text(d,xx+44,y+204,label,21,MUTED,400)
            text(d,xx+44,y+230,value,24,FG,500,max_width=245)
    y=height-BOTTOM+12
    d.line((42,y,1038,y),fill=LINE,width=2)
    text(d,42,y+19,f"{len(rows)} selected trades  ·  Broker API data",24,FG,500)
    text(d,42,y+55,"Independent EMARQ report · not a broker screenshot · loss risk.",22,MUTED,400)
    buf=BytesIO()
    im.save(buf,format="PNG",optimize=True)
    return buf.getvalue()
