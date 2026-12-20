import argparse
from datetime import datetime, timedelta
from pathlib import Path
import sys
import time

THIS_FILE = Path(__file__).resolve()
ENGINE_DIR = THIS_FILE.parents[2]
PROJECT_ROOT = THIS_FILE.parents[3]

for p in (str(ENGINE_DIR), str(PROJECT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.db import get_connection, init_db
from weights.src.ingest.stats_client import fetch_and_store_boxscore, fetch_scoreboard_date


def backfill_dates(start_yyyymmdd: str, end_yyyymmdd: str, sleep_sec: float = 0.15) -> None:
    init_db()
    start_dt = datetime.strptime(start_yyyymmdd, "%Y%m%d")
    end_dt = datetime.strptime(end_yyyymmdd, "%Y%m%d")

    cur = start_dt
    while cur <= end_dt:
        day_str = cur.strftime("%Y%m%d")
        for league in ("NCAAM", "NCAAW"):
            n_games = fetch_scoreboard_date(league, day_str)
            print(f"[{day_str} {league}] Scoreboard games upserted: {n_games}")

        with get_connection() as conn:
            pending = conn.execute(
                """
                SELECT g.game_id, g.league
                FROM games g
                LEFT JOIN team_game_stats s ON g.game_id = s.game_id
                WHERE g.status = 'final' AND s.game_id IS NULL
                """
            ).fetchall()

        fetched_box = 0
        for row in pending:
            try:
                if fetch_and_store_boxscore(row["league"], str(row["game_id"])):
                    fetched_box += 1
                if sleep_sec > 0:
                    time.sleep(sleep_sec)
            except Exception as exc:
                print(f"  [Skip boxscore {row['league']} {row['game_id']}]: {exc}")

        print(f"[{day_str}] Box scores stored: {fetched_box}")
        cur += timedelta(days=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backfill historical NCAAM/NCAAW scores & box scores.")
    parser.add_argument("--start", required=True, help="Start date YYYYMMDD (e.g., 20261103)")
    parser.add_argument("--end", required=True, help="End date YYYYMMDD (e.g., 20261214)")
    parser.add_argument("--sleep", type=float, default=0.15, help="Delay in seconds between ESPN boxscore requests")
    args = parser.parse_args()
    backfill_dates(args.start, args.end, sleep_sec=args.sleep)