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

class Approval(unittest.IsolatedAsyncioTestCase):
    async def test_atomic_approval(self):
        import hashlib
        from bot.editor import store
        from bot.config import settings
        settings.db_path = "profit-test.db"
        await store.init()
        await store.attach(-100123,100,"Test")
        await store.enable(True)
        pid = await store.enqueue(-100123,"body","profit",100,status="draft",media_type="photo",media_id="image")
        rev = hashlib.sha256(b"bodyimage").hexdigest()[:16]
        self.assertIsNone(await store.claim(pid))
        self.assertIsNone(await store.claim(pid,profit_revision=rev,profit_owner=200))
        self.assertIsNone(await store.claim(pid,profit_revision="old",profit_owner=100))
        self.assertIsNone(await store.claim(now=100))
        claimed = await store.claim(pid,profit_revision=rev,profit_owner=100)
        self.assertEqual(claimed["id"],pid)
        self.assertIsNone(await store.claim(pid,profit_revision=rev,profit_owner=100))

unittest.main()
'''
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH":str(root / "mint")}
    result = subprocess.run([sys.executable,"-c",script],cwd=tmp_path,
                            env=env,text=True,capture_output=True,timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
