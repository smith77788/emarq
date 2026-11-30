"""Обработчики API #4 без FastAPI. База оборачивает их в роуты:

    GET  /api/leagues/current          -> api_current(conn)
    GET  /api/leagues/{league}/table   -> api_table(conn, league)
    POST /api/battles                  -> api_create_battle(conn, body)
    GET  /api/battles/{id}             -> api_get_battle(conn, id)

Пересчёт таблицы (по расписанию базы) — recompute_league() на данных трек-рекорда #8.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from features import presentation as p

from . import store
from .battle import BattleSide, run_battle
from .ranking import RUIN_PENALTY_FROM, League, StrategyResult, rank_league

SEASON_WEEKS = 4   # сезон 4 недели (docs/specs/04-battle-leagues.md)


def _decorate_row(row: dict) -> dict:
    """Готовые к отрисовке ячейки для Mini App: роль цвета + строка показа.

    Семантика цвета по BRAND.md: доход зелёный/красный, просадка красная, высокий
    риск разорения — предупреждением (gold), рейтинг нейтральный (оранжевый — только бренд).
    """
    dd = row["max_dd"]
    ruin = row["p_ruin"]
    return {
        **row,
        "return": p.pct_cell(row["return_pct"]),
        "drawdown": {"value": dd, "role": "down" if dd > 0 else "flat",
                     "display": p.pct(-dd) if dd else "0.0%"},
        "ruin": {"value": ruin, "role": "warn" if ruin > RUIN_PENALTY_FROM else "flat",
                 "display": f"{ruin * 100:.1f}%"},
        "rating": {"value": row["score"], "role": "flat", "display": f"{row['score']:+.2f}"},
        "rank_badge": f"#{row['rank']}" if row["rank"] else "—",
        "ranked": row["rank"] is not None,
    }

# Колонки таблицы лиги в UI: доход, макс. просадка, риск, рейтинг.
TABLE_COLUMNS = [
    {"key": "return_pct", "title": "Доход"},
    {"key": "max_dd", "title": "Макс. просадка"},
    {"key": "p_ruin", "title": "Риск"},
    {"key": "score", "title": "Рейтинг"},
]
RANKING_NOTE = ("Рейтинг учитывает риск и просадку, а не только доход: стратегия на большом "
                "плече с глубокой просадкой стоит в таблице ниже, даже если заработала больше.")


def ensure_current_season(conn: sqlite3.Connection, now: datetime | None = None) -> dict:
    """Возвращает активный сезон, создавая новый 4-недельный, если активного нет.

    Истёкший сезон (ends_at в прошлом) закрывается, и открывается следующий — так
    расписание лиг не замирает без ручного вмешательства.
    """
    now = now or datetime.now(timezone.utc)
    season = store.current_season(conn)
    if season is not None and season.get("ends_at"):
        try:
            if datetime.fromisoformat(season["ends_at"]) > now:
                return season
        except ValueError:
            return season
        conn.execute("UPDATE seasons SET status = 'finished' WHERE id = ?", (season["id"],))
        conn.commit()
    elif season is not None:
        return season
    starts = now
    ends = now + timedelta(weeks=SEASON_WEEKS)
    name = f"Сезон {starts:%Y-%m-%d}"
    store.create_season(conn, name, starts.isoformat(), ends.isoformat(), "active")
    return store.current_season(conn)


def recompute_league(conn: sqlite3.Connection, season_id: int, results: list[StrategyResult],
                     now: datetime | None = None) -> list[dict]:
    """Строит рейтинг по лигам и сохраняет. results — из трек-рекорда #8 (реальные сделки)."""
    entries = []
    for league in League:
        entries += rank_league([r for r in results if r.league is league])
    store.upsert_entries(conn, season_id, entries, now)
    return [e.to_dict() for e in entries]


def api_current(conn: sqlite3.Connection) -> dict:
    season = store.current_season(conn)
    if season is None:
        return {"season": None, "leagues": [l.value for l in League], "columns": TABLE_COLUMNS,
                "ranking_note": RANKING_NOTE}
    return {"season": season, "leagues": [l.value for l in League], "columns": TABLE_COLUMNS,
            "ranking_note": RANKING_NOTE}


def api_table(conn: sqlite3.Connection, league: str) -> dict:
    league = League(league).value   # валидация имени лиги
    season = store.current_season(conn)
    if season is None:
        return {"league": league, "season": None, "rows": [], "columns": TABLE_COLUMNS,
                "ranking_note": RANKING_NOTE}
    rows = store.league_table(conn, season["id"], league)
    return {"league": league, "season": season, "rows": [_decorate_row(r) for r in rows],
            "columns": TABLE_COLUMNS, "ranking_note": RANKING_NOTE}


def api_create_battle(conn: sqlite3.Connection, body: dict, now: datetime | None = None) -> dict:
    """body: {a: {...}, b: {...}, starts_at, ends_at}. Победитель — по риск-скорр. счёту."""
    a, b = body["a"], body["b"]
    side_a = BattleSide(a["strategy_id"], a["return_pct"], a["max_dd"], a.get("p_ruin", 0.0))
    side_b = BattleSide(b["strategy_id"], b["return_pct"], b["max_dd"], b.get("p_ruin", 0.0))
    result = run_battle(side_a, side_b)
    bid = store.save_battle(conn, result, body["starts_at"], body["ends_at"])
    out = result.to_dict()
    out["id"] = bid
    return out


def api_get_battle(conn: sqlite3.Connection, battle_id: int) -> dict | None:
    return store.get_battle(conn, battle_id)
