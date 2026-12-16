"""Generate an offline QA gallery; never uploads or publishes any content."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mint"))

from PIL import Image, ImageDraw  # noqa: E402
from bot.editor.profit_studio import Result  # noqa: E402
from bot.editor.profit_design import THEMES, render  # noqa: E402
from bot.editor.content_formats import TOPICS, artwork, topic_for, promo_topic  # noqa: E402

from io import BytesIO  # noqa: E402
from bot.editor.terminal_reports import FORMATS, render_report, period_report  # noqa: E402
from bot.editor import manual_visual  # noqa: E402


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "var/profit-qa"
    out.mkdir(parents=True, exist_ok=True)
    close = datetime(2025, 1, 1, tzinfo=timezone.utc)
    end = int(close.timestamp()) * 1000
    # Deterministic visual test values, NOT a real market or real settlement.
    rows = []
    for i in range(40):
        o = 100 + i * .08 + ((i % 5) - 2) * .18
        c = o + (.35 if i % 3 else -.42)
        rows.append([end - (40-i)*60000, o, max(o,c)+.22, min(o,c)-.21, c])
    for chart_mode in ("chart", "unavailable"):
        sheet = Image.new("RGB", (6 * 270, 3 * 338), "#20242c")
        for col, theme in enumerate(THEMES):
            for row, profit in enumerate(("8.50", "-10", "0")):
                result = Result(1, "EUR/USD OTC", True, Decimal("10"), Decimal(profit),
                                "up", close, 7)
                im = Image.open(BytesIO(render(result, theme, rows if chart_mode=="chart" else []))).convert("RGB")
                draw = ImageDraw.Draw(im)
                # Every image carries an unambiguous fixture warning, independent of its file name.
                draw.rectangle((0, 0, 1080, 34), fill="#7e2635")
                draw.text((16, 8), "QA FIXTURE - SYNTHETIC DATA - NOT FOR PUBLICATION", fill="white")
                im.save(out / f"{theme}-{result.outcome.lower()}-{chart_mode}.png")
                sheet.paste(im.resize((270, 338), Image.Resampling.LANCZOS), (col * 270, row * 338))
        sheet.save(out / f"contact-sheet-{chart_mode}.png")

    sheet=Image.new("RGB",(5*270,4*338),"#20242c")
    for li,lang in enumerate(("ru","en")):
        topics=[(k,topic_for(k,lang)) for k in TOPICS]
        topics.append(("promo",promo_topic("QA_EXAMPLE","Illustrative terms only; not an active offer.","2099-01-01T00:00:00Z","https://example.org/terms",language=lang)))
        for i,(kind,topic) in enumerate(topics):
            theme=list(THEMES)[i%len(THEMES)]
            im=Image.open(BytesIO(artwork(topic,theme))).convert("RGB")
            draw=ImageDraw.Draw(im)
            draw.rectangle((0,0,1080,34),fill="#7e2635")
            draw.text((16,8),"QA FIXTURE - NOT FOR PUBLICATION",fill="white")
            im.save(out/f"editorial-{lang}-{kind}.png")
            sheet.paste(im.resize((270,338),Image.Resampling.LANCZOS),((i%5)*270,(li*2+i//5)*338))
    sheet.save(out/"contact-sheet-editorial.png")
    fixtures=[Result(i+1,"EUR/USD OTC" if i%2 else "USD/JPY",True,Decimal("150"),
                     Decimal(p),"up" if i%2 else "down",close+timedelta(minutes=i),7,
                     close+timedelta(minutes=i,seconds=-15))
              for i,p in enumerate(("135","-150","135","0","135"))]
    for layout in FORMATS:
        for n in (1,3,5):
            im=Image.open(BytesIO(render_report(fixtures[:n],"demo",layout))).convert("RGB")
            draw=ImageDraw.Draw(im)
            draw.rectangle((0,0,im.width,30),fill="#7e2635")
            draw.text((16,8),"QA FIXTURE - SYNTHETIC DATA - NOT FOR PUBLICATION",fill="white")
            im.save(out/f"terminal-{layout}-{n}.png")
    for days in (7,30):
        end=close+timedelta(days=days-1,hours=12)
        dated=[Result(i+1,r.symbol,True,r.amount,r.profit,r.direction,
                      close+timedelta(days=i*(days-1)//4,minutes=15),r.asset_id)
               for i,r in enumerate(fixtures)]
        for wide in (False,True):
            im=Image.open(BytesIO(period_report(dated,"demo",close,end,wide))).convert("RGB")
            draw=ImageDraw.Draw(im)
            draw.rectangle((0,0,im.width,30),fill="#7e2635")
            draw.text((16,8),"QA FIXTURE - SYNTHETIC DATA - NOT FOR PUBLICATION",fill="white")
            im.save(out/f"period-{days}-{'desktop' if wide else 'mobile'}.png")

    for layout in manual_visual.FORMATS:
        entries=manual_visual.prepare("EUR/USD +125" if layout=="single" else "EUR/USD +125; GBP/USD +240; BTC/USD -10",layout)
        for lang in ("ru","en"):
            (out/f"manual-{layout}-{lang}.png").write_bytes(manual_visual.render_manual(entries,layout,"premium",lang))


if __name__ == "__main__":
    main()
