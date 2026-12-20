import argparse
from pathlib import Path
import sys
import pandas as pd

THIS_FILE = Path(__file__).resolve()
ENGINE_DIR = THIS_FILE.parents[2]
PROJECT_ROOT = THIS_FILE.parents[3]
INGEST_DIR = PROJECT_ROOT / "weights" / "src" / "ingest"

for p in (str(ENGINE_DIR), str(PROJECT_ROOT), str(INGEST_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from db import init_db
from odds_client import fetch_and_store_odds
from src.models.predict import generate_slate_recommendations


def run_slate_pipeline(bankroll: float) -> list[dict]:
    init_db()
    all_allocations: list[dict] = []

    for league in ("NCAAM", "NCAAW"):
        try:
            inserted = fetch_and_store_odds(league)
            print(f"[{league}] Inserted {inserted} odds rows.")
        except Exception as exc:
            print(f"[{league}] Odds fetch warning: {exc}")

        try:
            allocs, _ = generate_slate_recommendations(
                league=league,
                bankroll=bankroll,
                save_to_db=True,
            )
            all_allocations.extend(allocs)
        except FileNotFoundError as exc:
            print(f"[{league}] {exc}")

    if all_allocations:
        df_out = pd.DataFrame(all_allocations)
        total_staked = round(float(df_out["stake"].sum()), 2)
        total_exp_profit = round(float(df_out["expected_profit"].sum()), 2)
        print(f"\nBankroll Input: ${bankroll:.2f} | Total Staked: ${total_staked:.2f} | Expected Profit: +${total_exp_profit:.2f}")
        print(
            df_out[[
                "league", "market", "selection", "point", "bookmaker",
                "american_odds", "ev_pct", "risk_score", "stake", "potential_total_payout"
            ]].to_string(index=False)
        )
    else:
        print(f"\nNo +EV bets met your thresholds for bankroll ${bankroll:.2f}.")

    return all_allocations


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run NCAAM/NCAAW slate predictions and bankroll allocation.")
    parser.add_argument("--bankroll", type=float, required=True, help="Amount in dollars you want to bet today (e.g., 100)")
    args = parser.parse_args()
    run_slate_pipeline(bankroll=args.bankroll)