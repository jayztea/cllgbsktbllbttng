import joblib
import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import (
    HistGradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.metrics import log_loss, mean_absolute_error, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from config.settings import BASE_DIR
from src.features.pregame_builder import build_matchup_dataset

MODELS_DIR = BASE_DIR / "models"
MODELS_DIR.mkdir(exist_ok=True)

NON_FEATURE_COLS = {
    "game_id", "league", "season", "tipoff_utc", "tipoff_dt",
    "home_team", "away_team", "home_score", "away_score",
    "status", "home_margin", "home_win",
}


def get_feature_columns(df: pd.DataFrame) -> list[str]:
    numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
    return [c for c in numeric_cols if c not in NON_FEATURE_COLS]


def train_season_models(
    league: str,
    season: int,
    val_fraction: float = 0.2,
    min_season_rows: int = 50,
    fallback_prior_seasons: bool = True,
) -> dict:
    """
    Trains margin ensemble and calibrated win model for a specific `league` and `season`.
    Features are always computed strictly within each season.
    If `season` has fewer than `min_season_rows` completed games and
    `fallback_prior_seasons=True`, fits on completed seasons strictly < `season`
    (still using season-isolated features) so early-season slates remain modelable.
    """
    full_df = build_matchup_dataset(league=league, season=None, include_unplayed=False)
    full_df = full_df.dropna(subset=["home_margin", "home_win"]).sort_values(
        ["season", "tipoff_dt"]
    ).reset_index(drop=True)

    target_season_df = full_df[full_df["season"] == int(season)].copy()

    if len(target_season_df) >= min_season_rows:
        train_source = "current_season_isolated"
        df = target_season_df.reset_index(drop=True)
    elif fallback_prior_seasons:
        prior_df = full_df[full_df["season"] < int(season)].copy()
        if len(prior_df) < min_season_rows:
            raise ValueError(
                f"Insufficient completed games for {league} season {season} "
                f"({len(target_season_df)} rows) and prior seasons ({len(prior_df)} rows)."
            )
        train_source = "prior_seasons_isolated"
        df = prior_df.reset_index(drop=True)
    else:
        raise ValueError(
            f"Not enough completed games in {league} season {season} ({len(target_season_df)} found)."
        )

    feature_cols = get_feature_columns(df)
    split_idx = max(1, int(len(df) * (1.0 - val_fraction)))

    train_df = df.iloc[:split_idx]
    val_df = df.iloc[split_idx:]

    X_train = train_df[feature_cols]
    y_margin_train = train_df["home_margin"].to_numpy()
    y_win_train = train_df["home_win"].astype(int).to_numpy()

    X_val = val_df[feature_cols]
    y_margin_val = val_df["home_margin"].to_numpy()
    y_win_val = val_df["home_win"].astype(int).to_numpy()

    prep = Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
    ])
    X_train_proc = prep.fit_transform(X_train)
    X_val_proc = prep.transform(X_val)

    hgb = HistGradientBoostingRegressor(
        max_iter=200, learning_rate=0.04, max_depth=5, random_state=42
    )
    rf = RandomForestRegressor(
        n_estimators=200, max_depth=8, min_samples_leaf=10, n_jobs=-1, random_state=42
    )
    ridge = Ridge(alpha=50.0)

    hgb.fit(X_train_proc, y_margin_train)
    rf.fit(X_train_proc, y_margin_train)
    ridge.fit(X_train_proc, y_margin_train)

    val_preds = np.vstack([
        hgb.predict(X_val_proc),
        rf.predict(X_val_proc),
        ridge.predict(X_val_proc),
    ])
    val_margin_mean = np.mean(val_preds, axis=0)
    val_margin_std = np.std(val_preds, axis=0)

    base_clf = RandomForestClassifier(
        n_estimators=200, max_depth=8, min_samples_leaf=10, n_jobs=-1, random_state=42
    )
    win_clf = CalibratedClassifierCV(base_clf, cv=3, method="isotonic")
    win_clf.fit(X_train_proc, y_win_train)
    val_win_probs = win_clf.predict_proba(X_val_proc)[:, 1]

    metrics = {
        "league": league,
        "season": int(season),
        "train_source": train_source,
        "train_rows": len(train_df),
        "val_rows": len(val_df),
        "val_margin_mae": round(float(mean_absolute_error(y_margin_val, val_margin_mean)), 3),
        "val_mean_margin_std": round(float(np.mean(val_margin_std)), 3),
        "val_win_logloss": round(float(log_loss(y_win_val, val_win_probs)), 4),
        "val_win_auc": round(float(roc_auc_score(y_win_val, val_win_probs)), 4)
        if len(np.unique(y_win_val)) > 1 else None,
    }

    artifact_path = MODELS_DIR / f"{league.lower()}_{int(season)}_artifacts.joblib"
    joblib.dump(
        {
            "league": league,
            "season": int(season),
            "train_source": train_source,
            "feature_cols": feature_cols,
            "prep": prep,
            "margin_models": {"hgb": hgb, "rf": rf, "ridge": ridge},
            "win_model": win_clf,
            "metrics": metrics,
        },
        artifact_path,
    )
    return metrics


if __name__ == "__main__":
    current_season = 2027  # 2026-27 NCAA season identifier
    for lg in ("NCAAM", "NCAAW"):
        try:
            res = train_season_models(lg, season=current_season)
            print(res)
        except ValueError as exc:
            print(f"[{lg} {current_season}] Skipped: {exc}")