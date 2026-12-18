"""EMARQ analytical reports, not broker screenshots. All amounts derive from settled trades."""
from decimal import Decimal
from datetime import timedelta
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
                best=max((r.profit for r in rows),default=Decimal(0)),streak=best_streak,cumulative=cumulative)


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
    from bot.editor.history_layout import render
    return render(rows,mode)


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


def usd(v):
    """+$1,350.00 / -$1.50 / $0.00: the way the trade screens show money."""
    return ("+" if v>0 else "-" if v<0 else "")+f"${abs(v):,.2f}"


def report_captions(rows,mode,language="ru"):
    """Three ready-to-post texts for a selection of closed trades: the result up front, short
    lines, emoji and a call to action. Every figure comes from the trades. No promise of income,
    no invented counters; a red total is shown as red. The closing line says what the picture is:
    demo or real account, a selection (not the whole account), losses are possible."""
    from bot.services.channel_copy import trades_word
    rows=selected_results(rows,mode)
    s=summarize(rows)
    n,w,l,total=len(rows),s["wins"],s["losses"],s["total"]
    en=language=="en"
    count=trades_word(n,"en" if en else "ru")
    if en:
        tail=("Demo account." if mode=="demo" else "Real account.")+" Selected trades, not the whole account. Losses are possible."
        if total>0:
            texts=(f"🔥🔥🔥 {usd(total)} on {count}!\n{w} of {n} closed in profit ✅\nEvery trade is on the screen, entry to exit.\n\n👇 Start the autotrade and watch it work.",
                   f"💰 {usd(total)} on the account.\n{w} of {n} in profit, all of them on the screen 👆\n\n👇 Tap the button and see how the bot trades.",
                   f"⚡ One more series: {usd(total)}\n{w} won · {l} lost\nEntry, exit, result: all on the screen.\n\n👇 Starting the autotrade takes a couple of taps.")
        else:
            texts=(f"📊 Honest result: {usd(total)} on {count}.\n{w} won · {l} lost. Days like this happen, we show them as they are.\n\n👇 See how the bot trades and decide for yourself.",)*3
    else:
        tail=("Демо-счёт." if mode=="demo" else "Реальный счёт.")+" Выбранные сделки, не итог всего счёта. Возможны убытки."
        if total>0:
            texts=(f"🔥🔥🔥 {usd(total)} · {count}!\n{w} из {n} закрыты в плюс ✅\nКаждая сделка на скрине, от входа до выхода.\n\n👇 Запусти автотрейд и посмотри, как он торгует.",
                   f"💰 {usd(total)} на счёте.\n{w} из {n} в плюс, все на скрине 👆\n\n👇 Жми кнопку и посмотри, как торгует бот.",
                   f"⚡ Ещё одна серия: {usd(total)}\n{w} в плюс · {l} в минус\nВход, выход, результат: всё видно на скрине.\n\n👇 Запустить автотрейд можно в пару кликов.")
        else:
            texts=(f"📊 Честный итог: {usd(total)} · {count}.\n{w} в плюс · {l} в минус. Бывают и такие дни, показываем всё как есть.\n\n👇 Посмотри, как бот торгует, и реши сам.",)*3
    return [f"{t}\n\n{tail}" for t in texts]


def daily_buckets(rows,start,end):
    days={}
    day=start.date()
    while day<=end.date():
        days[day]=[Decimal(0),0]
        day+=timedelta(days=1)
    for r in rows:
        if not start<=r.closed<=end:
            raise ValueError("Trade outside period")
        bucket=days[r.closed.date()]
        bucket[0]+=r.profit
        bucket[1]+=1
    return days


def period_report(rows,mode,start,end,wide=True):
    if mode not in ("real","demo") or any(r.demo!=(mode=="demo") for r in rows):
        raise ValueError("Mixed account modes")
    if len({r.trade_id for r in rows})!=len(rows):
        raise ValueError("Duplicate settlement")
    if not rows:
        raise ValueError("За период нет закрытых сделок.")
    rows=sorted(rows,key=lambda r:(r.closed,r.trade_id))
    days=daily_buckets(rows,start,end)
    s=summarize(rows)
    w,h=(1600,1100) if wide else (1080,1800)
    im=Image.new("RGB",(w,h),BG)
    d=ImageDraw.Draw(im)
    header(d,w,mode,"Trading statistics")
    d.rectangle((42,142,w-42,175),fill=BG)
    d.text((42,145),"Closed digital options · UTC · independent report",font=font(23),fill=MUTED)
    d.text((42,190),f"{start:%d %b %Y} – {end:%d %b %Y %H:%M} UTC",font=font(24),fill=MUTED)
    d.text((42,235),signed(s["total"]),font=fit(d,signed(s["total"]),900,67,True),fill=color(s["total"]))
    x0,y0,x1,y1=(100,385,850,730) if wide else (100,385,1000,800)
    vals=s["cumulative"]
    lo,hi=min(vals),max(vals)
    pad=(hi-lo)/Decimal(10) or Decimal(1)
    lo-=pad
    hi+=pad
    def y(v):
        return y1-int((v-lo)/(hi-lo)*(y1-y0))
    zero=y(Decimal(0))
    for i in range(5):
        tick=hi-(hi-lo)*i/4
        yy=y(tick)
        d.line((x0,yy,x1,yy),fill=LINE,width=1)
        label=f"{tick:,.0f}"
        d.text((x0-8,yy),label,font=fit(d,label,x0-18,19),fill=MUTED,anchor="rm")
    d.line((x0,zero,x1,zero),fill=MUTED,width=1)
    seconds=max(1,int((end-start).total_seconds()))
    points=[(x0,zero)]
    for r,value in zip(rows,vals[1:]):
        x=x0+(x1-x0)*int((r.closed-start).total_seconds())//seconds
        points.append((x,y(value)))
    points.append((x1,points[-1][1]))
    for a,b in zip(points,points[1:]):
        d.line((a,(b[0],a[1])),fill=GREEN if a[1]<=zero else RED,width=3)
        d.line(((b[0],a[1]),b),fill=GREEN if b[1]<=zero else RED,width=3)
    d.text((x0,y1+18),start.strftime("%d %b %H:%M"),font=font(20),fill=MUTED)
    d.text((x1,y1+18),end.strftime("%d %b %H:%M"),font=font(20),fill=MUTED,anchor="ra")
    metrics=[("Trades",str(len(rows))),("Win rate",f'{Decimal(s["wins"])*100/len(rows):.1f}%'),("Stake volume",f'{s["volume"]:,.2f} USD'),("Best trade",signed(s["best"]))]
    for i,(label,value) in enumerate(metrics):
        x=42+(i%2)*(420 if wide else 507)
        yy=(790 if wide else 860)+(i//2)*95
        width=400 if wide else 490
        d.rounded_rectangle((x,yy,x+width,yy+85),radius=10,fill=PANEL,outline=LINE)
        d.text((x+14,yy+10),label,font=font(20),fill=MUTED)
        d.text((x+14,yy+38),value,font=fit(d,value,width-28,28,True),fill=FG)
    cx,cy=(900,325) if wide else (42,1080)
    cw=(w-cx-42)//7
    d.text((cx,cy-35),"Daily result · UTC",font=font(26),fill=FG)
    for i,(day,(total,count)) in enumerate(days.items()):
        xx=cx+i%7*cw
        yy=cy+i//7*105
        d.rounded_rectangle((xx,yy,xx+cw-5,yy+98),radius=8,fill=PANEL,outline=color(total) if count else LINE)
        d.text((xx+8,yy+8),day.strftime("%d %b"),font=fit(d,day.strftime("%d %b"),cw-18,20),fill=FG)
        amount=f"{total:+,.0f}"
        d.text((xx+8,yy+36),amount,font=fit(d,amount,cw-18,22),fill=color(total))
        d.text((xx+8,yy+68),f"{count} trades",font=fit(d,f"{count} trades",cw-18,18),fill=MUTED)
    d.line((42,h-94,w-42,h-94),fill=LINE,width=2)
    d.text((42,h-75),"EMARQ / Broker API · Not a platform screenshot",font=font(21),fill=MUTED)
    d.text((42,h-42),"Closed positions only. No unrealized P/L. Trading involves loss risk.",font=font(21),fill=MUTED)
    return save(im)


def period_captions(rows,mode,start,end):
    s=summarize(rows)
    facts=f'{mode.upper()} · {start:%d.%m.%Y} – {end:%d.%m.%Y %H:%M} UTC. Закрытые цифровые опционы: {len(rows)} сделок, {s["wins"]} в плюс, {s["losses"]} в минус. Итог: {signed(s["total"])}. Открытые позиции не учтены. Возможны убытки.'
    return [f"📊 {intro}\\n\\n{facts} 🎯 🧭".replace("\\n","\n") for intro in ("Итоги периода.","Сводка торгового журнала.","Разбираем закрытые сделки.")]
