from datetime import datetime, timezone
from pathlib import Path
import sys
import requests

THIS_FILE = Path(__file__).resolve()
PROJECT_ROOT = THIS_FILE.parents[3]
ENGINE_DIR = PROJECT_ROOT / "ncaa-bet-engine"

for p in (str(ENGINE_DIR), str(PROJECT_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from config.settings import ODDS_API_KEY, SPORTS
from src.db import get_connection

BASE_URL = "https://api.the-odds-api.com/v4/sports"


def american_to_decimal(american: int | float) -> float:
    am = float(american)
    if am > 0:
        return round(1.0 + (am / 100.0), 6)
    return round(1.0 + (100.0 / abs(am)), 6)


def fetch_and_store_odds(
    league: str,
    regions: str = "us",
    markets: str = "h2h,spreads",
    is_closing: int = 0,
) -> int:
    """
    Fetches live odds from The Odds API for NCAAM ('basketball_ncaab') or
    NCAAW ('basketball_wncaab') and inserts rows into `odds_snapshots`.
    """
    if not ODDS_API_KEY:
        raise RuntimeError(
            "ODDS_API_KEY is not set. Add ODDS_API_KEY=your_key to ncaa-bet-engine/.env"
        )

    sport_key = SPORTS[league.upper()]
    url = f"{BASE_URL}/{sport_key}/odds"
    params = {
        "apiKey": ODDS_API_KEY,
        "regions": regions,
        "markets": markets,
        "oddsFormat": "american",
    }

    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    events = resp.json()

    captured_at = datetime.now(timezone.utc).isoformat()
    inserted = 0

    with get_connection() as conn:
        for ev in events:
            event_id = str(ev["id"])
            commence_time = ev.get("commence_time", "")
            home_team = ev.get("home_team", "")
            away_team = ev.get("away_team", "")

            for book in ev.get("bookmakers", []):
                book_key = book.get("key", "")
                for mkt in book.get("markets", []):
                    mkt_key = mkt.get("key", "")
                    if mkt_key not in ("h2h", "spreads"):
                        continue
                    for outcome in mkt.get("outcomes", []):
                        name = outcome.get("name", "")
                        price = int(outcome["price"])
                        point = outcome.get("point")
                        dec = american_to_decimal(price)

                        conn.execute(
                            """
                            INSERT INTO odds_snapshots (
                                captured_at_utc, event_id, league, tipoff_utc,
                                home_team, away_team, bookmaker, market,
                                outcome_name, point, american_odds, decimal_odds, is_closing
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                captured_at,
                                event_id,
                                league.upper(),
                                commence_time,
                                home_team,
                                away_team,
                                book_key,
                                mkt_key,
                                name,
                                point,
                                price,
                                dec,
                                int(is_closing),
                            ),
                        )
                        inserted += 1

    return inserted