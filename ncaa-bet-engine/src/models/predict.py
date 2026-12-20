from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import sys
import types
import joblib
import numpy as np
import pandas as pd
from scipy.stats import norm, t as student_t

THIS_FILE = Path(__file__).resolve()
ENGINE_DIR = THIS_FILE.parents[2]
PROJECT_ROOT = THIS_FILE.parents[3]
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

from config.settings import BASE_DIR, MIN_TEAM_SEASON_GAMES, SEASON_WARMUP_WEEKS
from src.db import get_connection
from src.features.pregame_builder import build_matchup_dataset
from src.models.spread_evaluator import compute_spread_range, evaluate_spread_bet
from allocator import optimize_bankroll_allocation
from ev_clv import CandidateBet, compute_ev, compute_risk_score, remove_vig_two_way

MODELS_DIR = BASE_DIR / "models"


def _load_season_bundle(league: str, season: int) -> dict | None:
    path = MODELS_DIR / f"{league.lower()}_{int(season)}_artifacts.joblib"
    if not path.exists():
        return None
    return joblib.load(path)


def _latest_odds_for_league(league: str) -> pd.DataFrame:
    with get_connection() as conn:
        df = pd.read_sql_query(
            """
            SELECT *
            FROM odds_snapshots
            WHERE league = ?
            ORDER BY captured_at_utc ASC, id ASC
            """,
            conn,
            params=(league,),
        )
    if df.empty:
        return df
    return df.drop_duplicates(
        subset=["event_id", "bookmaker", "market", "outcome_name"],
        keep="last",
    )


def _cover_prob_from_margin(
    proj_home_margin: float,
    margin_sigma: float,
    home_line_point: float,
    side: str,
) -> float:
    sigma = max(float(margin_sigma), 12.0)
    if side == "home":
        z = (proj_home_margin - (-home_line_point)) / sigma
        return float(np.clip(student_t.cdf(z, df=8), 0.05, 0.95))
    z = (home_line_point - proj_home_margin) / sigma
    return float(np.clip(student_t.cdf(z, df=8), 0.05, 0.95))
    z = (home_line_point - proj_home_margin) / sigma
    return float(np.clip(norm.cdf(z), 0.01, 0.99))


def _prepare_filter_columns(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    if "min_team_prior_games" not in out.columns:
        home_candidates = [
            "home_prior_games",
            "home_games_played",
            "home_season_games",
            "prior_games_home",
            "home_n_games",
        ]
        away_candidates = [
            "away_prior_games",
            "away_games_played",
            "away_season_games",
            "prior_games_away",
            "away_n_games",
        ]
        h_col = next((c for c in home_candidates if c in out.columns), None)
        a_col = next((c for c in away_candidates if c in out.columns), None)
        if h_col and a_col:
            out["min_team_prior_games"] = np.minimum(
                pd.to_numeric(out[h_col], errors="coerce").fillna(0),
                pd.to_numeric(out[a_col], errors="coerce").fillna(0),
            )
        else:
            out["min_team_prior_games"] = float(MIN_TEAM_SEASON_GAMES)

    if "weeks_since_season_start" not in out.columns:
        date_col = next(
            (c for c in ("tipoff_utc", "game_date", "start_date", "date") if c in out.columns),
            None,
        )
        if date_col:
            dt = pd.to_datetime(out[date_col], errors="coerce", utc=True)
            valid_dt = dt.dropna()
            if not valid_dt.empty:
                season_start = valid_dt.min()
                out["weeks_since_season_start"] = (
                    (dt - season_start).dt.total_seconds() / (7.0 * 86400.0)
                ).fillna(float(SEASON_WARMUP_WEEKS))
            else:
                out["weeks_since_season_start"] = float(SEASON_WARMUP_WEEKS)
        else:
            out["weeks_since_season_start"] = float(SEASON_WARMUP_WEEKS)

    return out


def predict_scheduled_games(
    league: str,
    season: int = 2027,
    min_team_games: int = MIN_TEAM_SEASON_GAMES,
    min_warmup_weeks: float = SEASON_WARMUP_WEEKS,
) -> pd.DataFrame:
    league = league.upper()
    season = int(season)
    bundle = _load_season_bundle(league, season)
    if bundle is None:
        raise FileNotFoundError(
            f"No trained model artifact found for {league} season {season} in {MODELS_DIR}"
        )

    matchups = build_matchup_dataset(league=league, season=season, include_unplayed=True)
    if matchups.empty:
        return pd.DataFrame()

    matchups = _prepare_filter_columns(matchups)
    upcoming = matchups[
        (matchups["status"] != "final")
        & (matchups["min_team_prior_games"] >= min_team_games)
        & (matchups["weeks_since_season_start"] >= min_warmup_weeks)
    ].copy().reset_index(drop=True)

    if upcoming.empty:
        return pd.DataFrame()

    feature_cols = bundle["feature_cols"]
    for col in feature_cols:
        if col not in upcoming.columns:
            upcoming[col] = np.nan

    X_proc = bundle["prep"].transform(upcoming[feature_cols])
    margin_models = bundle["margin_models"]
    preds_stack = np.vstack([
        margin_models["hgb"].predict(X_proc),
        margin_models["rf"].predict(X_proc),
        margin_models["ridge"].predict(X_proc),
    ])
    proj_margins = np.mean(preds_stack, axis=0)
    margin_stds = np.std(preds_stack, axis=0)
    win_probs_home = bundle["win_model"].predict_proba(X_proc)[:, 1]

    val_mae = bundle.get("metrics", {}).get("val_margin_mae", 8.5)
    residual_sigma = max(float(val_mae) * 1.5, 12.0)

    upcoming["pred_home_margin"] = proj_margins.astype(float)
    upcoming["margin_ensemble_std"] = margin_stds.astype(float)
    upcoming["pred_home_win_prob"] = np.clip(win_probs_home, 0.01, 0.99).astype(float)
    upcoming["tentative_home_spread"] = (-upcoming["pred_home_margin"]).round(2)

    effective_sigmas = np.maximum(
        residual_sigma,
        np.hypot(residual_sigma, margin_stds.astype(float)),
    )
    upcoming["residual_std"] = np.round(effective_sigmas, 2)

    ranges = [
        compute_spread_range(float(m), float(s), z_score=1.0)
        for m, s in zip(upcoming["pred_home_margin"], upcoming["residual_std"])
    ]
    upcoming["spread_low"] = [r[0] for r in ranges]
    upcoming["spread_high"] = [r[1] for r in ranges]

    return upcoming


def generate_slate_recommendations(
    league: str,
    bankroll: float,
    season: int = 2027,
    min_team_games: int = MIN_TEAM_SEASON_GAMES,
    min_warmup_weeks: float = SEASON_WARMUP_WEEKS,
    save_to_db: bool = True,
) -> tuple[list[dict], list[CandidateBet]]:
    bundle = _load_season_bundle(league, season)
    if bundle is None:
        raise FileNotFoundError(
            f"No trained model artifact found for {league} season {season} in {MODELS_DIR}"
        )

    matchups = build_matchup_dataset(league=league, season=season, include_unplayed=True)
    if matchups.empty:
        return [], []

    matchups = _prepare_filter_columns(matchups)
    upcoming = matchups[
        (matchups["status"] != "final")
        & (matchups["min_team_prior_games"] >= min_team_games)
        & (matchups["weeks_since_season_start"] >= min_warmup_weeks)
    ].copy().reset_index(drop=True)

    if upcoming.empty:
        return [], []

    feature_cols = bundle["feature_cols"]
    for col in feature_cols:
        if col not in upcoming.columns:
            upcoming[col] = np.nan

    X_proc = bundle["prep"].transform(upcoming[feature_cols])
    margin_models = bundle["margin_models"]
    preds_stack = np.vstack([
        margin_models["hgb"].predict(X_proc),
        margin_models["rf"].predict(X_proc),
        margin_models["ridge"].predict(X_proc),
    ])
    proj_margins = np.mean(preds_stack, axis=0)
    margin_stds = np.std(preds_stack, axis=0)
    win_probs_home = bundle["win_model"].predict_proba(X_proc)[:, 1]

    val_mae = bundle.get("metrics", {}).get("val_margin_mae", 8.5)
    residual_sigma = max(float(val_mae) * 1.5, 12.0)

    odds_df = _latest_odds_for_league(league)
    if odds_df.empty:
        return [], []

    candidates: list[CandidateBet] = []
    spread_eval_by_key: dict[tuple[str, str, str, str], dict] = {}
    game_meta: dict[str, tuple[str, str, str]] = {}

    for idx, row in upcoming.iterrows():
        home_team = row["home_team"]
        away_team = row["away_team"]
        tipoff_utc = row["tipoff_utc"]
        proj_margin = float(proj_margins[idx])
        model_std = float(margin_stds[idx])
        p_home_win = float(np.clip(win_probs_home[idx], 0.01, 0.99))
        p_away_win = 1.0 - p_home_win
        tpa_vol = float(np.clip((row.get("avg_tpa_rate_ewm10", 0.36) - 0.25) / 0.20, 0.0, 1.0))

        effective_sigma = max(residual_sigma, float(np.hypot(residual_sigma, model_std)))
        spread_low, spread_high = compute_spread_range(
            pred_home_margin=proj_margin,
            residual_std=effective_sigma,
            z_score=1.0,
        )

        ev_odds = odds_df[
            (odds_df["home_team"] == home_team) & (odds_df["away_team"] == away_team)
        ]
        if ev_odds.empty:
            continue

        for _, grp in ev_odds.groupby(["event_id", "bookmaker", "market"]):
            event_id = str(grp["event_id"].iloc[0])
            bookmaker = str(grp["bookmaker"].iloc[0])
            market = str(grp["market"].iloc[0])
            game_meta[event_id] = (tipoff_utc, home_team, away_team)

            if market == "h2h":
                home_row = grp[grp["outcome_name"] == home_team]
                away_row = grp[grp["outcome_name"] == away_team]
                if home_row.empty or away_row.empty:
                    continue
                dec_h = float(home_row["decimal_odds"].iloc[0])
                dec_a = float(away_row["decimal_odds"].iloc[0])
                am_h = int(home_row["american_odds"].iloc[0])
                am_a = int(away_row["american_odds"].iloc[0])
                nv_h, nv_a = remove_vig_two_way(dec_h, dec_a)

                for sel, m_prob, nv_prob, am_o, dec_o in (
                    (home_team, p_home_win, nv_h, am_h, dec_h),
                    (away_team, p_away_win, nv_a, am_a, dec_a),
                ):
                    ev = compute_ev(m_prob, dec_o)
                    r_score = compute_risk_score(m_prob, nv_prob, dec_o, model_std, tpa_vol)
                    candidates.append(
                        CandidateBet(
                            event_id=event_id,
                            league=league,
                            market=market,
                            selection=sel,
                            point=None,
                            bookmaker=bookmaker,
                            model_prob=round(m_prob, 4),
                            novig_prob=round(nv_prob, 4),
                            american_odds=am_o,
                            decimal_odds=dec_o,
                            ev_per_dollar=ev,
                            risk_score=r_score,
                        )
                    )

            elif market == "spreads":
                home_row = grp[grp["outcome_name"] == home_team]
                away_row = grp[grp["outcome_name"] == away_team]
                if home_row.empty or away_row.empty:
                    continue
                dec_h = float(home_row["decimal_odds"].iloc[0])
                dec_a = float(away_row["decimal_odds"].iloc[0])
                am_h = int(home_row["american_odds"].iloc[0])
                am_a = int(away_row["american_odds"].iloc[0])
                pt_h = float(home_row["point"].iloc[0])
                pt_a = float(away_row["point"].iloc[0])
                nv_h, nv_a = remove_vig_two_way(dec_h, dec_a)

                p_home_cover = _cover_prob_from_margin(proj_margin, effective_sigma, pt_h, "home")
                p_away_cover = _cover_prob_from_margin(proj_margin, effective_sigma, pt_a, "away")

                eval_h = evaluate_spread_bet(
                    league=league,
                    season=season,
                    side="HOME",
                    pred_home_margin=proj_margin,
                    residual_std=effective_sigma,
                    market_spread_for_side=pt_h,
                    decimal_odds=dec_h,
                )
                eval_a = evaluate_spread_bet(
                    league=league,
                    season=season,
                    side="AWAY",
                    pred_home_margin=proj_margin,
                    residual_std=effective_sigma,
                    market_spread_for_side=pt_a,
                    decimal_odds=dec_a,
                )

                for sel, pt, m_prob, nv_prob, am_o, dec_o, sp_eval in (
                    (home_team, pt_h, p_home_cover, nv_h, am_h, dec_h, eval_h),
                    (away_team, pt_a, p_away_cover, nv_a, am_a, dec_a, eval_a),
                ):
                    verdict_penalty = (
                        0.0
                        if sp_eval.verdict == "GOOD"
                        else (0.05 if sp_eval.verdict == "WATCH" else 0.15)
                    )
                    ev = compute_ev(m_prob, dec_o)
                    r_score = float(
                        np.clip(
                            compute_risk_score(m_prob, nv_prob, dec_o, model_std, tpa_vol)
                            + verdict_penalty,
                            0.0,
                            1.0,
                        )
                    )
                    spread_eval_by_key[(event_id, bookmaker, market, sel)] = {
                        "tentative_home_spread": sp_eval.tentative_home_spread,
                        "spread_low": spread_low,
                        "spread_high": spread_high,
                        "spread_point_edge": sp_eval.point_edge,
                        "spread_verdict": sp_eval.verdict,
                    }
                    candidates.append(
                        CandidateBet(
                            event_id=event_id,
                            league=league,
                            market=market,
                            selection=sel,
                            point=pt,
                            bookmaker=bookmaker,
                            model_prob=round(m_prob, 4),
                            novig_prob=round(nv_prob, 4),
                            american_odds=am_o,
                            decimal_odds=dec_o,
                            ev_per_dollar=ev,
                            risk_score=r_score,
                        )
                    )

    # Guardrail 1: drop extreme spread-edge outliers while NCAAM calibration is being verified
    candidates = [
        c for c in candidates
        if not (c.market == "spreads" and abs(c.model_prob - c.novig_prob) > 0.20)
    ]

    # Guardrail 2: keep only the best-EV bookmaker per (event_id, market, selection)
    best_by_key: dict[tuple[str, str, str], CandidateBet] = {}
    for c in candidates:
        dedup_key = (c.event_id, c.market, c.selection)
        prev = best_by_key.get(dedup_key)
        if prev is None or c.ev_per_dollar > prev.ev_per_dollar:
            best_by_key[dedup_key] = c
    candidates = list(best_by_key.values())

    allocations = optimize_bankroll_allocation(candidates=candidates, bankroll=bankroll)
    for item in allocations:
        key = (
            str(item.get("event_id", "")),
            str(item.get("bookmaker", "")),
            str(item.get("market", "")),
            str(item.get("selection", "")),
        )
        if key in spread_eval_by_key:
            item.update(spread_eval_by_key[key])

    if save_to_db and allocations:
        now_iso = datetime.now(timezone.utc).isoformat()
        with get_connection() as conn:
            for item in allocations:
                tip_utc, h_tm, a_tm = game_meta.get(item["event_id"], ("", "", ""))
                conn.execute(
                    """
                    INSERT INTO bet_recommendations (
                        created_at_utc, event_id, league, tipoff_utc,
                        home_team, away_team, market, selection, point,
                        bookmaker, model_prob, novig_prob_at_bet,
                        american_odds_at_bet, decimal_odds_at_bet,
                        ev_per_dollar, risk_score, bankroll_input, recommended_stake
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        now_iso,
                        item["event_id"],
                        item["league"],
                        tip_utc,
                        h_tm,
                        a_tm,
                        item["market"],
                        item["selection"],
                        item["point"],
                        item["bookmaker"],
                        item["model_prob"],
                        item["novig_prob"],
                        item["american_odds"],
                        item["decimal_odds"],
                        item["ev_pct"] / 100.0,
                        item["risk_score"],
                        float(bankroll),
                        item["stake"],
                    ),
                )

    return allocations, candidates
