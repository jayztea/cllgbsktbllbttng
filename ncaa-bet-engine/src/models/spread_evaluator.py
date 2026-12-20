from dataclasses import dataclass
import math
import numpy as np


@dataclass
class SpreadEvaluation:
    league: str
    season: int
    side: str  # "HOME" or "AWAY"
    pred_home_margin: float
    tentative_home_spread: float
    spread_low: float
    spread_high: float
    market_spread_for_side: float  # e.g. -4.5 for favorite, +4.5 for dog
    point_edge: float
    cover_prob: float
    expected_value: float  # EV per $1 staked
    verdict: str  # "GOOD", "WATCH", or "BAD"
    reason: str


def compute_spread_range(
    pred_home_margin: float,
    residual_std: float,
    z_score: float = 1.0,
) -> tuple[float, float]:
    """
    Returns (spread_low, spread_high) from the home team's spread perspective.
    Example: pred_home_margin = +5.0, residual_std = 11.5, z = 1.0
    -> tentative home spread = -5.0, range = [-16.5, +6.5].
    """
    center_spread = -float(pred_home_margin)
    half_width = max(float(residual_std), 1.0) * float(z_score)
    return round(center_spread - half_width, 2), round(center_spread + half_width, 2)


def normal_cdf(x: float, mean: float, std: float) -> float:
    safe_std = max(float(std), 1e-6)
    z = (float(x) - float(mean)) / (safe_std * math.sqrt(2.0))
    return 0.5 * (1.0 + math.erf(z))


def evaluate_spread_bet(
    league: str,
    season: int,
    side: str,
    pred_home_margin: float,
    residual_std: float,
    market_spread_for_side: float,
    decimal_odds: float,
    min_point_edge: float = 1.5,
    min_ev: float = 0.02,
    z_range: float = 1.0,
) -> SpreadEvaluation:
    """
    Evaluates whether a spread bet on `side` ("HOME" or "AWAY") is GOOD, WATCH, or BAD.
    For a chosen `side` with posted spread `market_spread_for_side` (e.g., -3.5 or +6.0):
    `side` covers when `side_margin + market_spread_for_side > 0`,
    i.e., `side_margin > -market_spread_for_side`.
    """
    side_upper = side.upper()
    pred_side_margin = float(pred_home_margin) if side_upper == "HOME" else -float(pred_home_margin)
    required_margin = -float(market_spread_for_side)

    point_edge = pred_side_margin - required_margin
    cover_prob = 1.0 - normal_cdf(required_margin, mean=pred_side_margin, std=residual_std)
    cover_prob = float(np.clip(cover_prob, 0.01, 0.99))

    dec = float(decimal_odds)
    expected_value = (cover_prob * dec) - 1.0

    spread_low, spread_high = compute_spread_range(
        pred_home_margin=pred_home_margin,
        residual_std=residual_std,
        z_score=z_range,
    )

    if expected_value >= min_ev and point_edge >= min_point_edge and cover_prob >= 0.53:
        verdict = "GOOD"
        reason = f"Edge +{point_edge:.1f} pts, cover_prob={cover_prob:.1%}, EV={expected_value:+.1%}"
    elif expected_value > 0.0 and point_edge >= (0.5 * min_point_edge):
        verdict = "WATCH"
        reason = f"Modest edge +{point_edge:.1f} pts, cover_prob={cover_prob:.1%}, EV={expected_value:+.1%}"
    else:
        verdict = "BAD"
        reason = f"Insufficient edge ({point_edge:+.1f} pts) or EV ({expected_value:+.1%})"

    return SpreadEvaluation(
        league=league.upper(),
        season=int(season),
        side=side_upper,
        pred_home_margin=round(float(pred_home_margin), 2),
        tentative_home_spread=round(-float(pred_home_margin), 2),
        spread_low=spread_low,
        spread_high=spread_high,
        market_spread_for_side=float(market_spread_for_side),
        point_edge=round(float(point_edge), 2),
        cover_prob=round(float(cover_prob), 4),
        expected_value=round(float(expected_value), 4),
        verdict=verdict,
        reason=reason,
    )