from pathlib import Path
import sqlite3

grader_path = Path(r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\update\app\grade_recommendations.py")
print("=== grade_recommendations.py ===")
print(grader_path.read_text(encoding="utf-8"))

db_path = r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
with sqlite3.connect(db_path) as conn:
    game_cols = [r[1] for r in conn.execute("PRAGMA table_info(games)").fetchall()]
    rec_cols = [r[1] for r in conn.execute("PRAGMA table_info(bet_recommendations)").fetchall()]
    sample_recs = conn.execute(
        """
        SELECT id, league, event_id, home_team, away_team, selection, point, bookmaker, recommended_stake
        FROM bet_recommendations
        LIMIT 8
        """
    ).fetchall()

print("\ngames columns:", game_cols)
print("bet_recommendations columns:", rec_cols)
print("\nSample bet_recommendations:")
for row in sample_recs:
    print(" ", row)
