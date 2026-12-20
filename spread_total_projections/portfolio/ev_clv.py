from dataclasses import dataclass

@dataclass
class CandidateBet:
    event_id: str
    league: str
    market: str
    selection: str
    point: float | None
    bookmaker: str
    model_prob: float          # Calibrated probability p in (0, 1)
    novig_prob: float          # Market fair probability after removing vig
    american_odds: int
    decimal_odds: float        # D (payout multiplier including stake)
    ev_per_dollar: float       # p * (D - 1) - (1 - p)
    risk_score: float          # 0 (lowest risk) to 100 (highest risk)

def remove_vig_two_way(dec_a: float, dec_b: float) -> tuple[float, float]:
    """Converts two-way decimal odds into fair no-vig implied probabilities."""
    imp_a = 1.0 / dec_a
    imp_b = 1.0 / dec_b
    overround = imp_a + imp_b
    return imp_a / overround, imp_b / overround

def compute_ev(model_prob: float, decimal_odds: float) -> float:
    """Net expected profit per $1 wagered."""
    net_payout = decimal_odds - 1.0
    return (model_prob * net_payout) - (1.0 - model_prob)

def compute_clv(bet_novig_prob: float, closing_novig_prob: float) -> float:
    """
    Positive CLV means you captured a better price than the closing market.
    Example: Bet at 52.0% implied (-108), closed at 55.5% implied (-125) -> +3.5% CLV.
    """
    return closing_novig_prob - bet_novig_prob

def compute_risk_score(
    model_prob: float,
    novig_prob: float,
    decimal_odds: float,
    model_std: float,
    team_3pa_volatility: float = 0.5,
) -> float:
    """
    Composite 0-100 risk score combining:
    1. Payout tail variance (underdog / longshot volatility)
    2. Model ensemble uncertainty (std dev across trees/models)
    3. Market disagreement penalty (huge gaps often indicate missing injury news)
    4. Matchup shooting/pace variance
    """
    # 1. Payout variance: Var(R) = p * (1 - p) * D^2
    variance = model_prob * (1.0 - model_prob) * (decimal_odds ** 2)
    payout_risk = min(40.0, variance * 12.0)

    # 2. Model uncertainty (e.g., std across XGBoost/LightGBM ensemble)
    uncertainty_risk = min(25.0, model_std * 250.0)

    # 3. Suspicious edge penalty (if model differs from market by > 12%, suspect stale injury data)
    edge_gap = abs(model_prob - novig_prob)
    disagreement_risk = max(0.0, (edge_gap - 0.08) * 150.0)
    disagreement_risk = min(20.0, disagreement_risk)

    # 4. Team 3PT / pace variance (0 to 1 normalized)
    matchup_risk = min(15.0, max(0.0, team_3pa_volatility * 15.0))

    return round(min(100.0, payout_risk + uncertainty_risk + disagreement_risk + matchup_risk), 2)