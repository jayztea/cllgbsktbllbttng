import sqlite3

DB_PATH = r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
with sqlite3.connect(DB_PATH) as conn:
    settled = conn.execute(
        """
        SELECT
            r.id,
            r.league,
            r.bookmaker,
            r.market,
            r.selection,
            r.point,
            r.decimal_odds_at_bet,
            r.recommended_stake,
            g.status,
            g.home_team,
            g.away_team,
            g.home_score,
            g.away_score,
            r.result,
            r.payout_returned,
            r.net_pnl
        FROM bet_recommendations r
        LEFT JOIN games g ON g.game_id = r.event_id
        WHERE r.result IS NOT NULL AND TRIM(r.result) != ''
        ORDER BY r.id DESC
        LIMIT 10
        """
    ).fetchall()

print(f"\nRecent settled picks (showing up to 10): {len(settled)}")
for row in settled:
    print(" ", row)
