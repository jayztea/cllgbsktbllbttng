import numpy as np
from scipy.optimize import minimize
from config.settings import (
    DEFAULT_KELLY_FRACTION,
    MIN_EV_THRESHOLD,
    MAX_SINGLE_BET_PCT,
    MAX_RISK_SCORE,
)
from src.portfolio.ev_clv import CandidateBet

def optimize_bankroll_allocation(
    candidates: list[CandidateBet],
    bankroll: float,
    kelly_fraction: float = DEFAULT_KELLY_FRACTION,
    min_ev: float = MIN_EV_THRESHOLD,
    max_risk: float = MAX_RISK_SCORE,
    max_single_pct: float = MAX_SINGLE_BET_PCT,
    n_scenarios: int = 20000,
    seed: int = 42,
) -> list[dict]:
    """
    Allocates any user-specified `bankroll` across +EV bets by maximizing
    expected log wealth (multi-bet Fractional Kelly) accounting for exact payout odds
    and risk score caps.
    """
    if bankroll <= 0:
        raise ValueError("Bankroll must be greater than 0.")

    # Filter to valid +EV bets within risk tolerance
    eligible = [
        b for b in candidates
        if b.ev_per_dollar >= min_ev and b.risk_score <= max_risk
    ]
    if not eligible:
        return []

    # Keep top 12 bets by EV-to-Risk ratio so optimization stays fast & focused
    eligible.sort(key=lambda b: b.ev_per_dollar / max(b.risk_score, 1.0), reverse=True)
    eligible = eligible[:12]
    m = len(eligible)

    probs = np.array([b.model_prob for b in eligible])
    net_payouts = np.array([b.decimal_odds - 1.0 for b in eligible])
    risk_scores = np.array([b.risk_score for b in eligible])

    # Simulate joint game outcomes (0 = loss -> -1, 1 = win -> +b_i)
    rng = np.random.default_rng(seed)
    draws = rng.random((n_scenarios, m)) < probs
    returns_matrix = np.where(draws, net_payouts, -1.0)

    # Risk-adjusted upper bound per bet (higher risk score -> tighter max stake)
    risk_multipliers = 1.0 - (risk_scores / 150.0)
    upper_bounds = np.minimum(max_single_pct, max_single_pct * risk_multipliers)

    def neg_expected_log_growth(weights: np.ndarray) -> float:
        portfolio_returns = 1.0 + returns_matrix @ weights
        # Guard against log(<= 0)
        if np.any(portfolio_returns <= 1e-6):
            return 1e6
        return -float(np.mean(np.log(portfolio_returns)))

    # Initial guess: small proportional weights
    w0 = np.full(m, min(0.02, 0.5 / m))
    bounds = [(0.0, float(ub)) for ub in upper_bounds]
    constraints = [{"type": "ineq", "fun": lambda w: 1.0 - np.sum(w)}]  # sum(w) <= 1.0

    result = minimize(
        neg_expected_log_growth,
        w0,
        method="SLSQP",
        bounds=bounds,
        constraints=constraints,
        options={"ftol": 1e-8, "maxiter": 300},
    )

    full_kelly_weights = np.clip(result.x, 0.0, upper_bounds)
    # Apply fractional Kelly scaling (e.g. 0.25x) and cap total at 100% of bankroll
    scaled_weights = full_kelly_weights * kelly_fraction
    if np.sum(scaled_weights) > 1.0:
        scaled_weights = scaled_weights / np.sum(scaled_weights)

    allocations = []
    for bet, w in zip(eligible, scaled_weights):
        dollar_stake = round(float(w * bankroll), 2)
        if dollar_stake < 1.00:  # Skip dust bets under $1
            continue
        expected_profit = round(dollar_stake * bet.ev_per_dollar, 2)
        potential_payout = round(dollar_stake * bet.decimal_odds, 2)
        allocations.append({
            "league": bet.league,
            "event_id": bet.event_id,
            "market": bet.market,
            "selection": bet.selection,
            "point": bet.point,
            "bookmaker": bet.bookmaker,
            "american_odds": bet.american_odds,
            "decimal_odds": round(bet.decimal_odds, 3),
            "model_prob": round(bet.model_prob, 4),
            "novig_prob": round(bet.novig_prob, 4),
            "ev_pct": round(bet.ev_per_dollar * 100, 2),
            "risk_score": bet.risk_score,
            "stake": dollar_stake,
            "expected_profit": expected_profit,
            "potential_total_payout": potential_payout,
        })

    return allocations