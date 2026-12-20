from pathlib import Path
import sqlite3
import pandas as pd

DB_PATH = Path(
    r"C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
)


def _grade_row(row: pd.Series) -> tuple[str | None, float, float]:
    stake = float(row.get("recommended_stake") or 0.0)
    dec_odds = float(row.get("decimal_odds_at_bet") or 0.0)
    home_score = row.get("home_score")
    away_score = row.get("away_score")
    status = str(row.get("status") or "").strip().lower()

    if pd.isna(home_score) or pd.isna(away_score) or status != "final":
        return (None, 0.0, 0.0)

    h_pts = float(home_score)
    a_pts = float(away_score)
    home_margin = h_pts - a_pts
    sel = str(row.get("selection") or "").strip()
    home_team = str(row.get("home_team") or "").strip()
    away_team = str(row.get("away_team") or "").strip()
    market = str(row.get("market") or "").strip().lower()

    if market == "h2h":
        if home_margin == 0:
            outcome = "push"
        elif sel == home_team:
            outcome = "win" if home_margin > 0 else "loss"
        elif sel == away_team:
            outcome = "win" if home_margin < 0 else "loss"
        else:
            return (None, 0.0, 0.0)
    elif market == "spreads":
        pt = row.get("point")
        if pd.isna(pt):
            return (None, 0.0, 0.0)
        line = float(pt)
        if sel == home_team:
            diff = home_margin + line
        elif sel == away_team:
            diff = (-home_margin) + line
        else:
            return (None, 0.0, 0.0)

        if abs(diff) < 1e-9:
            outcome = "push"
        elif diff > 0:
            outcome = "win"
        else:
            outcome = "loss"
    else:
        return (None, 0.0, 0.0)

    if outcome == "win":
        payout = round(stake * dec_odds, 4) if dec_odds > 0 else round(stake * 2.0, 4)
        pnl = round(payout - stake, 4)
    elif outcome == "push":
        payout = round(stake, 4)
        pnl = 0.0
    else:
        payout = 0.0
        pnl = round(-stake, 4)

    return (outcome, payout, pnl)


def _lookup_closing_clv(
    conn: sqlite3.Connection, row: pd.Series
) -> tuple[float | None, float | None, float | None]:
    market = str(row.get("market") or "").strip().lower()
    sel = str(row.get("selection") or "").strip()
    book = str(row.get("bookmaker") or "").strip()
    event_id = str(row.get("event_id") or "").strip()
    league = str(row.get("league") or "").strip()
    home_team = str(row.get("home_team") or "").strip()
    away_team = str(row.get("away_team") or "").strip()

    snaps = pd.read_sql_query(
        """
        SELECT bookmaker, outcome_name, decimal_odds, captured_at_utc, is_closing
        FROM odds_snapshots
        WHERE event_id = ? AND LOWER(market) = ?
        ORDER BY is_closing DESC, captured_at_utc DESC, id DESC
        """,
        conn,
        params=(event_id, market),
    )

    if snaps.empty:
        snaps = pd.read_sql_query(
            """
            SELECT bookmaker, outcome_name, decimal_odds, captured_at_utc, is_closing
            FROM odds_snapshots
            WHERE league = ? AND home_team = ? AND away_team = ? AND LOWER(market) = ?
            ORDER BY is_closing DESC, captured_at_utc DESC, id DESC
            """,
            conn,
            params=(league, home_team, away_team, market),
        )

    if snaps.empty:
        return (None, None, None)

    if book and book != "sim_consensus" and (snaps["bookmaker"] == book).any():
        snaps = snaps[snaps["bookmaker"] == book]

    latest_ts = snaps["captured_at_utc"].iloc[0]
    batch = snaps[snaps["captured_at_utc"] == latest_ts]

    sel_rows = batch[batch["outcome_name"] == sel]
    if sel_rows.empty:
        return (None, None, None)

    close_dec = float(sel_rows["decimal_odds"].iloc[0])
    if close_dec <= 1.0:
        return (None, None, None)

    opp_rows = batch[batch["outcome_name"] != sel]
    if not opp_rows.empty:
        opp_dec = float(opp_rows["decimal_odds"].iloc[0])
        if opp_dec > 1.0:
            p_sel = 1.0 / close_dec
            p_opp = 1.0 / opp_dec
            close_novig = p_sel / (p_sel + p_opp)
        else:
            close_novig = 1.0 / close_dec
    else:
        close_novig = 1.0 / close_dec

    bet_novig = row.get("novig_prob_at_bet")
    if pd.isna(bet_novig) or bet_novig is None:
        bet_dec = float(row.get("decimal_odds_at_bet") or 0.0)
        bet_novig = (1.0 / bet_dec) if bet_dec > 1.0 else None

    clv_diff = (
        round(float(close_novig) - float(bet_novig), 4)
        if bet_novig is not None
        else None
    )
    return (round(float(close_novig), 4), round(close_dec, 4), clv_diff)


def grade_stored_recommendations(db_path: Path = DB_PATH) -> pd.DataFrame:
    with sqlite3.connect(db_path) as conn:
        recs = pd.read_sql_query("SELECT * FROM bet_recommendations", conn)
        if recs.empty:
            print("No rows in bet_recommendations to grade.")
            return recs

        games = pd.read_sql_query(
            """
            SELECT game_id, league, season, tipoff_utc, home_team, away_team,
                   home_score, away_score, status
            FROM games
            WHERE LOWER(COALESCE(status, '')) = 'final'
              AND home_score IS NOT NULL
              AND away_score IS NOT NULL
            ORDER BY season DESC, tipoff_utc DESC
            """,
            conn,
        )

        games_by_id = games.drop_duplicates(subset=["game_id"], keep="first")
        merged = recs.merge(
            games_by_id[["game_id", "home_score", "away_score", "status"]].rename(
                columns={"game_id": "matched_game_id"}
            ),
            left_on="event_id",
            right_on="matched_game_id",
            how="left",
        )

        missing_mask = merged["matched_game_id"].isna()
        if missing_mask.any():
            games_by_teams = games.drop_duplicates(
                subset=["league", "home_team", "away_team"], keep="first"
            )
            fallback = merged.loc[missing_mask, ["league", "home_team", "away_team"]].merge(
                games_by_teams[["league", "home_team", "away_team", "home_score", "away_score", "status"]],
                on=["league", "home_team", "away_team"],
                how="left",
            )
            merged.loc[missing_mask, "home_score"] = fallback["home_score"].to_numpy()
            merged.loc[missing_mask, "away_score"] = fallback["away_score"].to_numpy()
            merged.loc[missing_mask, "status"] = fallback["status"].to_numpy()

        graded_vals = merged.apply(_grade_row, axis=1)
        merged["result"] = [g[0] for g in graded_vals]
        merged["payout_returned"] = [g[1] for g in graded_vals]
        merged["net_pnl"] = [g[2] for g in graded_vals]

        clv_vals = [_lookup_closing_clv(conn, r) for _, r in merged.iterrows()]
        merged["closing_novig_prob"] = [c[0] for c in clv_vals]
        merged["closing_decimal_odds"] = [c[1] for c in clv_vals]
        merged["clv_prob_diff"] = [c[2] for c in clv_vals]

        for _, r in merged.iterrows():
            res_val = None if pd.isna(r["result"]) else str(r["result"])
            conn.execute(
                """
                UPDATE bet_recommendations
                SET result = ?, payout_returned = ?, net_pnl = ?,
                    closing_novig_prob = ?, closing_decimal_odds = ?, clv_prob_diff = ?
                WHERE id = ?
                """,
                (
                    res_val,
                    float(r["payout_returned"]),
                    float(r["net_pnl"]),
                    None if pd.isna(r["closing_novig_prob"]) else float(r["closing_novig_prob"]),
                    None if pd.isna(r["closing_decimal_odds"]) else float(r["closing_decimal_odds"]),
                    None if pd.isna(r["clv_prob_diff"]) else float(r["clv_prob_diff"]),
                    int(r["id"]),
                ),
            )
        conn.commit()

    settled = merged[merged["result"].isin(["win", "loss", "push"])]
    print(f"Total recommendations: {len(merged)} | Settled: {len(settled)}")
    if not settled.empty:
        summary = settled.groupby("league").agg(
            bets=("id", "count"),
            wins=("result", lambda s: (s == "win").sum()),
            losses=("result", lambda s: (s == "loss").sum()),
            pushes=("result", lambda s: (s == "push").sum()),
            staked=("recommended_stake", "sum"),
            net_pnl=("net_pnl", "sum"),
            clv_filled=("clv_prob_diff", lambda s: s.notna().sum()),
            avg_clv=("clv_prob_diff", "mean"),
        )
        summary["hit_rate"] = (
            summary["wins"] / (summary["wins"] + summary["losses"]).replace(0, pd.NA)
        ).round(4)
        print(summary.to_string())
        print("Total Net P&L ($):", round(float(settled["net_pnl"].sum()), 2))
        if "clv_is_legacy_novig" in settled.columns:
            clean_clv = settled[settled["clv_is_legacy_novig"].fillna(0).astype(int) == 0]
            clean_series = clean_clv["clv_prob_diff"].dropna()
            clean_avg = round(float(clean_series.mean()), 4) if not clean_series.empty else None
            print(f"Clean CLV (non-legacy) avg: {clean_avg} (n={len(clean_series)})")


    return merged


if __name__ == "__main__":
    grade_stored_recommendations()
