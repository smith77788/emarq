"""EMARQ analytical reports, not broker screenshots. All amounts derive from settled trades."""
from decimal import Decimal
from io import BytesIO
from PIL import Image, ImageDraw
from bot.editor.profit_design import font, fit

BG="#222939"
PANEL="#1d2432"
LINE="#364153"
FG="#f0f3fa"
MUTED="#a5b4cb"
GREEN="#83efba"
RED="#ff8993"
FORMATS={"history":"История сделок", "stats_mobile":"Статистика · мобильная", "stats_desktop":"Статистика · широкая"}


def selected_results(rows, mode):
    if mode not in ("real","demo"):
        raise ValueError("Invalid account")
    result={}
    for r in rows:
        if r.demo != (mode=="demo"):
            raise ValueError("Mixed account modes")
        if r.trade_id in result and r!=result[r.trade_id]:
            raise ValueError("Conflicting settlement")
        result[r.trade_id]=r
    if not 1<=len(result)<=8:
        raise ValueError("Select 1–8 distinct settlements")
    return sorted(result.values(),key=lambda r:(r.closed,r.trade_id))


def summarize(rows):
    total=Decimal(0)
    cumulative=[total]
    streak=best_streak=0
    for r in rows:
        total+=r.profit
        cumulative.append(total)
        streak=streak+1 if r.profit>0 else 0
        best_streak=max(streak,best_streak)
    return dict(total=total,volume=sum((r.amount for r in rows),Decimal(0)),
                wins=sum(r.profit>0 for r in rows),losses=sum(r.profit<0 for r in rows),
                best=max(r.profit for r in rows),streak=best_streak,cumulative=cumulative)


def signed(v):
    return f"{v:+,.2f} USD"


def color(v):
    return GREEN if v>0 else RED if v<0 else MUTED


def save(im):
    buf=BytesIO()
    im.save(buf,format="PNG",optimize=True)
    return buf.getvalue()


def header(d,w,mode,title):
    d.text((42,34),"EMARQ  /  TRADE REPORT",font=font(24,True),fill=GREEN)
    label="DEMO · SIMULATION" if mode=="demo" else "REAL · BROKER DATA"
    d.text((w-42,38),label,font=font(20),fill=FG,anchor="ra")
    d.text((42,84),title,font=font(46),fill=FG)
    d.text((42,145),"Selected closed positions · UTC · independent report",font=font(23),fill=MUTED)


def footer(d,w,h):
    d.line((42,h-94,w-42,h-94),fill=LINE,width=2)
    d.text((42,h-75),"EMARQ / Broker API · Not a platform screenshot",font=font(21),fill=MUTED)
    d.text((42,h-42),"Selected trades only. Trading involves risk of loss.",font=font(21),fill=MUTED)


def history(rows,mode):
    w,h=1080,310+len(rows)*240
    im=Image.new("RGB",(w,h),BG)
    d=ImageDraw.Draw(im)
    header(d,w,mode,"Trade history")
    for i,r in enumerate(reversed(rows)):
        y=190+i*240
        d.rounded_rectangle((42,y,w-42,y+222),radius=15,fill=PANEL,outline=LINE,width=2)
        d.text((65,y+23),r.symbol,font=fit(d,r.symbol,650,38),fill=FG)
        d.text((w-66,y+28),r.direction.upper(),font=font(28),fill=GREEN if r.direction=="up" else RED,anchor="ra")
        d.text((65,y+80),"Stake",font=font(23),fill=MUTED)
        d.text((65,y+110),f"{r.amount:,.2f} USD",font=fit(d,f"{r.amount:,.2f} USD",320,33,True),fill=FG)
        d.text((415,y+80),"Net P/L",font=font(23),fill=MUTED)
        d.text((415,y+110),signed(r.profit),font=fit(d,signed(r.profit),420,33,True),fill=color(r.profit))
        pct=f"{r.profit/r.amount*100:+.1f}%"
        d.text((w-66,y+115),pct,font=fit(d,pct,145,28),fill=color(r.profit),anchor="ra")
        d.line((42,y+155,w-42,y+155),fill=LINE,width=2)
        duration=str(int((r.closed-r.opened).total_seconds()))+" s" if r.opened else "—"
        items=(("Opened",r.opened.strftime("%H:%M:%S") if r.opened else "—"),("Closed",r.closed.strftime("%H:%M:%S")),("Duration",duration))
        for j,(label,value) in enumerate(items):
            x=65+j*325
            d.text((x,y+165),label,font=font(19),fill=MUTED)
            d.text((x,y+190),value,font=font(23,True),fill=FG)
    # footer is placed after the last complete row, never obscuring settlement details.
    footer(d,w,h)
    return save(im)


def stats(rows,mode,wide=False):
    w,h=(1600,960) if wide else (1080,1350)
    im=Image.new("RGB",(w,h),BG)
    d=ImageDraw.Draw(im)
    header(d,w,mode,"Profit dynamics")
    s=summarize(rows)
    period=f"{rows[0].closed:%d %b %Y} – {rows[-1].closed:%d %b %Y}"
    d.text((42,190),period,font=font(23),fill=MUTED)
    d.text((42,230),signed(s["total"]),font=fit(d,signed(s["total"]),800,68,True),fill=color(s["total"]))
    x0,y0,x1,y1=(105,380,905,790) if wide else (108,380,1000,785)
    vals=s["cumulative"]
    lo,hi=min(vals),max(vals)
    if lo==hi: lo,hi=lo-1,hi+1
    span=hi-lo
    lo-=span/Decimal(10);hi+=span/Decimal(10)
    def y(v):
        return y1-int((v-lo)/(hi-lo)*(y1-y0))
    for i in range(5):
        value=hi-(hi-lo)*i/4
        yy=y(value)
        d.line((x0,yy,x1,yy),fill=LINE,width=1)
        d.text((x0-8,yy),f"{value:,.0f}",font=font(17),fill=MUTED,anchor="rm")
    d.line((x0,y(Decimal(0)),x1,y(Decimal(0))),fill=MUTED,width=1)
    points=[(x0+(x1-x0)*i//(len(vals)-1),y(v)) for i,v in enumerate(vals)]
    for i in range(1,len(points)):
        a,b=points[i-1],points[i]
        d.line((a,(b[0],a[1]),b),fill=color(vals[i]-vals[i-1]),width=5)
        d.ellipse((b[0]-5,b[1]-5,b[0]+5,b[1]+5),fill=color(vals[i]))
    d.text((x0,y1+17),"Start",font=font(20),fill=MUTED)
    d.text((x1,y1+17),"Last selected close",font=font(20),fill=MUTED,anchor="ra")
    metrics=[("Trades",str(len(rows))),("Wins / losses",f'{s["wins"]} / {s["losses"]}'),("Win rate",f'{Decimal(s["wins"])*100/len(rows):.1f}%'),("Stake volume",f'{s["volume"]:,.2f} USD'),("Best trade",signed(s["best"])),("Max win streak",str(s["streak"]))]
    for i,(label,value) in enumerate(metrics):
        if wide:
            x,yy=970+(i%2)*295,350+(i//2)*150
            width=280
        else:
            x,yy=42+(i%2)*507,850+(i//2)*126
            width=490
        d.rounded_rectangle((x,yy,x+width,yy+110),radius=12,fill=PANEL,outline=LINE,width=2)
        d.text((x+18,yy+15),label,font=font(22),fill=MUTED)
        d.text((x+18,yy+50),value,font=fit(d,value,width-36,32,True),fill=FG)
    footer(d,w,h)
    return save(im)


def render_report(rows,mode,layout):
    rows=selected_results(rows,mode)
    if layout=="history":
        return history(rows,mode)
    if layout in ("stats_mobile","stats_desktop"):
        return stats(rows,mode,layout=="stats_desktop")
    raise ValueError("Unknown report")


def report_captions(rows,mode,language="ru"):
    rows=selected_results(rows,mode)
    s=summarize(rows)
    label="DEMO" if mode=="demo" else "REAL"
    if language=="en":
        facts=f'{label}. {len(rows)} selected closed trades: {s["wins"]} wins, {s["losses"]} losses. Net: {signed(s["total"])}. Not an account-wide or period result. Losses are possible.'
        intros=("The selected results are in.","A look at the trade journal.","The numbers tell the story.")
    else:
        facts=f'{label}. Выбрано {len(rows)} закрытых сделок: {s["wins"]} в плюс, {s["losses"]} в минус. Итог {signed(s["total"])}. Не доходность всего счёта или периода. Возможны убытки.'
        intros=("Смотрим на результаты.","Итоги в торговом журнале.","Результаты уже зафиксированы.")
    return [f"📊 {i}\\n\\n{facts} 🎯 🧭".replace("\\n","\n") for i in intros]
