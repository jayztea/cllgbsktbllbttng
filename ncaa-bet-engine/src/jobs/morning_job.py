from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import pandas as pd

THIS_FILE = Path(__file__).resolve()
ENGINE_DIR = THIS_FILE.parents[2]
PROJECT_ROOT = THIS_FILE.parents[3]
INGEST_DIR = PROJECT_ROOT / "weights" / "src" / "ingest"
PORTFOLIO_DIR = PROJECT_ROOT / "spread_total_projections" / "portfolio"

for p in (str(ENGINE_DIR), str(PROJECT_ROOT), str(INGEST_DIR), str(PORTFOLIO_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from db import get_connection, init_db
from stats_client import fetch_and_store_boxscore, fetch_scoreboard_date
from ev_clv import compute_clv, remove_vig_two_way
from src.models.train import train_current_season_models


def _grade_bet_outcome(row: pd.Series, home_score: int, away_score: int) -> tuple[str, float, float]:
    """
    Returns (result, payout_returned, net_pnl) for a bet row given final scores.
    result in {'win', 'loss', 'push'}.
    """
    stake = float(row["recommended_stake"])
    dec_odds = float(row["decimal_odds_at_bet"])
    market = row["market"]
    selection = row["selection"]
    home_team = row["home_team"]
    away_team = row["away_team"]
    point = row["point"]

    if market == "h2h":
        if home_score == away_score:
            return "push", round(stake, 2), 0.0
        winner = home_team if home_score > away_score else away_team
        if selection == winner:
            payout = stake * dec_odds
            return "win", round(payout, 2), round(payout - stake, 2)
        return "loss", 0.0, round(-stake, 2)

    if market == "spreads" and point is not None:
        pt = float(point)
        if selection == home_team:
            diff = (home_score + pt) - away_score
        elif selection == away_team:
            diff = (away_score + pt) - home_score
        else:
            return "loss", 0.0, round(-stake, 2)

        if diff > 0:
            payout = stake * dec_odds
            return "win", round(payout, 2), round(payout - stake, 2)
        if diff == 0:
            return "push", round(stake, 2), 0.0
        return "loss", 0.0, round(-stake, 2)

    return "loss", 0.0, round(-stake, 2)


def _lookup_closing_clv(conn, bet_row: pd.Series) -> tuple[float | None, float | None, float | None]:
    """
    Finds closing odds snapshot (preferring is_closing=1, else latest snapshot)
    and computes clv_prob_diff = closing_novig_prob - novig_prob_at_bet.
    """
    snaps = pd.read_sql_query(
        """
        SELECT *
        FROM odds_snapshots
        WHERE event_id = ? AND bookmaker = ? AND market = ?
        ORDER BY is_closing DESC, captured_at_utc DESC, id DESC
        """,
        conn,
        params=(bet_row["event_id"], bet_row["bookmaker"], bet_row["market"]),
    )
    if snaps.empty:
        return None, None, None

    latest_ts = snaps["captured_at_utc"].iloc[0]
    batch = snaps[snaps["captured_at_utc"] == latest_ts]

    sel_row = batch[batch["outcome_name"] == bet_row["selection"]]
    opp_row = batch[batch["outcome_name"] != bet_row["selection"]]
    if sel_row.empty:
        return None, None, None

    close_dec = float(sel_row["decimal_odds"].iloc[0])
    if not opp_row.empty:
        opp_dec = float(opp_row["decimal_odds"].iloc[0])
        close_nv, _ = remove_vig_two_way(close_dec, opp_dec)
    else:
        close_nv = 1.0 / close_dec

    clv_diff = compute_clv(float(bet_row["novig_prob_at_bet"]), close_nv)
    return round(close_nv, 4), round(close_dec, 4), round(clv_diff, 4)


def run_morning_pipeline(season: int = 2027, lookback_days: int = 2) -> None:
    init_db()
    now_utc = datetime.now(timezone.utc)

    # 1. Fetch recent scoreboards & box scores for NCAAM and NCAAW
    for d in range(lookback_days + 1):
        day_str = (now_utc - timedelta(days=d)).strftime("%Y%m%d")
        for league in ("NCAAM", "NCAAW"):
            fetch_scoreboard_date(league, day_str)

    with get_connection() as conn:
        final_games = pd.read_sql_query(
            """
            SELECT g.game_id, g.league
            FROM games g
            LEFT JOIN team_game_stats s ON g.game_id = s.game_id
            WHERE g.status = 'final' AND s.game_id IS NULL
            """,
            conn,
        )
    for _, g in final_games.iterrows():
        try:
            fetch_and_store_boxscore(g["league"], str(g["game_id"]))
        except Exception as exc:
            print(f"[Boxscore skip] {g['league']} {g['game_id']}: {exc}")

    # 2. Grade ungraded bet recommendations for CLV, payout, and net PnL
    graded_count = 0
    with get_connection() as conn:
        ungraded = pd.read_sql_query(
            "SELECT * FROM bet_recommendations WHERE result IS NULL",
            conn,
        )
        for _, bet in ungraded.iterrows():
            g_row = conn.execute(
                "SELECT home_score, away_score, status FROM games WHERE game_id = ?",
                (bet["event_id"],),
            ).fetchone()
            if not g_row or g_row["status"] != "final" or g_row["home_score"] is None:
                continue

            close_nv, close_dec, clv_diff = _lookup_closing_clv(conn, bet)
            result, payout_ret, net_pnl = _grade_bet_outcome(
                bet, int(g_row["home_score"]), int(g_row["away_score"])
            )
            conn.execute(
                """
                UPDATE bet_recommendations
                SET closing_novig_prob = ?,
                    closing_decimal_odds = ?,
                    clv_prob_diff = ?,
                    result = ?,
                    payout_returned = ?,
                    net_pnl = ?
                WHERE id = ?
                """,
                (close_nv, close_dec, clv_diff, result, payout_ret, net_pnl, int(bet["id"])),
            )
            graded_count += 1

    print(f"[Graded Bets] Updated {graded_count} settled recommendations.")

    # 3. Retrain current-season-only models per league once sample gates are met
    for league in ("NCAAM", "NCAAW"):
        try:
            metrics = train_current_season_models(league, season=season)
            print(f"[Trained {league} {season}] {metrics}")
        except ValueError as exc:
            print(f"[Train {league} {season}] {exc}")


if __name__ == "__main__":
    run_morning_pipeline()