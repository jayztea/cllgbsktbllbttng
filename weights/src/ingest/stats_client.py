import re
import requests
from src.db import get_connection

ESPN_SCOREBOARD = {
    "NCAAM": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
    "NCAAW": "https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard",
}

ESPN_SUMMARY = {
    "NCAAM": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary",
    "NCAAW": "https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/summary",
}


def _parse_made_att(val: str | None) -> tuple[int, int]:
    """Parses strings like '24-58' or '24/58' into (made, attempted)."""
    if not val:
        return 0, 0
    parts = re.split(r"[-/]", str(val).strip())
    if len(parts) != 2:
        return 0, 0
    return int(parts[0]), int(parts[1])


def _safe_int(val: str | int | float | None) -> int:
    if val is None or val == "":
        return 0
    return int(float(val))


def _estimate_possessions(
    fga: int, oreb: int, turnovers: int, fta: int,
    opp_fga: int, opp_oreb: int, opp_turnovers: int, opp_fta: int,
) -> float:
    """Dean Oliver possession estimate averaged across both teams."""
    poss_team = fga - oreb + turnovers + 0.44 * fta
    poss_opp = opp_fga - opp_oreb + opp_turnovers + 0.44 * opp_fta
    poss = 0.5 * (poss_team + poss_opp)
    return max(poss, 1.0)


def fetch_scoreboard_date(league: str, yyyymmdd: str) -> int:
    """Pulls schedules & final scores for a given YYYYMMDD date (groups=50 = all D1)."""
    url = ESPN_SCOREBOARD[league]
    params = {"dates": yyyymmdd, "groups": "50", "limit": "500"}
    resp = requests.get(url, params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    count = 0
    with get_connection() as conn:
        for event in data.get("events", []):
            comp = event["competitions"][0]
            competitors = comp["competitors"]
            home = next(c for c in competitors if c["homeAway"] == "home")
            away = next(c for c in competitors if c["homeAway"] == "away")

            is_final = bool(event["status"]["type"]["completed"])
            status = "final" if is_final else "scheduled"
            home_score = int(home["score"]) if is_final else None
            away_score = int(away["score"]) if is_final else None

            conn.execute(
                """
                INSERT INTO games (
                    game_id, league, season, tipoff_utc,
                    home_team, away_team, neutral_site,
                    home_score, away_score, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id) DO UPDATE SET
                    tipoff_utc = excluded.tipoff_utc,
                    home_score = excluded.home_score,
                    away_score = excluded.away_score,
                    status = excluded.status
                """,
                (
                    event["id"],
                    league,
                    event["season"]["year"],
                    event["date"],
                    home["team"]["displayName"],
                    away["team"]["displayName"],
                    int(comp.get("neutralSite", False)),
                    home_score,
                    away_score,
                    status,
                ),
            )
            count += 1
    return count


def fetch_and_store_boxscore(league: str, game_id: str) -> bool:
    """Fetches box score from ESPN summary endpoint and stores team efficiency & Four Factors."""
    url = ESPN_SUMMARY[league]
    resp = requests.get(url, params={"event": game_id}, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    box_teams = data.get("boxscore", {}).get("teams", [])
    if len(box_teams) < 2:
        return False

    parsed_by_side: dict[str, dict] = {}
    for entry in box_teams:
        side = entry.get("homeAway")
        if side not in ("home", "away"):
            continue
        team_name = entry["team"]["displayName"]

        stat_map: dict[str, str] = {}
        for s in entry.get("statistics", []):
            key = s.get("name") or s.get("abbreviation") or s.get("label", "")
            stat_map[key] = s.get("displayValue", "")

        fgm, fga = _parse_made_att(
            stat_map.get("fieldGoalsMade-fieldGoalsAttempted") or stat_map.get("FG")
        )
        tpm, tpa = _parse_made_att(
            stat_map.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted") or stat_map.get("3PT")
        )
        ftm, fta = _parse_made_att(
            stat_map.get("freeThrowsMade-freeThrowsAttempted") or stat_map.get("FT")
        )

        oreb = _safe_int(stat_map.get("offensiveRebounds") or stat_map.get("OREB"))
        dreb = _safe_int(stat_map.get("defensiveRebounds") or stat_map.get("DREB"))
        turnovers = _safe_int(
            stat_map.get("totalTurnovers") or stat_map.get("turnovers") or stat_map.get("TO")
        )
        points = _safe_int(stat_map.get("points") or stat_map.get("PTS"))

        # Effective FG%: (FGM + 0.5 * 3PM) / FGA
        efg_pct = ((fgm + 0.5 * tpm) / fga) if fga > 0 else 0.0
        # Turnover rate: TO / (FGA + 0.44*FTA + TO)
        denom_tov = fga + 0.44 * fta + turnovers
        tov_rate = (turnovers / denom_tov) if denom_tov > 0 else 0.0
        # Free throw rate: FTA / FGA
        ftr = (fta / fga) if fga > 0 else 0.0

        parsed_by_side[side] = {
            "team": team_name,
            "points": points,
            "fgm": fgm, "fga": fga,
            "tpm": tpm, "tpa": tpa,
            "ftm": ftm, "fta": fta,
            "oreb": oreb, "dreb": dreb,
            "turnovers": turnovers,
            "efg_pct": efg_pct,
            "tov_rate": tov_rate,
            "ftr": ftr,
        }

    if "home" not in parsed_by_side or "away" not in parsed_by_side:
        return False

    with get_connection() as conn:
        game_row = conn.execute(
            "SELECT tipoff_utc, home_score, away_score FROM games WHERE game_id = ?",
            (game_id,),
        ).fetchone()
        if not game_row:
            return False

        tipoff_utc = game_row["tipoff_utc"]
        for side, opp_side in (("home", "away"), ("away", "home")):
            t = parsed_by_side[side]
            opp = parsed_by_side[opp_side]

            pts_for = game_row[f"{side}_score"] if game_row[f"{side}_score"] is not None else t["points"]
            pts_against = game_row[f"{opp_side}_score"] if game_row[f"{opp_side}_score"] is not None else opp["points"]

            poss = _estimate_possessions(
                t["fga"], t["oreb"], t["turnovers"], t["fta"],
                opp["fga"], opp["oreb"], opp["turnovers"], opp["fta"],
            )
            off_eff = (pts_for / poss) * 100.0
            def_eff = (pts_against / poss) * 100.0

            # Offensive rebound rate: Team OREB / (Team OREB + Opp DREB)
            orb_denom = t["oreb"] + opp["dreb"]
            orb_rate = (t["oreb"] / orb_denom) if orb_denom > 0 else 0.0

            conn.execute(
                """
                INSERT INTO team_game_stats (
                    game_id, team, opponent, league, tipoff_utc, is_home,
                    points_for, points_against,
                    fga, fgm, tpa, tpm, fta, ftm,
                    oreb, dreb, turnovers, possessions, off_eff, def_eff,
                    efg_pct, tov_rate, orb_rate, ftr
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(game_id, team) DO UPDATE SET
                    points_for = excluded.points_for,
                    points_against = excluded.points_against,
                    possessions = excluded.possessions,
                    off_eff = excluded.off_eff,
                    def_eff = excluded.def_eff,
                    efg_pct = excluded.efg_pct,
                    tov_rate = excluded.tov_rate,
                    orb_rate = excluded.orb_rate,
                    ftr = excluded.ftr
                """,
                (
                    game_id, t["team"], opp["team"], league, tipoff_utc,
                    1 if side == "home" else 0,
                    pts_for, pts_against,
                    t["fga"], t["fgm"], t["tpa"], t["tpm"], t["fta"], t["ftm"],
                    t["oreb"], t["dreb"], t["turnovers"], poss, off_eff, def_eff,
                    t["efg_pct"], t["tov_rate"], orb_rate, t["ftr"],
                ),
            )
    return True