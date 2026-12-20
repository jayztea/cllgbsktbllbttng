import sqlite3

DB_PATH = r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
with sqlite3.connect(DB_PATH) as conn:
    odds_counts = conn.execute(
        """
        SELECT league, COUNT(*), COUNT(DISTINCT bookmaker)
        FROM odds_snapshots
        GROUP BY league
        ORDER BY league
        """
    ).fetchall()

    rec_split = conn.execute(
        """
        SELECT
            league,
            CASE WHEN bookmaker = 'sim_consensus' THEN 'sim_consensus' ELSE 'real_book' END AS line_source,
            COUNT(*) AS picks,
            ROUND(SUM(recommended_stake), 2) AS total_stake,
            ROUND(SUM(CASE WHEN result IS NULL OR TRIM(result) = '' THEN recommended_stake ELSE 0.0 END), 2) AS open_stake,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'win' THEN 1 ELSE 0 END) AS wins,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'loss' THEN 1 ELSE 0 END) AS losses,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'push' THEN 1 ELSE 0 END) AS pushes,
            ROUND(COALESCE(SUM(net_pnl), 0.0), 2) AS net_pnl
        FROM bet_recommendations
        GROUP BY league, line_source
        ORDER BY league, line_source
        """
    ).fetchall()

    source_totals = conn.execute(
        """
        SELECT
            CASE WHEN bookmaker = 'sim_consensus' THEN 'sim_consensus' ELSE 'real_book' END AS line_source,
            COUNT(*) AS picks,
            ROUND(SUM(recommended_stake), 2) AS total_stake,
            ROUND(SUM(CASE WHEN result IS NULL OR TRIM(result) = '' THEN recommended_stake ELSE 0.0 END), 2) AS open_stake,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'win' THEN 1 ELSE 0 END) AS wins,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'loss' THEN 1 ELSE 0 END) AS losses,
            SUM(CASE WHEN LOWER(COALESCE(result, '')) = 'push' THEN 1 ELSE 0 END) AS pushes,
            ROUND(COALESCE(SUM(net_pnl), 0.0), 2) AS net_pnl
        FROM bet_recommendations
        GROUP BY line_source
        ORDER BY line_source
        """
    ).fetchall()

print("Live odds_snapshots by league (rows, distinct_books):", odds_counts)
print("Recommendations by league & source (league, src, picks, total_stake, open_stake, W, L, P, net_pnl):")
for row in rec_split:
    print(" ", row)
print("Subtotals by source (src, picks, total_stake, open_stake, W, L, P, net_pnl):")
for row in source_totals:
    print(" ", row)
