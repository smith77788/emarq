"""Use the uploaded artwork first, then existing BinoDex App cards omitted from the archive."""
from pathlib import Path


def image(path: Path) -> Path:
    if path.exists():
        return path
    cards = Path(__file__).resolve().parents[2] / "assets" / "cards"
    name = {
        "welcome.jpg": "in-market.jpg", "pairs.jpg": "in-market.jpg", "session.jpg": "in-market.jpg",
        "signal_bull.jpg": "profit-hero.jpg", "signal_bear.jpg": "loss-hero.jpg", "unlock.jpg": "level-5.jpg",
        **{f"lvl{n}.jpg": f"level-{n}.jpg" for n in range(1, 6)},
    }.get(path.name)
    fallback = cards / name if name else path
    return fallback if fallback.exists() else path
