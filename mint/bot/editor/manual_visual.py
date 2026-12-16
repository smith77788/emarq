"""Manual scenario illustrations. No broker identity, fabricated executions, or verified claims."""
from decimal import Decimal
from io import BytesIO
import re

from PIL import Image, ImageDraw
from bot.editor.profit_design import THEMES, font, fit
from bot.editor.profit_series import example_entries
from bot.editor.history_layout import FLAGS, flag

FORMATS = {
    "single": ("Один пример", "Single scenario"),
    "history": ("Список пар", "Scenario list"),
    "series": ("Серия сумм", "Scenario series"),
    "daily": ("Пример за день", "Daily scenario"),
    "weekly": ("Пример за неделю", "Weekly scenario"),
    "mobile": ("График · мобильный", "Scenario chart"),
    "desktop": ("График · широкий", "Scenario overview"),
}
PAIRS = ("EUR/USD","GBP/USD","USD/JPY","USD/CHF","AUD/USD","USD/CAD","EUR/JPY",
         "EUR/USD OTC","GBP/USD OTC","USD/JPY OTC","BTC/USD","ETH/USD","XAU/USD")


def prepare(text, layout):
    if layout not in FORMATS:
        raise ValueError("Unknown illustration format")
    rows=example_entries(text)
    if layout=="single" and len(rows)!=1:
        raise ValueError("Single scenario requires exactly one entry")
    return rows


def totals(rows):
    return sum((r.profit for r in rows),Decimal(0))


def money(v):
    return f"{v:+,.2f} USD"


def make_captions(rows,lang="ru"):
    total=money(totals(rows))
    if lang=="en":
        fact=f"Illustrative scenario: {len(rows)} manually entered values, total {total}. No actual executions or verified returns. Trading involves risk of loss."
        intros=("Explore the arithmetic.","A worked example for the journal.","Here is how the amounts add up.")
    elif lang=="ru":
        fact=f"Условный пример: {len(rows)} введённых вручную сумм, итог {total}. Это не реальные сделки и не подтверждённая доходность. Возможны убытки."
        intros=("Разберём пример.","Смотрим на расчёт.","Вот как складываются суммы.")
    else:
        raise ValueError("Unknown language")
    return [f"📊 {intro}\n\n{fact} 🎯 🧭" for intro in intros]


def render_manual(rows,layout,theme="premium",lang="ru"):
    if layout not in FORMATS or theme not in THEMES or lang not in ("ru","en"):
        raise ValueError("Invalid format")
    if not 1<=len(rows)<=8 or (layout=="single" and len(rows)!=1):
        raise ValueError("Invalid count")
    _,bg,panel,fg,muted,accent=THEMES[theme]
    n=len(rows)
    w=1600 if layout=="desktop" else 1080
    heights={"single":880,"history":610+n*88,"series":620+n*88,
             "daily":630+n*88,"weekly":610+((n+1)//2)*160,
             "mobile":1180,"desktop":1050}
    h=heights[layout]
    im=Image.new("RGB",(w,h),bg)
    d=ImageDraw.Draw(im)
    green="#087c59" if theme=="light" else "#83efba"
    red="#b52c48" if theme=="light" else "#ff8993"
    def tint(v):
        return green if v>0 else red if v<0 else muted
    def t(x,y,txt,size=30,fill=fg,mono=False,anchor=None,width=None):
        f=fit(d,txt,width,size,mono) if width else font(size,mono)
        d.text((x,y),txt,font=f,fill=fill,anchor=anchor)
    ru=lang=="ru"
    # Disclosure appears at the top, in the central value label and at the bottom.
    banner="УСЛОВНЫЙ ПРИМЕР · НЕ РЕАЛЬНЫЕ СДЕЛКИ" if ru else "ILLUSTRATION · NOT ACTUAL TRADES"
    d.rectangle((0,0,w,72),fill=panel)
    d.line((0,71,w,71),fill=accent,width=2)
    t(w//2,36,banner,32,fg,anchor="mm",width=w-64)
    t(48,112,"EMARQ / SCENARIO LAB",23,muted,True)
    t(48,169,FORMATS[layout][0 if ru else 1],48,width=w-96)
    total=totals(rows)
    if layout!="single":
        t(48,243,"УСЛОВНАЯ СУММА" if ru else "ILLUSTRATIVE TOTAL",24,muted)
        t(48,288,money(total),80,tint(total),True,width=w-96)
    def listing(x,y,width,height):
        step=height//len(rows)
        for i,r in enumerate(rows):
            yy=y+i*step
            d.rounded_rectangle((x,yy,x+width,yy+step-8),radius=12,fill=panel)
            pair=re.fullmatch(r"([A-Z]{3})/([A-Z]{3})(?: OTC)?",r.symbol)
            label_x=x+20
            if pair and all(code in FLAGS for code in pair.groups()) and width>=700:
                size=min(44,step-18)
                for j,code in enumerate(pair.groups()):
                    icon=flag(code).resize((size,size),Image.Resampling.LANCZOS)
                    im.paste(icon,(x+18+j*(size*2//3),yy+(step-8-size)//2),icon)
                label_x+=size*2//3+size+12
            t(label_x,yy+(step-8)//2,r.symbol,30,anchor="lm",width=width//2-(label_x-x)-10)
            value=money(r.profit)
            t(x+width-20,yy+(step-8)//2,value,32,tint(r.profit),True,anchor="rm",width=width//2-40)
    def chart(x,y,width,height):
        vals=[Decimal(0)]
        for r in rows:
            vals.append(vals[-1]+r.profit)
        lo=min(vals); hi=max(vals)
        pad=(hi-lo)/Decimal(10) or Decimal(1)
        lo-=pad; hi+=pad
        left=x+105;right=x+width-24;top=y+75;bottom=y+height-54
        d.rounded_rectangle((x,y,x+width,y+height),radius=16,fill=panel)
        t(x+24,y+22,"Сумма введённых значений" if ru else "Sum of entered values",25,width=width-48)
        def py(v):
            return bottom-int((v-lo)/(hi-lo)*(bottom-top))
        for j in range(5):
            val=hi-(hi-lo)*j/4;yy=py(val)
            d.line((left,yy,right,yy),fill=muted,width=1)
            label=f"{val:,.0f}"
            t(left-10,yy,label,19,muted,anchor="rm",width=85)
        points=[(left+(right-left)*i//(len(vals)-1),py(v)) for i,v in enumerate(vals)]
        for a,b in zip(points,points[1:]):
            d.line((a,(b[0],a[1]),b),fill=accent,width=5)
        for px,yy in points:
            d.ellipse((px-5,yy-5,px+5,yy+5),fill=accent)
        t(left,bottom+20,"0",19,muted)
        t(right,bottom+20,str(len(rows)),19,muted,anchor="ra")
    if layout=="single":
        r=rows[0]
        d.rounded_rectangle((48,270,w-48,690),radius=26,fill=panel)
        t(w//2,355,r.symbol,64,anchor="mm",width=w-150)
        t(w//2,485,money(r.profit),104,tint(r.profit),True,anchor="mm",width=w-150)
        t(w//2,615,"УСЛОВНАЯ СУММА" if ru else "ILLUSTRATIVE VALUE",30,muted,anchor="mm")
    elif layout=="history":
        # Compact ledger: fixed-height entries rather than oversized tiles.
        t(58,403,"ПАРА" if ru else "PAIR",23,muted)
        t(w-58,403,"СУММА" if ru else "VALUE",23,muted,anchor="ra")
        listing(48,451,w-96,min(704,len(rows)*88))
    elif layout=="series":
        # Comparison chart, with an actual zero reference for both signs.
        largest=max((abs(r.profit) for r in rows),default=Decimal(1)) or Decimal(1)
        left,right=345,w-66
        zero=(left+right)//2
        step=min(90,700//len(rows))
        d.line((zero,430,zero,430+step*len(rows)),fill=muted,width=2)
        for i,r in enumerate(rows):
            yy=430+i*step
            t(48,yy+22,r.symbol,29,width=270)
            dx=int(abs(r.profit)/largest*((right-left)//2-12))
            x1,x2=(zero,zero+dx) if r.profit>=0 else (zero-dx,zero)
            if dx:
                d.rounded_rectangle((x1,yy+17,x2,yy+45),radius=5,fill=tint(r.profit))
            t(w-48,yy+55,money(r.profit),21,tint(r.profit),True,anchor="ra",width=320)
    elif layout=="daily":
        t(48,402,"Введённые значения" if ru else "Entered values",26,muted)
        listing(48,452,w-96,n*88)
    elif layout=="weekly":
        # Period-themed illustration only: no dates, trade counts or invented time series.
        count=len(rows)
        cols=2
        cell_w=(w-116)//cols
        cell_h=142
        for i,r in enumerate(rows):
            x=48+(i%cols)*(cell_w+20)
            yy=410+(i//cols)*(cell_h+18)
            d.rounded_rectangle((x,yy,x+cell_w,yy+cell_h),radius=16,fill=panel)
            t(x+18,yy+19,r.symbol,29,width=cell_w-36)
            t(x+18,yy+77,money(r.profit),34,tint(r.profit),True,width=cell_w-36)
        t(48,h-172,("Введено позиций: " if ru else "Entered values: ")+str(count),25,muted)
    elif layout=="desktop":
        chart(48,410,890,465)
        listing(962,410,w-1010,465)
    else:
        chart(48,410,w-96,340)
        metrics=[("Позиций" if ru else "Entries",str(len(rows))),
                 ("Наибольшая сумма" if ru else "Largest value",money(max(r.profit for r in rows)))]
        for i,(label,value) in enumerate(metrics):
            x=48+i*500
            d.rounded_rectangle((x,774,x+484,955),radius=14,fill=panel)
            t(x+18,800,label,24,muted,width=448)
            t(x+18,850,value,36,fg,True,width=448)
        t(48,982,"Без данных о времени и фактических исполнениях." if ru else "No execution times or actual fills supplied.",24,muted,width=w-96)
    d.line((48,h-130,w-48,h-130),fill=muted,width=1)
    t(48,h-102,"ДАННЫЕ ВВЕДЕНЫ ВРУЧНУЮ" if ru else "MANUALLY ENTERED VALUES",25,fg,True)
    t(48,h-59,"Не подтверждённая доходность. Возможны убытки." if ru else "Not verified performance. Losses are possible.",24,muted,width=w-96)
    buf=BytesIO()
    im.save(buf,format="PNG",optimize=True)
    return buf.getvalue()
