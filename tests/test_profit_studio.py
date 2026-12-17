"""Profit Studio tests run in isolated MINT package namespace."""
import os
import subprocess
import sys
from pathlib import Path


def test_profit_studio_contract(tmp_path):
    script = r'''
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from io import BytesIO
from PIL import Image
from bot.editor.profit_studio import Result, captions, next_caption
from bot.editor.profit_design import THEMES, render

class Studio(unittest.TestCase):
    def row(self, **changes):
        row = dict(id=123, asset_id=7, is_demo=True, amount="10.00",
                   profit="8.50", action="up", close_price="1.01",
                   close_timestamp=1700000000000)
        row.update(changes)
        return row

    def result(self, **changes):
        return Result.from_broker(self.row(**changes),dict(id=7,symbol="EUR/USD",is_otc=False))

    def test_validated_money(self):
        self.assertEqual(self.result().profit, Decimal("8.50"))
        self.assertEqual(self.result(profit="-10").outcome, "LOSS")
        self.assertEqual(self.result(profit="0").outcome, "REFUND")
        for change in (dict(profit="NaN"),dict(amount="0"),dict(profit="-11"),
                       dict(is_demo="false"),dict(close_price=None),dict(action="unknown")):
            with self.assertRaises(ValueError):
                self.result(**change)

    def test_caption_facts(self):
        for profit in ("8.50","-10","0"):
            r = self.result(profit=profit)
            variants = captions(r)
            self.assertEqual(len(set(variants)),3)
            for caption in variants:
                self.assertIn(r.signed,caption)
                self.assertIn("DEMO",caption)
                self.assertLess(len(caption),1024)

    def test_independent_caption_rotation(self):
        from html import escape
        variants = captions(self.result())
        for index, variant in enumerate(variants):
            self.assertEqual(next_caption(escape(variant), variants), variants[(index+1)%3])
        with self.assertRaises(ValueError):
            next_caption("unknown caption", variants)
        with self.assertRaises(ValueError):
            next_caption(variants[0], variants[:2])
        for mode in (True, False):
            r = self.result(is_demo=mode)
            self.assertTrue(all(("DEMO" if mode else "REAL") in v for v in captions(r)))

    def test_all_renderers(self):
        outputs = set()
        rows = [[1700000000000+i*60000,1+i*.001,1.01+i*.001,
                 .99+i*.001,1.005+i*.001] for i in range(12)]
        for theme in THEMES:
            for profit in ("8.50","-10","0"):
                image = render(self.result(profit=profit),theme,rows)
                with Image.open(BytesIO(image)) as im:
                    self.assertEqual(im.size,(1080,1350))
                    self.assertEqual(im.format,"PNG")
                    im.verify()
                outputs.add(image)
        self.assertEqual(len(outputs),18)

    def test_missing_and_invalid_candles(self):
        for rows in ([], [[1,0,float("nan"),0,1]], [[1,3,2,1,4]]):
            with Image.open(BytesIO(render(self.result(),"premium",rows))) as im:
                self.assertEqual(im.size,(1080,1350))

    def test_series_and_example_modes(self):
        from bot.editor.profit_series import example_entries, verified_entries, render_series, series_caption
        entries = example_entries("EUR/USD +150; BTC/USD +320; XAU/USD -10.50")
        self.assertEqual(sum(e.profit for e in entries),Decimal("459.50"))
        self.assertIn("Условный пример",series_caption(entries,"example"))
        for invalid in ("", "BTC/USD NaN", "EUR/USD 1e9", "EUR/USD 1.234", ";".join(["EUR/USD 1"]*9)):
            with self.assertRaises(ValueError):
                example_entries(invalid)
        real = self.result(id=1,is_demo=False)
        loss = self.result(id=2,is_demo=False,profit="-10")
        demo = self.result(id=3,is_demo=True)
        selected = verified_entries([real,real,loss,demo],"real",count=8)
        self.assertEqual(len(selected),2)
        self.assertEqual(sum(e.profit for e in selected),Decimal("-1.50"))
        with self.assertRaises(ValueError):
            verified_entries([demo],"real")
        for theme in THEMES:
            for mode, values in (("example",entries),("real",selected),("demo",verified_entries([demo],"demo"))):
                with Image.open(BytesIO(render_series(values,mode,theme))) as im:
                    self.assertEqual(im.size,(1080,1350))
                    im.verify()

    def test_terminal_report_contract(self):
        from bot.editor.terminal_reports import selected_results,summarize,render_report,report_captions
        a=self.result(id=1,open_timestamp=1699999985000,open_price="1.02")
        b=self.result(id=2,profit="-10",close_timestamp=1700000015000)
        c=self.result(id=3,profit="0",close_timestamp=1700000030000)
        self.assertEqual((a.closed-a.opened).total_seconds(),15)
        self.assertEqual(a.open_price,Decimal("1.02"))
        self.assertIsNone(b.opened)
        rows=selected_results([c,a,b,a],"demo")
        self.assertEqual([r.trade_id for r in rows],[1,2,3])
        data=summarize(rows)
        self.assertEqual(data["total"],Decimal("-1.50"))
        self.assertEqual(data["volume"],Decimal("30"))
        self.assertEqual(data["cumulative"],[Decimal(0),Decimal("8.50"),Decimal("-1.50"),Decimal("-1.50")])
        self.assertEqual((data["wins"],data["losses"],data["streak"]),(1,1,1))
        for layout,size in (("history",(1080,1148)),("stats_mobile",(1080,1350)),("stats_desktop",(1600,960))):
            with Image.open(BytesIO(render_report(rows,"demo",layout))) as im:
                self.assertEqual(im.size,size)
                im.verify()
        for lang in ("ru","en"):
            for caption in report_captions(rows,"demo",lang):
                self.assertIn("-$1.50",caption)
                self.assertIn("Демо-счёт." if lang=="ru" else "Demo account.",caption)
                self.assertNotIn("🔥",caption)                  # a red total is not dressed up
        win=selected_results([self.result(id=1,is_demo=False)],"real")
        for caption in report_captions(win,"real","ru"):
            self.assertIn("+$8.50",caption)
            self.assertIn("Реальный счёт. Выбранные сделки, не итог всего счёта. Возможны убытки.",caption)
            for promise in ("заработа","гарант","ноль ошибок","без пауз"):
                self.assertNotIn(promise,caption.lower())
        with self.assertRaises(ValueError):
            selected_results([a,self.result(id=2,is_demo=False)],"demo")
        with self.assertRaises(ValueError):
            selected_results([a,self.result(id=1,profit="0")],"demo")

    def test_history_layout_edge_cases(self):
        from bot.editor.history_layout import render,cash,elapsed,flag,WIDTH,TOP,ROW,BOTTOM
        a=self.result(id=1,is_demo=True,open_timestamp=1699999985000)
        self.assertEqual(elapsed(a),"15 sec")
        self.assertEqual(cash(Decimal("-250.00"),True),"-$250.00")
        self.assertEqual(cash(Decimal("225"),True),"+$225.00")
        self.assertEqual(flag("USD").size,(60,60))
        rows=[self.result(id=i+1,profit="-10" if i%2 else "8.50") for i in range(8)]
        for values in ([a],rows):
            with Image.open(BytesIO(render(values,"demo"))) as im:
                self.assertEqual(im.size,(WIDTH,TOP+ROW*len(values)+BOTTOM))
                im.verify()
        with self.assertRaises(ValueError):
            render([a],"real")

    def test_manual_visual_formats(self):
        from bot.editor.manual_visual import FORMATS,prepare,totals,render_manual,make_captions
        rows=prepare("EUR/USD +125.25; BTC/USD +240; XAU/USD -10.25","history")
        self.assertEqual(totals(rows),Decimal("355.00"))
        for invalid in ("NaN","1e9","100.001"):
            with self.assertRaises(ValueError):
                prepare("EUR/USD "+invalid,"single")
        with self.assertRaises(ValueError):
            prepare("EUR/USD 1; BTC/USD 2","single")
        for layout in FORMATS:
            values=rows[:1] if layout=="single" else rows
            for lang in ("ru","en"):
                image=render_manual(values,layout,"premium",lang)
                with Image.open(BytesIO(image)) as im:
                    n=len(values)
                    heights={"single":880,"history":610+n*88,"series":620+n*88,"daily":630+n*88,"weekly":610+((n+1)//2)*160,"mobile":1180,"desktop":1050}
                    self.assertEqual(im.size,(1600 if layout=="desktop" else 1080,heights[layout]))
                    im.verify()
                captions=make_captions(values,lang)
                self.assertEqual(len(set(captions)),3)
                self.assertTrue(all(("не реальные сделки" if lang=="ru" else "No actual executions") in c for c in captions))
        for theme in THEMES:
            with Image.open(BytesIO(render_manual(rows,"history",theme))) as im:
                im.verify()
        extremes=prepare("; ".join(["XAU/USD OTC +999999999999.99"]*8),"history")
        for layout in FORMATS:
            with Image.open(BytesIO(render_manual(extremes[:1] if layout=="single" else extremes,layout,"light"))) as im:
                im.verify()

class Period(unittest.IsolatedAsyncioTestCase):
    async def test_period_pagination(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        from bot.editor import report_period as p
        start,end=p.window("7d",datetime(2023,11,15,tzinfo=timezone.utc))
        row=dict(id=1,asset_id=7,is_demo=False,amount="10",profit="8.50",
                 action="up",close_price="1.01",close_timestamp=1700000000000)
        api=SimpleNamespace(pairs_binary=AsyncMock(return_value=[dict(id=7,symbol="EUR/USD")]),
                            trades=AsyncMock(side_effect=[{"trades":[row]},{"trades":[row]}]))
        rows=await p.collect(api,"token","real",start,end)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0].profit,Decimal("8.50"))
        self.assertEqual(api.trades.call_count,2)
        from bot.editor.terminal_reports import daily_buckets,period_report
        buckets=daily_buckets(rows,start,end)
        self.assertEqual(len(buckets),7)
        self.assertEqual(sum(v[0] for v in buckets.values()),Decimal("8.50"))
        for wide,size in ((True,(1600,1100)),(False,(1080,1800))):
            with Image.open(BytesIO(period_report(rows,"real",start,end,wide))) as im:
                self.assertEqual(im.size,size)
                im.verify()
        api.trades=AsyncMock(side_effect=[{"trades":[row]},{"trades":[]}])
        with self.assertRaises(ValueError):
            await p.collect(api,"token","real",start,end)

class Approval(unittest.IsolatedAsyncioTestCase):
    async def test_atomic_approval(self):
        import hashlib
        from pathlib import Path

        from bot.editor import store
        from bot.config import settings
        # The child runs in pytest's tmp_path; a relative database path
        # would resolve under mint/ and reuse an earlier run's approval.
        settings.db_path = str(Path.cwd() / "profit-test.db")
        await store.init()
        await store.attach(-100123,100,"Test")
        await store.enable(True)
        pid = await store.enqueue(-100123,"body","profit",100,status="draft",media_type="photo",media_id="image")
        self.assertIsInstance(pid, int, "The isolated database must accept the new draft")
        rev = hashlib.sha256(b"bodyimage").hexdigest()[:16]
        self.assertIsNone(await store.claim(pid))
        self.assertIsNone(await store.claim(pid,profit_revision=rev,profit_owner=200))
        self.assertIsNone(await store.claim(pid,profit_revision="old",profit_owner=100))
        self.assertIsNone(await store.claim(now=100))
        claimed = await store.claim(pid,profit_revision=rev,profit_owner=100)
        self.assertIsNotNone(claimed, "The owner and matching revision must claim the draft")
        self.assertEqual(claimed["id"],pid)
        self.assertIsNone(await store.claim(pid,profit_revision=rev,profit_owner=100))

unittest.main()
'''
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH":str(root / "mint")}
    result = subprocess.run([sys.executable,"-c",script],cwd=tmp_path,
                            env=env,text=True,capture_output=True,timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
