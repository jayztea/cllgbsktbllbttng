import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "ncaab_betting.db"
ODDS_API_KEY = os.getenv("ODDS_API_KEY", "")

SPORTS = {
    "NCAAM": "basketball_ncaab",
    "NCAAW": "basketball_wncaab",
}

# Season isolation & sample-size gates (current season only, zero cross-season training)
MIN_TEAM_SEASON_GAMES = 6        # Minimum prior games played in current season per team (~3 weeks)
MIN_SEASON_TRAIN_GAMES = 150     # Minimum completed season games before fitting current-season model
SEASON_WARMUP_WEEKS = 3          # Weeks from season start before betting is permitted

# Portfolio & Risk Defaults
DEFAULT_KELLY_FRACTION = 0.25    # Quarter-Kelly for drawdown protection
MIN_EV_THRESHOLD = 0.02          # Minimum +2% expected value per dollar
MAX_SINGLE_BET_PCT = 0.20        # Cap any single bet at 20% of user's input bankroll
MAX_RISK_SCORE = 75.0            # Filter out extreme variance / stale-line traps