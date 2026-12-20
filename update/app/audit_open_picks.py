import sqlite3

DB_PATH = r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
with sqlite3.connect(DB_PATH) as conn:
    rows = conn.execute(
        """
        SELECT
            r.league,
            CASE WHEN r.bookmaker = 'sim_consensus' THEN 'sim_consensus' ELSE 'real_book' END AS src,
            CASE WHEN g.game_id IS NULL THEN 'missing_in_games' ELSE COALESCE(g.status, 'null_status') END AS g_status,
            COUNT(*) AS cnt,
            ROUND(SUM(r.recommended_stake), 2) AS stake,
            MIN(COALESCE(r.tipoff_utc, g.tipoff_utc)) AS min_tipoff,
            MAX(COALESCE(r.tipoff_utc, g.tipoff_utc)) AS max_tipoff
        FROM bet_recommendations r
        LEFT JOIN games g ON g.game_id = r.event_id
        WHERE r.result IS NULL OR TRIM(r.result) = ''
        GROUP BY r.league, src, g_status
        ORDER BY r.league, src, g_status
        """
    ).fetchall()

print("Open pick match & tipoff summary:")
for row in rows:
    print(" ", row)
