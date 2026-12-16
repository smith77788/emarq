"""Generate an offline QA gallery; never uploads or publishes any content."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mint"))

from PIL import Image, ImageDraw  # noqa: E402
from bot.editor.profit_studio import Result  # noqa: E402
from bot.editor.profit_design import THEMES, render  # noqa: E402

from io import BytesIO  # noqa: E402


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "var/profit-qa"
    out.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGB", (6 * 270, 3 * 338), "#20242c")
    for col, theme in enumerate(THEMES):
        for row, profit in enumerate(("8.50", "-10", "0")):
            result = Result(1, "EUR/USD OTC", True, Decimal("10"), Decimal(profit),
                            "up", datetime(2025, 1, 1, tzinfo=timezone.utc), 7)
            # Intentionally no broker candles: QA fixtures must never impersonate live data.
            im = Image.open(BytesIO(render(result, theme))).convert("RGB")
            draw = ImageDraw.Draw(im)
            draw.rectangle((0, 0, 1080, 32), fill="#7e2635")
            draw.text((16, 8), "QA FIXTURE - NOT BROKER DATA - NOT FOR PUBLICATION", fill="white")
            im.save(out / f"{theme}-{result.outcome.lower()}.png")
            sheet.paste(im.resize((270, 338), Image.Resampling.LANCZOS), (col * 270, row * 338))
    sheet.save(out / "contact-sheet.png")


if __name__ == "__main__":
    main()
