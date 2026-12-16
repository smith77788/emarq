"""Bounded settlement retrieval for UTC period reports. Fail closed on ambiguous pagination."""
from datetime import datetime, timedelta, timezone

from bot.editor.profit_studio import Result

PAGE=100
MAX_PAGES=20


def window(period, now=None):
    now=now or datetime.now(timezone.utc)
    now=now.astimezone(timezone.utc)
    today=now.replace(hour=0,minute=0,second=0,microsecond=0)
    if period not in ("today","7d","30d"):
        raise ValueError("Выбери сегодня, 7 или 30 дней.")
    days={"today":1,"7d":7,"30d":30}[period]
    return today-timedelta(days=days-1),now


async def collect(api,token,mode,start,end):
    if mode not in ("real","demo"):
        raise ValueError("Invalid account")
    assets={int(a["id"]):a for a in await api.pairs_binary()}
    seen=set()
    results=[]
    first_ids=None
    async def page_at(offset):
        data=await api.trades(token,status="closed",is_demo="true" if mode=="demo" else "false",limit=PAGE,offset=offset)
        rows=data if isinstance(data,list) else data.get("trades")
        if not isinstance(rows,list) or len(rows)>PAGE:
            raise ValueError("Не удалось подтвердить полноту истории.")
        return rows
    for page in range(MAX_PAGES):
        rows=await page_at(page*PAGE)
        if page==0:
            first_ids=[str(r["id"]) for r in rows]
        for row in rows:
            tid=str(row["id"])
            if tid in seen:
                raise ValueError("История изменилась при загрузке. Повтори отчёт.")
            seen.add(tid)
            if row.get("is_demo") is not (mode=="demo"):
                raise ValueError("Несовпадение типа счёта.")
            closed=datetime.fromtimestamp(int(row["close_timestamp"])/1000,timezone.utc)
            if start<=closed<=end:
                results.append(Result.from_broker(row,assets[int(row["asset_id"])]))
        if len(rows)<PAGE:
            break
    else:
        raise ValueError("История превышает лимит отчёта. Полный итог не подтверждён.")
    if [str(r["id"]) for r in await page_at(0)]!=first_ids:
        raise ValueError("История изменилась при загрузке. Повтори отчёт.")
    return sorted(results,key=lambda r:(r.closed,r.trade_id))


async def fetch_period(uid,mode,period):
    from bot.services.auth import ensure_fresh_token
    from bot.services.broker_api import BrokerApi
    token=await ensure_fresh_token(uid)
    if not token:
        raise ValueError("Подключи собственный счёт.")
    start,end=window(period)
    async with BrokerApi() as api:
        rows=await collect(api,token,mode,start,end)
    return rows,start,end
