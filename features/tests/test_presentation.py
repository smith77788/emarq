"""Тесты брендо-нейтрального презентационного слоя и инъекции бренда (BRAND.md)."""
from datetime import date

import pytest

from features import presentation as p
from features.presentation import NEUTRAL, Brand
from features.quiet_mode import ClosedTrade, DigestInput, build_digest
from features.demo_shadow import ShadowTradeRow, build_summary
from features.demo_shadow import service as shadow_service
from features.battle_leagues import League, StrategyResult
from features.battle_leagues import service as league_service, store as league_store
import sqlite3


BRAND = Brand(name="BinoDex App", slogan="Записывает всё. Не врёт никогда.",
                 unit_emoji="🟠", risk_note="Торговля с плечом рискованна: возможны убытки.")


def test_money_and_pct_are_honest_and_tabular():
    assert p.money(1234.5, "USDT") == "+1 234.50 USDT"
    assert p.money(-6, "USDT") == "−6.00 USDT"          # минус, не дефис, тем же весом
    assert p.money(1000, signed=False) == "1 000.00"
    assert p.pct(0.012) == "+1.2%" and p.pct(-0.004) == "−0.4%" and p.pct(0) == "0.0%"


def test_role_and_indicator_semantics():
    assert (p.role(5), p.role(-5), p.role(0)) == ("up", "down", "flat")
    assert p.indicator(1) == p.UP and p.indicator(-1) == p.DOWN and p.indicator(0) == ""
    cell = p.money_cell(-8, "USDT")
    assert cell == {"value": -8.0, "role": "down", "display": "−8.00 USDT"}


def test_label_is_uppercase_mono():
    assert p.label("Результат сессии") == "<code>РЕЗУЛЬТАТ СЕССИИ</code>"


def test_neutral_brand_adds_nothing():
    assert NEUTRAL.footer_html() == "" and NEUTRAL.risk_line_html() == ""


def test_brand_footer_and_slogan():
    foot = BRAND.footer_html()
    assert "BinoDex App" in foot and "Не врёт никогда" in foot and "<i>" in foot


def _digest():
    return build_digest(DigestInput(date(2026, 11, 29), 1000, 996,
                                    [ClosedTrade("BTC/USDT", -6), ClosedTrade("ETH/USDT", 2)],
                                    [0.01, -0.018, 0.002] * 10, p_ruin=0.012))


def test_digest_is_brand_neutral_by_default():
    html = _digest().to_telegram_html()
    assert "BinoDex App" not in html                      # features/ не содержит бренда
    assert p.DOWN in html                              # индикатор убытка есть
    assert "<code>" in html                            # приборная метка


def test_digest_accepts_injected_brand_footer():
    html = _digest().to_telegram_html(BRAND)
    assert "BinoDex App" in html and "Не врёт никогда" in html


def test_losses_shown_as_prominently_as_profit():
    # Худшая (убыток) и лучшая (прибыль) — обе с индикатором и суммой в одном формате.
    html = _digest().to_telegram_html()
    assert f"{p.DOWN} Худшая: BTC/USDT −6.00 USDT" in html
    assert f"{p.UP} Лучшая: ETH/USDT +2.00 USDT" in html


def test_demo_summary_brand_injection_and_badge():
    rows = [ShadowTradeRow("BTC/USDT", "BUY", "tp", 5.0, "taken"),
            ShadowTradeRow("ETH/USDT", "SELL", "sl", -8.0, "skipped")]
    html = build_summary(rows).to_telegram_html(BRAND)
    assert "BinoDex App" in html and "виртуальная торговля" in html.lower()


def test_demo_api_summary_has_semantic_cells_and_virtual_badge():
    conn = sqlite3.connect(":memory:")
    from features.demo_shadow import store as shadow_store
    shadow_store.init_schema(conn)
    from features.demo_shadow import Candle, ShadowSignal
    shadow_service.run_shadow(conn, 1, ShadowSignal("BTC/USDT", "BUY", 100, 98, 104),
                              [Candle(101, 97, 98)], 1000)   # убыток
    out = shadow_service.api_summary(conn, 1, "7d")
    assert out["virtual"] is True and out["badge"]["role"] == "demo"
    assert out["missed"]["pnl"]["role"] in ("down", "flat", "up")
    assert "display" in out["received"]["pnl"]


def test_league_table_rows_carry_color_roles():
    conn = sqlite3.connect(":memory:")
    league_store.init_schema(conn)
    sid = league_store.create_season(conn, "Сезон 1", "2026-11-01", "2026-11-29")
    league_service.recompute_league(conn, sid, [
        StrategyResult(1, League.GROWTH, 60, return_pct=0.50, max_dd=0.40, p_ruin=0.30),  # безрассудный
        StrategyResult(2, League.GROWTH, 60, return_pct=0.12, max_dd=0.08, p_ruin=0.02),  # осторожный
    ])
    rows = league_service.api_table(conn, "growth")["rows"]
    top = rows[0]
    assert top["strategy_id"] == 2 and top["rank_badge"] == "#1"
    assert top["return"]["role"] == "up"
    assert top["drawdown"]["role"] == "down"
    reckless = next(r for r in rows if r["strategy_id"] == 1)
    assert reckless["ruin"]["role"] == "warn"            # высокий риск разорения — предупреждение
    assert reckless["rating"]["role"] == "flat"          # рейтинг нейтрален (оранжевый = только бренд)
