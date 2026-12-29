"""Result cards and captions: real API rows only, exact Decimal totals, reference-style copy within limits.

Runs in a subprocess with PYTHONPATH=mint (the MINT runtime's ``bot`` package), like the other
mint tests. Needs only Pillow: the model, the copy and the renderer have no aiogram/DB imports.
"""
import os
import subprocess
import sys
from pathlib import Path


def test_result_cards_contract(tmp_path):
    script = r'''
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from PIL import Image

from bot.services import channel_cards as cards, channel_copy as copy
from bot.services.result_model import (AccountMismatch, Trade, duration, last_series, summarize,
                                       trade_from_api, trades_from_api, usd)

def row(i, profit, *, demo=False, close=1765900000000, amount="100", payout=None):
    return {"id": i, "asset_id": 31, "action": "up", "amount": amount, "payout": payout, "profit": profit,
            "open_price": "1.09412", "open_timestamp": close - 15000, "close_price": "1.09420",
            "close_timestamp": close, "is_demo": demo}

PAIRS = {31: {"id": 31, "symbol": "AUDNZD", "is_otc": True, "digits": 5}}

def T(i, profit, ts, amount="100", asset=31):
    return Trade(i, asset, "up", Decimal(amount), Decimal(profit), ts - 15, ts,
                 Decimal("1.09412"), Decimal("1.09420"), False)

class Model(unittest.TestCase):
    def test_pending_is_not_a_loss(self):
        r = row(1, None); r["close_timestamp"] = None; r["close_price"] = None
        self.assertIsNone(trade_from_api(r))

    def test_real_mode_refuses_demo_rows(self):
        with self.assertRaises(AccountMismatch):
            trades_from_api([row(1, "90"), row(2, "-100", demo=True)], demo=False)

    def test_dedupe_sort_and_exact_decimal(self):
        rows = [row(2, "0.1", close=1765900020000), row(1, "0.2", close=1765900010000), row(2, "0.1", close=1765900020000)]
        ts = trades_from_api(rows, demo=False)
        self.assertEqual([t.id for t in ts], [1, 2])
        s = summarize(ts)
        self.assertEqual(s.net, Decimal("0.30"))            # not 0.30000000000000004
        self.assertIsInstance(s.net, Decimal)

    def test_summary_counts_losses_and_refunds(self):
        ts = [T(1, "-100", 1000), T(2, "92", 1100), T(3, "0", 1200), T(4, "92", 1300), T(5, "92", 1400)]
        s = summarize(ts)
        self.assertEqual((s.wins, s.losses, s.refunds, s.n), (3, 1, 1, 5))
        self.assertEqual(s.net, Decimal("176"))
        self.assertEqual(s.max_win_streak, 3)                # a refund (±0) does not break a streak
        self.assertEqual(s.win_rate, 75)                     # refunds are neither won nor lost
        self.assertTrue(s.recovered)
        self.assertEqual(s.curve[-1][1], s.net)

    def test_series_breaks_on_gap_or_asset(self):
        ts = [T(1, "90", 1000), T(2, "90", 1060, asset=12), T(3, "90", 1100), T(4, "90", 1150)]
        self.assertEqual([t.id for t in last_series(ts, 1200)], [3, 4])

    def test_formatting(self):
        self.assertEqual(usd(Decimal("1300")), "$1,300.00")
        self.assertEqual(usd(Decimal("-500"), sign=True)[-7:], "$500.00")
        self.assertEqual(duration(15, "ru"), "15 сек")
        self.assertEqual(duration(75), "1 min 15 sec")

class Copy(unittest.TestCase):
    def setUp(self):
        self.win = summarize([T(i, "270", 1000 + 30 * i, "300") for i in range(5)], asset="AUD/NZD OTC")
        self.mixed = summarize([T(1, "-300", 1000, "300")] + [T(i, "270", 1000 + 30 * i, "300") for i in range(2, 6)],
                               asset="AUD/NZD OTC")
        self.red = summarize([T(1, "-100", 1000), T(2, "92", 1100)], day="2026-12-09")

    def test_reference_first_line(self):
        cap = copy.series_caption(self.win, "ru")
        self.assertTrue(cap.startswith("🔥🔥🔥 <b>+$1 350. 5 сделок. Ни одного минуса.</b>"), cap)
        self.assertIn("👇", cap)

    def test_series_editions_keep_the_real_result_on_the_first_line(self):
        captions = {copy.series_edition(self.mixed, "ru", 3, edition=i) for i in range(512)}
        # When the card can only show part of a series the factual note replaces the detail pool.
        self.assertEqual(len(captions), 64)
        for text in captions:
            self.assertIn("+$780", text.splitlines()[0])
            self.assertIn("AUD/NZD OTC", text)
            self.assertIn("5 сделок · 4 в плюс · 1 в минус", text)
            self.assertIn("последние 3 из 5", text)
            self.assertIn("Внеси депозит.", text)
        red = copy.series_edition(self.red, "ru", 3, edition=1)
        self.assertIn("−$8", red.splitlines()[0])
        self.assertNotIn("🔥", red)

    def test_premium_emoji_wrap_keeps_fallback(self):
        from bot import premium_emoji as pe
        cap = copy.series_caption(self.win, "ru")
        sent = copy.premium(cap)
        self.assertIn(f'<tg-emoji emoji-id="{pe.FIRE}">🔥</tg-emoji>', sent)
        self.assertIn(f'<tg-emoji emoji-id="{pe.FINGER_DOWN}">👇</tg-emoji>', sent)
        import re
        self.assertEqual(re.sub(r"</?tg-emoji[^>]*>", "", sent), cap)      # strip the tags → the plain caption
        for eid in re.findall(r'emoji-id="(\d+)"', sent):
            self.assertIn(eid, pe.ALLOWED)                                   # only registry ids
        code = copy.premium("<code>A🔥</code> ➡️")
        self.assertEqual(code, "<code>A🔥</code> ➡️")                        # code and no-twin glyphs untouched
        self.assertEqual(copy.split_icon("🚀 START COPYTRADING"), ("START COPYTRADING", pe.ROCKET))
        self.assertEqual(copy.split_icon("JOIN"), ("JOIN", None))

    def test_losses_are_stated_and_not_hidden(self):
        cap = copy.series_caption(self.mixed, "ru", shown=3)
        self.assertIn("Минусов: 1.", cap)
        self.assertIn("Первая ушла в минус", cap)
        self.assertNotIn("минусы тоже на картинке", cap)     # 5 trades, card shows 3: no such claim
        self.assertIn("минусы тоже на картинке", copy.series_caption(self.mixed, "ru", shown=5))

    def test_red_day_has_no_fire(self):
        cap = copy.stats_caption(self.red, "ru")
        self.assertTrue(cap.startswith("Статистика бота за 9 декабря\n"))
        self.assertIn("−$8", cap)

    def test_no_forbidden_claims(self):
        promo = copy.Promo("MINT50", 50, "Terms as configured.", date(2026, 12, 20), Decimal(20), Decimal(20000))
        texts = [copy.series_caption(self.win, lg) for lg in ("ru", "en")]
        texts += [copy.stats_caption(self.red, lg, help_line=True) for lg in ("ru", "en")]
        texts += [copy.table_caption(self.red, lg) for lg in ("ru", "en")]
        texts += [copy.promo_caption(promo, lg, copy.Links("https://x.test"), st)
                  for lg in ("ru", "en") for st in ("community", "official")]
        banned = ("зарабат", "earn", "человек уже", "people already", "a week", "в неделю", "таймер",
                  "my name", "меня зовут", "guarantee profit", "гарантир")
        for t in texts:
            low = t.lower().replace("не гарантируют", "").replace("don't guarantee", "")
            for b in banned:
                self.assertNotIn(b, low, t)
            self.assertTrue(t.rstrip().endswith("</i>"), t)    # every post ends with the risk line
            self.assertLess(len(t), 1024)                       # Telegram photo caption limit

    def test_promo_uses_config_only(self):
        p = copy.Promo("MINT50", 50, "Min deposit $20.", date(2026, 12, 20), Decimal(20), Decimal(20000))
        self.assertTrue(p.active(date(2026, 12, 20)))
        self.assertFalse(p.active(date(2026, 12, 21)))
        self.assertFalse(copy.Promo("MINT50", 50, "").active(date(2026, 12, 1)))
        cap = copy.promo_caption(p, "ru")
        self.assertIn("➡️➡️ <code>MINT50</code> ⬅️⬅️", cap)
        self.assertIn("💲100 — на балансе 💲150 (бонус $50)", cap)
        self.assertIn("до 20 декабря", cap)
        self.assertNotIn("<b><code>", copy.promo_caption(p, "en", style="official"))   # code isn't nested in bold

    def test_buttons_follow_reference_and_config(self):
        from bot import premium_emoji as pe
        got = copy.buttons_for("series", "ru", {"demo", "deposit"})
        self.assertEqual([x[1] for x in got], ["🚀 Запустить АВТОТРЕЙД ДЕМО", "💰 Внести депозит"])
        self.assertEqual(copy.buttons_for("series", "ru", {"demo"})[0][0], "demo")     # no link → no button
        self.assertEqual(copy.buttons_for("series", "en", {"demo"}), [("demo", "🟢 LET'S GO", "success")])
        self.assertEqual(copy.buttons_for("weekstats", "en", {"demo", "help"}), [
            ("demo", "🟢 I'M IN", "success"), ("help", "MESSAGE ME", "primary"),
        ])
        self.assertEqual(copy.buttons_for("weekstats", "ru", {"help"}), [])
        self.assertEqual(copy.buttons_for("weekstats", "ru", {"help", "platform"}), [
            ("platform", "JOIN US", "success"),
        ])
        self.assertEqual(copy.split_icon("🟢 LET'S GO"), ("LET'S GO", pe.GREEN))
        self.assertEqual(copy.buttons_for("promo", "ru", {"bonus", "demo"}), [
            ("bonus", "🎁 Активировать бонус", "success"),
        ])

class Render(unittest.TestCase):
    def test_cards_render(self):
        out = Path("cards"); out.mkdir()
        ts = [T(i, "270" if i % 4 else "-300", 1765900000 + 40 * i, "300") for i in range(1, 14)]
        day = summarize(ts, day="2025-12-16")
        ser = summarize(ts[-5:])
        for lang in ("en", "ru"):
            for fn, s, name in ((cards.render_series, ser, "s"), (cards.render_day, day, "d"),
                                (cards.render_table, day, "t")):
                p = fn(s, out / f"{name}-{lang}.png", lang, pairs=PAIRS)
                with Image.open(p) as im:
                    self.assertEqual(im.width, 1179)
                    self.assertGreater(im.height, 1000)
        sample = cards.render_series(ser, out / "sample.png", "en", pairs=PAIRS, sample=True)
        with Image.open(sample) as im:
            rgb = im.convert("RGB")
            edge = rgb.getpixel((5, 10))
            row = [rgb.getpixel((x, 30)) for x in range(0, rgb.width, 3)]
        # #130: a compact slate «SAMPLE» header across the top instead of the diagonal overlay
        self.assertEqual(edge, (35, 42, 59))
        self.assertTrue(any(min(p) > 200 for p in row))      # its white label is drawn

    def test_empty_refuses(self):
        with self.assertRaises(ValueError):
            cards.render_table(summarize([]), Path("x.png"), "en")

class Desk(unittest.TestCase):
    """Broker Desk style (binodex/broker-web): same data, the terminal's tokens and components."""

    def test_desk_cards_render(self):
        from bot.services import channel_cards_desk as desk
        out = Path("desk"); out.mkdir()
        ts = [T(i, "270" if i % 4 else "-300", 1765900000 + 40 * i, "300") for i in range(1, 14)]
        day = summarize(ts, day="2025-12-16")
        ser = summarize(ts[-5:])
        for lang in ("en", "ru"):
            for fn, s, name in ((desk.render_series, ser, "s"), (desk.render_day, day, "d"),
                                (desk.render_table, day, "t")):
                with Image.open(fn(s, out / f"{name}-{lang}.png", lang, pairs=PAIRS)) as im:
                    self.assertEqual(im.width, 1179)
                    self.assertEqual(im.convert("RGB").getpixel((3, 300)), (11, 14, 17))   # #0b0e11
        with self.assertRaises(ValueError):
            desk.render_table(summarize([]), Path("x.png"), "en")

    def test_desk_demo_is_marked(self):
        from dataclasses import replace
        from bot.services import channel_cards_desk as desk
        ts = [T(i, "90", 1765900000 + 40 * i) for i in range(1, 4)]
        real = desk.render_series(summarize(ts), Path("r.png"), "en", pairs=PAIRS)
        demo = desk.render_series(summarize([replace(t, is_demo=True) for t in ts], demo=True), Path("d.png"),
                                  "en", pairs=PAIRS)
        with Image.open(real) as a, Image.open(demo) as b:
            self.assertNotEqual(a.tobytes(), b.tobytes())
        self.assertIn("DEMO ACCOUNT", desk.TEXT["en"]["src_demo"])
        self.assertIn("ДЕМО-СЧЁТ", desk.TEXT["ru"]["src_demo"])

    def test_desk_format_and_brand(self):
        from bot.services import channel_cards_desk as desk
        self.assertEqual(desk.money(Decimal("1234.5"), sign=True), "+1,234.50")
        self.assertEqual(desk.money(Decimal("-300")), "-300.00")
        self.assertEqual(desk.money(Decimal("0"), sign=True), "0.00")
        self.assertEqual(desk.price(Decimal("1.0941"), 5), "1.09410")
        polys = desk.BRAND_POLYS                          # «B» outline + its two counters
        self.assertEqual(len(polys), 3)
        for poly in polys:
            self.assertTrue(all(8 <= x <= 24 and 7.9 <= y <= 25.1 for x, y in poly))

class AppLook(unittest.TestCase):
    def test_chart_points_are_exact_and_end_at_net(self):
        ts = [T(i, "270" if i % 4 else "-300", 1765900000 + 1800 * i, "300") for i in range(1, 9)]
        s = summarize(ts, day="2025-12-16")
        pts, labels, tip = cards._buckets(s, "en")
        self.assertEqual(pts[0][1], Decimal(0))
        self.assertEqual(pts[-1][1], s.net)
        self.assertTrue(all(isinstance(v, Decimal) for _, v in pts))
        self.assertTrue(labels and tip.endswith(":00"))

    def test_app_demo_keeps_its_mark(self):
        from dataclasses import replace
        ts = [T(i, "90", 1765900000 + 40 * i) for i in range(1, 4)]
        real = cards.render_series(summarize(ts), Path("ar.png"), "ru", pairs=PAIRS)
        demo = cards.render_series(summarize([replace(t, is_demo=True) for t in ts], demo=True),
                                   Path("ad.png"), "ru", pairs=PAIRS)
        with Image.open(real) as a, Image.open(demo) as b:
            self.assertNotEqual(a.tobytes(), b.tobytes())

class PlatformIcons(unittest.TestCase):
    def test_app_icons_render_from_their_svg(self):
        from bot.services import svg_icons as si
        for name in ("clock-square-32", "arrow-right-up", "square-top-down", "clock-circle", "flag",
                     "stopwatch", "close"):
            im = si.sprite(name, 48, (148, 171, 206))
            self.assertEqual(im.size, (48, 48))
            lo, hi = im.getchannel("A").getextrema()
            self.assertEqual(lo, 0)
            self.assertGreater(hi, 200, name)
        leaf = si.leaf(50, 62)
        self.assertGreater(leaf.getchannel("A").getextrema()[1], 200)
        r, g, b, _a = leaf.getpixel((leaf.width // 2 + 8, 8))
        self.assertGreater(g, r)                             # the mark is mint

    def test_path_parser(self):
        from bot.services import svg_icons as si
        subs = si.path_points("M1 2L3 4H5V6Z m1 1 l2 0", steps=4)
        self.assertEqual(subs[0], ([(1.0, 2.0), (3.0, 4.0), (5.0, 4.0), (5.0, 6.0)], True))
        self.assertEqual(subs[1], ([(2.0, 3.0), (4.0, 3.0)], False))
        self.assertEqual(si.parse_transform("translate(2 3) scale(2)"), (2, 0, 0, 2, 2, 3))

class CaptionVariants(unittest.TestCase):
    """«Другой вариант текста»: hook and call to try change, every figure and the risk line stay."""
    def base(self, net="780"):
        ts = [T(i, net if i == 1 else "0", 1765900000 + 40 * i) for i in range(1, 4)]
        return copy.stats_caption(summarize(ts, day="2026-12-16"), "ru")

    def test_variants_keep_the_figures(self):
        import asyncio
        from bot.services import caption_variants as cv
        base = self.base()
        out = asyncio.run(cv.variants(base, "daystats", "ru", 3))
        self.assertEqual(out[0], base)
        self.assertEqual(len(set(out)), 3)
        for text in out[1:]:
            for line in base.split("\n"):
                if "$" in line or "%" in line or line.startswith("<i>"):
                    self.assertIn(line, text)            # net, counts, win rate, risk: unchanged
            self.assertIn("👇 ", text)
        fresh = asyncio.run(cv.variants(base, "daystats", "ru", 2, keep_base=False, avoid=tuple(out)))
        self.assertNotIn(base, fresh)

    def test_red_result_gets_no_fire_and_ai_lines_are_checked(self):
        import asyncio
        from bot.services import caption_variants as cv
        red = self.base("-300")
        self.assertFalse(cv.positive(red))
        for text in asyncio.run(cv.variants(red, "daystats", "ru", 3))[1:]:
            self.assertNotIn("🔥", text.split("\n")[0])
        got = cv.parse('{"variants": [{"hook": "Гарантированная прибыль каждый день", "cta": "Попробуй бота на демо сейчас"},'
                       ' {"hook": "Плюс 900 долларов за час", "cta": "Попробуй бота на демо сейчас"},'
                       ' {"hook": "Вот это заход, смотри сам 🚀", "cta": "Попробуй бота MINT на демо сам"}]}', True)
        self.assertEqual(got, [("Вот это заход, смотри сам 🚀", "Попробуй бота MINT на демо сам")])
        self.assertEqual(cv.parse("not json", True), [])
        self.assertEqual(asyncio.run(cv.variants("promo text", "promo", "ru")), ["promo text"])

class PostEdit(unittest.TestCase):
    def test_marks_are_kept_on_edit(self):
        from bot.services import post_edit as pe
        out = pe.ensure_marks("Закрыли день в плюс", "ru", demo=True)
        self.assertIn("Демо-счёт", out)
        same = pe.ensure_marks("Демо-счёт, закрыли день", "ru", demo=True)
        self.assertEqual(same, "Демо-счёт, закрыли день")
        both = pe.ensure_marks("Day closed", "en", demo=True, sample=True)
        self.assertIn("Demo account", both)
        self.assertIn("SAMPLE", both)
        self.assertEqual(pe.ensure_marks("Day closed", "en"), "Day closed")
        # the card shows the big «Демо-счёт» badge: the text may drop every demo word
        self.assertEqual(pe.ensure_marks("Закрыли день в плюс", "ru", demo=True, badge=True), "Закрыли день в плюс")
        self.assertIn("SAMPLE", pe.ensure_marks("Day closed", "en", demo=True, sample=True, badge=True))
        self.assertEqual(pe.ensure_plain_marks("Плюс за день", demo=True), "Плюс за день\n\nДемо-счёт.")
        self.assertEqual(pe.ensure_plain_marks("Демо: плюс", demo=True), "Демо: плюс")
        self.assertIn("Hypothetical", pe.ensure_plain_marks("Five wins", example=True))

    def test_plain_text_is_escaped_and_limits_hold(self):
        from bot.services import post_edit as pe
        self.assertEqual(pe.from_plain(" a < b & c "), "a &lt; b &amp; c")
        self.assertEqual(pe.plain("<b>x</b> &amp; y"), "x & y")
        self.assertIsNone(pe.check("ok", photo=True))
        self.assertIsNotNone(pe.check("   ", photo=True))
        self.assertIsNotNone(pe.check("x" * 1025, photo=True))
        self.assertIsNone(pe.check("x" * 1025, photo=False))

unittest.main(argv=["x"], exit=True)
'''
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'mint')}
    result = subprocess.run([sys.executable, '-c', script], cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=180)
    assert result.returncode == 0, result.stdout + result.stderr
