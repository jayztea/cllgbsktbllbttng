import sys
from pathlib import Path

ENGINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ENGINE_DIR.parent

for p in (str(ENGINE_DIR), str(PROJECT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from src.db import get_connection
from weights.src.ingest.stats_client import fetch_and_store_boxscore, fetch_scoreboard_date

n_m = fetch_scoreboard_date("NCAAM", "20261214")
n_w = fetch_scoreboard_date("NCAAW", "20261214")
print(f"Games upserted -> NCAAM: {n_m}, NCAAW: {n_w}")

with get_connection() as conn:
    rows = conn.execute(
        "SELECT game_id, league FROM games WHERE status = 'final' LIMIT 2"
    ).fetchall()

boxes = sum(1 for r in rows if fetch_and_store_boxscore(r["league"], str(r["game_id"])))
print(f"Sample boxscores saved: {boxes}")