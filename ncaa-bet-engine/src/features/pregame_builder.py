from datetime import datetime
from pathlib import Path
import sys
import numpy as np
import pandas as pd

THIS_FILE = Path(__file__).resolve()
ENGINE_DIR = THIS_FILE.parents[2]
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

from config.settings import MIN_TEAM_SEASON_GAMES, SEASON_WARMUP_WEEKS
from src.db import get_connection

FEATURE_COLUMNS = [
    "neutral_site",
    "home_games_played",
    "away_games_played",
    "home_rest_days",
    "away_rest_days",
    "rest_diff",
    "home_win_pct",
    "away_win_pct",
    "win_pct_diff",
    "home_net_rtg",
    "away_net_rtg",
    "net_rtg_diff",
    "home_off_rtg",
    "away_off_rtg",
    "home_def_rtg",
    "away_def_rtg",
    "home_pace",
    "away_pace",
    "expected_pace",
    "home_efg_pct",
    "away_efg_pct",
    "efg_diff",
    "home_tov_pct",
    "away_tov_pct",
    "tov_diff",
    "home_orb_pct",
    "away_orb_pct",
    "orb_diff",
    "home_ftr",
    "away_ftr",
    "ftr_diff",
    "home_three_pt_rate",
    "away_three_pt_rate",
    "combined_three_pt_rate",
    "home_recent_margin_5",
    "away_recent_margin_5",
    "recent_margin_diff",
]


def _parse_dt(val: str) -> datetime:
    cleaned = str(val).replace("Z", "+00:00")
    return datetime.fromisoformat(cleaned)


def _table_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r[1] for r in rows}


def build_matchup_dataset(
    league: str,
    season: int | None = 2027,
    include_unplayed: bool = False,
    include_scheduled: bool = False,
) -> pd.DataFrame:
    league = league.upper()
    target_season = 2027 if season is None else int(season)
    include_upcoming = bool(include_unplayed or include_scheduled)

    with get_connection() as conn:
        g_cols = _table_columns(conn, "games")
        s_cols = _table_columns(conn, "team_game_stats")

        has_home_id = "home_team_id" in g_cols and "away_team_id" in g_cols
        has_neutral = "neutral_site" in g_cols
        has_team_id = "team_id" in s_cols
        has_team_name = "team_name" in s_cols or "team" in s_cols
        has_is_home = "is_home" in s_cols

        select_games = [
            "game_id",
            "league",
            "season",
            "tipoff_utc",
            "neutral_site" if has_neutral else "0 AS neutral_site",
            "home_team_id" if has_home_id else "home_team AS home_team_id",
            "home_team",
            "away_team_id" if has_home_id else "away_team AS away_team_id",
            "away_team",
            "home_score",
            "away_score",
            "status",
        ]
        games_df = pd.read_sql_query(
            f"""
            SELECT {", ".join(select_games)}
            FROM games
            WHERE league = ? AND season = ?
            ORDER BY tipoff_utc ASC, game_id ASC
            """,
            conn,
            params=(league, target_season),
        )

        stat_key_expr = (
            "s.team_id"
            if has_team_id
            else ("s.team_name" if "team_name" in s_cols else ("s.team" if "team" in s_cols else "NULL"))
        )
        optional_stat_cols = ["possessions", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "orb", "drb", "tov", "points", "is_home"]
        stat_select = ["s.game_id", f"{stat_key_expr} AS team_key"]
        for c in optional_stat_cols:
            if c in s_cols:
                stat_select.append(f"s.{c}")
            else:
                stat_select.append(f"NULL AS {c}")

        stats_df = pd.read_sql_query(
            f"""
            SELECT {", ".join(stat_select)}
            FROM team_game_stats s
            INNER JOIN games g ON g.game_id = s.game_id
            WHERE g.league = ? AND g.season = ? AND g.status = 'final'
            """,
            conn,
            params=(league, target_season),
        )

    if games_df.empty:
        return pd.DataFrame()

    games_df["tipoff_dt"] = games_df["tipoff_utc"].apply(_parse_dt)
    season_start_dt = games_df["tipoff_dt"].min()
    warmup_cutoff_days = SEASON_WARMUP_WEEKS * 7

    # Map boxscore rows by (game_id, team_key) and fallback to (game_id, 'home'/'away') if needed
    box_map: dict[tuple[str, str], dict] = {}
    game_rows_by_id: dict[str, list[dict]] = {}
    for row in stats_df.to_dict(orient="records"):
        gid = str(row["game_id"])
        game_rows_by_id.setdefault(gid, []).append(row)
        tkey = row.get("team_key")
        if tkey is not None and str(tkey) != "":
            box_map[(gid, str(tkey))] = row

    team_history: dict[str, list[dict]] = {}
    rows_out: list[dict] = []

    for g in games_df.to_dict(orient="records"):
        gid = str(g["game_id"])
        status = str(g["status"])
        tip_dt: datetime = g["tipoff_dt"]
        hid = str(g["home_team_id"])
        aid = str(g["away_team_id"])

        h_hist = team_history.get(hid, [])
        a_hist = team_history.get(aid, [])

        days_since_season_start = (tip_dt - season_start_dt).total_seconds() / 86400.0
        passes_warmup = days_since_season_start >= warmup_cutoff_days
        passes_min_games = (
            len(h_hist) >= MIN_TEAM_SEASON_GAMES and len(a_hist) >= MIN_TEAM_SEASON_GAMES
        )

        is_target_row = (status == "final") or (include_upcoming and status != "final")

        if is_target_row and passes_warmup and passes_min_games:
            h_agg = _summarize_team_history(h_hist, tip_dt)
            a_agg = _summarize_team_history(a_hist, tip_dt)

            feat_row = {
                "game_id": gid,
                "league": league,
                "season": target_season,
                "tipoff_utc": g["tipoff_utc"],
                "tipoff_dt": tip_dt,
                "status": status,
                "home_team_id": hid,
                "home_team": g["home_team"],
                "away_team_id": aid,
                "away_team": g["away_team"],
                "neutral_site": int(g["neutral_site"] or 0),
                "home_games_played": h_agg["games_played"],
                "away_games_played": a_agg["games_played"],
                "home_rest_days": h_agg["rest_days"],
                "away_rest_days": a_agg["rest_days"],
                "rest_diff": h_agg["rest_days"] - a_agg["rest_days"],
                "home_win_pct": h_agg["win_pct"],
                "away_win_pct": a_agg["win_pct"],
                "win_pct_diff": h_agg["win_pct"] - a_agg["win_pct"],
                "home_net_rtg": h_agg["net_rtg"],
                "away_net_rtg": a_agg["net_rtg"],
                "net_rtg_diff": h_agg["net_rtg"] - a_agg["net_rtg"],
                "home_off_rtg": h_agg["off_rtg"],
                "away_off_rtg": a_agg["off_rtg"],
                "home_def_rtg": h_agg["def_rtg"],
                "away_def_rtg": a_agg["def_rtg"],
                "home_pace": h_agg["pace"],
                "away_pace": a_agg["pace"],
                "expected_pace": 0.5 * (h_agg["pace"] + a_agg["pace"]),
                "home_efg_pct": h_agg["efg_pct"],
                "away_efg_pct": a_agg["efg_pct"],
                "efg_diff": h_agg["efg_pct"] - a_agg["efg_pct"],
                "home_tov_pct": h_agg["tov_pct"],
                "away_tov_pct": a_agg["tov_pct"],
                "tov_diff": h_agg["tov_pct"] - a_agg["tov_pct"],
                "home_orb_pct": h_agg["orb_pct"],
                "away_orb_pct": a_agg["orb_pct"],
                "orb_diff": h_agg["orb_pct"] - a_agg["orb_pct"],
                "home_ftr": h_agg["ftr"],
                "away_ftr": a_agg["ftr"],
                "ftr_diff": h_agg["ftr"] - a_agg["ftr"],
                "home_three_pt_rate": h_agg["three_pt_rate"],
                "away_three_pt_rate": a_agg["three_pt_rate"],
                "combined_three_pt_rate": 0.5 * (h_agg["three_pt_rate"] + a_agg["three_pt_rate"]),
                "home_recent_margin_5": h_agg["recent_margin_5"],
                "away_recent_margin_5": a_agg["recent_margin_5"],
                "recent_margin_diff": h_agg["recent_margin_5"] - a_agg["recent_margin_5"],
                "home_score": g["home_score"],
                "away_score": g["away_score"],
                "home_margin": (
                    float(g["home_score"]) - float(g["away_score"])
                    if status == "final" and g["home_score"] is not None
                    else np.nan
                ),
                "home_win": (
                    int(float(g["home_score"]) > float(g["away_score"]))
                    if status == "final" and g["home_score"] is not None
                    else np.nan
                ),
            }
            rows_out.append(feat_row)

        if status == "final" and g["home_score"] is not None and g["away_score"] is not None:
            h_box = box_map.get((gid, hid)) or box_map.get((gid, str(g["home_team"])))
            a_box = box_map.get((gid, aid)) or box_map.get((gid, str(g["away_team"])))

            if (not h_box or not a_box) and has_is_home and gid in game_rows_by_id:
                for r in game_rows_by_id[gid]:
                    if not h_box and int(r.get("is_home") or 0) == 1:
                        h_box = r
                    elif not a_box and int(r.get("is_home") or 0) == 0:
                        a_box = r

            if h_box and a_box:
                team_history.setdefault(hid, []).append(
                    _make_game_log(tip_dt, h_box, a_box, float(g["home_score"]), float(g["away_score"]))
                )
                team_history.setdefault(aid, []).append(
                    _make_game_log(tip_dt, a_box, h_box, float(g["away_score"]), float(g["home_score"]))
                )

    return pd.DataFrame(rows_out)


def _make_game_log(
    tip_dt: datetime,
    team_box: dict,
    opp_box: dict,
    pts_for: float,
    pts_against: float,
) -> dict:
    poss = max(float(team_box.get("possessions") or 68.0), 40.0)
    fga = max(float(team_box.get("fga") or 1.0), 1.0)
    fgm = float(team_box.get("fgm") or 0.0)
    tpm = float(team_box.get("tpm") or 0.0)
    tpa = float(team_box.get("tpa") or 0.0)
    fta = float(team_box.get("fta") or 0.0)
    orb = float(team_box.get("orb") or 0.0)
    tov = float(team_box.get("tov") or 0.0)
    opp_drb = float(opp_box.get("drb") or 0.0)

    off_rtg = 100.0 * pts_for / poss
    def_rtg = 100.0 * pts_against / poss
    efg_pct = (fgm + 0.5 * tpm) / fga
    tov_pct = tov / max(fga + 0.44 * fta + tov, 1.0)
    orb_pct = orb / max(orb + opp_drb, 1.0)
    ftr = fta / fga
    three_pt_rate = tpa / fga

    return {
        "tip_dt": tip_dt,
        "win": 1.0 if pts_for > pts_against else 0.0,
        "margin": pts_for - pts_against,
        "pace": poss,
        "off_rtg": off_rtg,
        "def_rtg": def_rtg,
        "net_rtg": off_rtg - def_rtg,
        "efg_pct": efg_pct,
        "tov_pct": tov_pct,
        "orb_pct": orb_pct,
        "ftr": ftr,
        "three_pt_rate": three_pt_rate,
    }


def _summarize_team_history(hist: list[dict], current_tip: datetime) -> dict:
    n = len(hist)
    last_tip = hist[-1]["tip_dt"]
    rest_days = min(max((current_tip - last_tip).total_seconds() / 86400.0, 0.5), 14.0)

    weights = np.array([0.93 ** (n - 1 - i) for i in range(n)], dtype=float)
    weights /= weights.sum()

    def wavg(key: str) -> float:
        vals = np.array([h[key] for h in hist], dtype=float)
        return float(np.dot(weights, vals))

    recent_5 = hist[-5:]
    recent_margin_5 = float(np.mean([h["margin"] for h in recent_5]))

    return {
        "games_played": float(n),
        "rest_days": float(rest_days),
        "win_pct": float(np.mean([h["win"] for h in hist])),
        "off_rtg": wavg("off_rtg"),
        "def_rtg": wavg("def_rtg"),
        "net_rtg": wavg("net_rtg"),
        "pace": wavg("pace"),
        "efg_pct": wavg("efg_pct"),
        "tov_pct": wavg("tov_pct"),
        "orb_pct": wavg("orb_pct"),
        "ftr": wavg("ftr"),
        "three_pt_rate": wavg("three_pt_rate"),
        "recent_margin_5": recent_margin_5,
    }


