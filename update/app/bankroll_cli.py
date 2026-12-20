import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import re
import sys
import types
import numpy as np
import pandas as pd

THIS_FILE = Path(__file__).resolve()
PROJECT_ROOT = THIS_FILE.parents[2]
ENGINE_DIR = PROJECT_ROOT / "ncaa-bet-engine"
SPREAD_PROJ_DIR = PROJECT_ROOT / "spread_total_projections"


def _find_repo_file(filename: str) -> Path | None:
    preferred = [
        SPREAD_PROJ_DIR / "src" / "portfolio" / filename,
        SPREAD_PROJ_DIR / "portfolio" / filename,
    ]
    for p in preferred:
        if p.exists():
            return p
    if PROJECT_ROOT.exists():
        for match in PROJECT_ROOT.rglob(filename):
            if ".venv" not in match.parts and "__pycache__" not in match.parts:
                return match
    return None


def _ensure_portfolio_modules() -> None:
    for p in (ENGINE_DIR, PROJECT_ROOT, SPREAD_PROJ_DIR):
        if p.exists() and str(p) not in sys.path:
            sys.path.insert(0, str(p))

    alloc_file = _find_repo_file("allocator.py")
    ev_file = _find_repo_file("ev_clv.py")

    if alloc_file and str(alloc_file.parent) not in sys.path:
        sys.path.insert(0, str(alloc_file.parent))
    if ev_file and str(ev_file.parent) not in sys.path:
        sys.path.insert(0, str(ev_file.parent))

    if ev_file and "src.portfolio.ev_clv" not in sys.modules:
        if "src.portfolio" not in sys.modules:
            pkg = types.ModuleType("src.portfolio")
            pkg.__path__ = [str(ev_file.parent)]
            sys.modules["src.portfolio"] = pkg
        spec = importlib.util.spec_from_file_location("src.portfolio.ev_clv", str(ev_file))
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            sys.modules["src.portfolio.ev_clv"] = mod
            sys.modules["ev_clv"] = mod
            spec.loader.exec_module(mod)


_ensure_portfolio_modules()

from src.db import get_connection
from src.models.predict import predict_scheduled_games
from src.models.spread_evaluator import evaluate_spread_bet


def _norm_team(name: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", str(name).lower())
    s = re.sub(r"\bstate\b", "st", s)
    return " ".join(s.split())


def _latest_spread_lines(league: str) -> pd.DataFrame:
    try:
        with get_connection() as conn:
            df = pd.read_sql_query(
                """
                SELECT o.*
                FROM odds_snapshots o
                INNER JOIN (
                    SELECT event_id, bookmaker, market, outcome_name, MAX(captured_at_utc) AS max_ts
                    FROM odds_snapshots
                    WHERE league = ? AND market = 'spreads' AND is_closing = 0
                    GROUP BY event_id, bookmaker, market, outcome_name
                ) latest
                  ON o.event_id = latest.event_id
                 AND o.bookmaker = latest.bookmaker
                 AND o.market = latest.market
                 AND o.outcome_name = latest.outcome_name
                 AND o.captured_at_utc = latest.max_ts
                WHERE o.league = ? AND o.market = 'spreads'
                """,
                conn,
                params=(league.upper(), league.upper()),
            )
    except Exception:
        return pd.DataFrame()

    if not df.empty:
        df["home_norm"] = df["home_team"].apply(_norm_team)
        df["away_norm"] = df["away_team"].apply(_norm_team)
        df["out_norm"] = df["outcome_name"].apply(_norm_team)
    return df


def _simulated_lines_for_row(row: dict) -> list[dict]:
    """
    Deterministic fallback spread lines when no Odds API key or live odds_snapshots
    exist, anchored near the model's tentative home spread so every scheduled
    game can be evaluated end-to-end.
    """
    gid = str(row.get("game_id", f"{row.get('home_team')}_{row.get('away_team')}"))
    digest = hashlib.sha256(gid.encode("utf-8")).digest()
    step = (digest[0] % 15) - 7
    offset = step * 0.5

    tentative_home_spread = -float(row["pred_home_margin"])
    raw_home_line = tentative_home_spread + offset
    home_line = round(raw_home_line * 2.0) / 2.0
    if abs(home_line) < 0.5:
        home_line = -1.5 if float(row["pred_home_margin"]) >= 0 else 1.5
    away_line = -home_line

    dec_odds = round(1.0 + (100.0 / 110.0), 4)

    return [
        {
            "bookmaker": "sim_consensus",
            "side": "HOME",
            "team_norm": _norm_team(row["home_team"]),
            "team_label": row["home_team"],
            "point": home_line,
            "decimal_odds": dec_odds,
        },
        {
            "bookmaker": "sim_consensus",
            "side": "AWAY",
            "team_norm": _norm_team(row["away_team"]),
            "team_label": row["away_team"],
            "point": away_line,
            "decimal_odds": dec_odds,
        },
    ]


def _maybe_refresh_odds(leagues: list[str], refresh_odds: bool) -> bool:
    if not refresh_odds:
        return False
    api_key = os.getenv("ODDS_API_KEY", "").strip()
    if not api_key:
        print("[ODDS] No ODDS_API_KEY found in environment; using simulated spread lines.")
        return False
    try:
        from weights.src.ingest.odds_client import fetch_and_store_odds

        for lg in leagues:
            count = fetch_and_store_odds(lg, markets="h2h,spreads", is_closing=0)
            print(f"[{lg}] Stored {count} live odds rows.")
        return True
    except Exception as exc:
        print(f"[ODDS] Live fetch skipped ({exc}); using simulated spread lines.")
        return False


def allocate_bankroll(
    bankroll: float,
    season: int = 2027,
    league: str = "ALL",
    refresh_odds: bool = False,
    force_sim: bool = False,
    kelly_fraction: float = 0.25,
    max_bet_pct: float = 0.05,
    max_total_exposure: float = 0.25,
) -> pd.DataFrame:
    leagues = ["NCAAM", "NCAAW"] if league.upper() == "ALL" else [league.upper()]
    _maybe_refresh_odds(leagues, refresh_odds=refresh_odds and not force_sim)

    candidates: list[dict] = []

    for lg in leagues:
        preds = predict_scheduled_games(league=lg, season=season)
        if preds.empty:
            print(f"[{lg}] No post-warmup scheduled games found for season {season}.")
            continue

        odds_df = pd.DataFrame() if force_sim else _latest_spread_lines(lg)
        using_sim = odds_df.empty
        if using_sim:
            print(f"[{lg}] Using simulated spread lines for {len(preds)} upcoming matchup(s).")

        for row in preds.to_dict(orient="records"):
            pred_margin = float(row["pred_home_margin"])
            res_std = float(row["residual_std"])
            matchup_str = f"{row['away_team']} @ {row['home_team']}"

            if using_sim:
                line_entries = _simulated_lines_for_row(row)
            else:
                h_norm = _norm_team(row["home_team"])
                a_norm = _norm_team(row["away_team"])
                game_odds = odds_df[
                    (odds_df["home_norm"] == h_norm) & (odds_df["away_norm"] == a_norm)
                ]
                if game_odds.empty:
                    line_entries = _simulated_lines_for_row(row)
                else:
                    line_entries = []
                    for side, team_norm, team_label in [
                        ("HOME", h_norm, row["home_team"]),
                        ("AWAY", a_norm, row["away_team"]),
                    ]:
                        side_lines = game_odds[
                            (odds_df["out_norm"] == team_norm) & game_odds["point"].notna()
                        ]
                        if side_lines.empty:
                            continue
                        best = side_lines.sort_values(
                            ["point", "decimal_odds"], ascending=[False, False]
                        ).iloc[0]
                        line_entries.append(
                            {
                                "bookmaker": best["bookmaker"],
                                "side": side,
                                "team_norm": team_norm,
                                "team_label": team_label,
                                "point": float(best["point"]),
                                "decimal_odds": float(best["decimal_odds"]),
                            }
                        )

            for entry in line_entries:
                side = entry["side"]
                dec_odds = float(entry["decimal_odds"])
                mkt_spread = float(entry["point"])

                ev_res = evaluate_spread_bet(
                    league=lg,
                    season=season,
                    side=side,
                    pred_home_margin=pred_margin,
                    residual_std=res_std,
                    market_spread_for_side=mkt_spread,
                    decimal_odds=dec_odds,
                )

                b = max(dec_odds - 1.0, 1e-6)
                p = ev_res.cover_prob
                q = 1.0 - p
                raw_kelly = max((b * p - q) / b, 0.0)
                alloc_pct = (
                    min(raw_kelly * kelly_fraction, max_bet_pct)
                    if ev_res.verdict == "GOOD"
                    else 0.0
                )

                candidates.append(
                    {
                        "league": lg,
                        "tipoff_utc": row.get("tipoff_utc", ""),
                        "matchup": matchup_str,
                        "pick_side": side,
                        "pick_team": entry["team_label"],
                        "book": entry["bookmaker"],
                        "market_spread": ev_res.market_spread_for_side,
                        "tentative_home_spread": ev_res.tentative_home_spread,
                        "spread_range": f"[{ev_res.spread_low:+.1f}, {ev_res.spread_high:+.1f}]",
                        "point_edge": ev_res.point_edge,
                        "cover_prob": ev_res.cover_prob,
                        "ev": ev_res.expected_value,
                        "verdict": ev_res.verdict,
                        "alloc_pct": alloc_pct,
                    }
                )

    if not candidates:
        return pd.DataFrame()

    verdict_order = {"GOOD": 0, "WATCH": 1, "BAD": 2}
    out_df = pd.DataFrame(candidates)
    out_df["_v_rank"] = out_df["verdict"].map(verdict_order).fillna(9)
    out_df = out_df.sort_values(
        ["_v_rank", "ev", "point_edge"], ascending=[True, False, False]
    ).drop(columns=["_v_rank"])

    total_pct = float(out_df["alloc_pct"].sum())
    if total_pct > max_total_exposure and total_pct > 0:
        out_df["alloc_pct"] = out_df["alloc_pct"] * (max_total_exposure / total_pct)

    out_df["stake_usd"] = np.round(out_df["alloc_pct"] * float(bankroll), 2)
    return out_df.reset_index(drop=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="NCAA Spread & Bankroll CLI")
    parser.add_argument("--bankroll", type=float, required=True, help="Total bankroll in USD")
    parser.add_argument("--season", type=int, default=2027, help="Season year (default: 2027)")
    parser.add_argument("--league", type=str, default="ALL", choices=["ALL", "NCAAM", "NCAAW"])
    parser.add_argument("--refresh-odds", action="store_true", help="Fetch fresh odds if API key is set")
    parser.add_argument("--sim-spreads", action="store_true", help="Force simulated spreads even if DB odds exist")
    args = parser.parse_args()

    df = allocate_bankroll(
        bankroll=args.bankroll,
        season=args.season,
        league=args.league,
        refresh_odds=args.refresh_odds,
        force_sim=args.sim_spreads,
    )

    if df.empty:
        print("No matched spread evaluations available.")
        return

    cols = [
        "league",
        "matchup",
        "pick_team",
        "book",
        "market_spread",
        "tentative_home_spread",
        "spread_range",
        "point_edge",
        "cover_prob",
        "ev",
        "verdict",
        "stake_usd",
    ]
    print(df[cols].to_string(index=False))
    print(f"\nTotal Recommended Stake: ${df['stake_usd'].sum():.2f} / ${args.bankroll:.2f}")


if __name__ == "__main__":
    main()