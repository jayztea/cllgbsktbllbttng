import sqlite3
from config.settings import DB_PATH


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS games (
            game_id TEXT PRIMARY KEY,
            league TEXT NOT NULL,              -- 'NCAAM' or 'NCAAW'
            season INTEGER NOT NULL,
            tipoff_utc TEXT NOT NULL,
            home_team TEXT NOT NULL,
            away_team TEXT NOT NULL,
            neutral_site INTEGER DEFAULT 0,
            home_score INTEGER,
            away_score INTEGER,
            status TEXT DEFAULT 'scheduled'    -- 'scheduled', 'final'
        );

        CREATE TABLE IF NOT EXISTS team_game_stats (
            game_id TEXT NOT NULL,
            team TEXT NOT NULL,
            opponent TEXT NOT NULL,
            league TEXT NOT NULL,
            tipoff_utc TEXT NOT NULL,
            is_home INTEGER NOT NULL,
            points_for INTEGER,
            points_against INTEGER,
            fga INTEGER,
            fgm INTEGER,
            tpa INTEGER,
            tpm INTEGER,
            fta INTEGER,
            ftm INTEGER,
            oreb INTEGER,
            dreb INTEGER,
            turnovers INTEGER,
            possessions REAL,
            off_eff REAL,
            def_eff REAL,
            efg_pct REAL,
            tov_rate REAL,
            orb_rate REAL,
            ftr REAL,
            PRIMARY KEY (game_id, team)
        );

        CREATE TABLE IF NOT EXISTS odds_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL,
            league TEXT NOT NULL,
            tipoff_utc TEXT NOT NULL,
            home_team TEXT NOT NULL,
            away_team TEXT NOT NULL,
            bookmaker TEXT NOT NULL,
            market TEXT NOT NULL,              -- 'h2h', 'spreads', 'totals'
            outcome_name TEXT NOT NULL,
            point REAL,                        -- NULL for h2h
            american_odds INTEGER NOT NULL,
            decimal_odds REAL NOT NULL,
            captured_at_utc TEXT NOT NULL,
            is_closing INTEGER DEFAULT 0       -- 1 for final snapshot near tipoff
        );

        CREATE TABLE IF NOT EXISTS bet_recommendations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at_utc TEXT NOT NULL,
            event_id TEXT NOT NULL,
            league TEXT NOT NULL,
            tipoff_utc TEXT NOT NULL,
            home_team TEXT NOT NULL,
            away_team TEXT NOT NULL,
            market TEXT NOT NULL,
            selection TEXT NOT NULL,
            point REAL,
            bookmaker TEXT NOT NULL,
            model_prob REAL NOT NULL,
            novig_prob_at_bet REAL NOT NULL,
            american_odds_at_bet INTEGER NOT NULL,
            decimal_odds_at_bet REAL NOT NULL,
            ev_per_dollar REAL NOT NULL,
            risk_score REAL NOT NULL,
            bankroll_input REAL NOT NULL,
            recommended_stake REAL NOT NULL,
            closing_novig_prob REAL,
            closing_decimal_odds REAL,
            clv_prob_diff REAL,
            result TEXT,                       -- 'win', 'loss', 'push'
            payout_returned REAL,              -- stake * decimal_odds on win, stake on push, 0 on loss
            net_pnl REAL                       -- payout_returned - stake
        );
        """)


if __name__ == "__main__":
    init_db()
    print(f"Database initialized at {DB_PATH}")