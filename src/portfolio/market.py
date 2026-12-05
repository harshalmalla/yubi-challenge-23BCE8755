"""Seeded multi-asset price simulator.

Daily log return of each asset = drift + factor exposures + own noise.
Three factors (equity, rates, credit) create realistic correlations, and a
two-state regime (calm / stress) creates crashes and volatility clusters
that the agents have to survive.
"""
import math
import random
from dataclasses import dataclass
from decimal import Decimal

from .models import Asset, AssetClass

TRADING_DAYS = 252
PRICE_STEP = Decimal("0.0001")

ASSETS = (
    Asset("LIQ", AssetClass.CASH_LIKE, 1, risk=1),
    Asset("GSEC", AssetClass.GOVT, 5, risk=2),
    Asset("CORP", AssetClass.CREDIT, 10, risk=3),
    Asset("HY", AssetClass.CREDIT, 25, risk=5),
    Asset("LCAP", AssetClass.EQUITY, 5, risk=4),
    Asset("MCAP", AssetClass.EQUITY, 10, risk=4),
    Asset("SCAP", AssetClass.EQUITY, 20, risk=5),
    Asset("GOLD", AssetClass.GOLD, 10, risk=4),
)
ASSET_BY_SYMBOL = {a.symbol: a for a in ASSETS}

FACTOR_VOL = {"equity": 0.16, "rates": 0.05, "credit": 0.06}  # annual

# symbol: (annual drift, own annual vol, beta to equity, rates, credit)
PARAMS = {
    "LIQ": (0.065, 0.002, 0.0, 0.0, 0.0),
    "GSEC": (0.072, 0.010, 0.0, 1.0, 0.0),
    "CORP": (0.090, 0.012, 0.05, 0.8, 0.5),
    "HY": (0.135, 0.025, 0.25, 0.4, 1.2),
    "LCAP": (0.140, 0.040, 1.0, 0.0, 0.0),
    "MCAP": (0.160, 0.080, 1.3, 0.0, 0.1),
    "SCAP": (0.180, 0.120, 1.6, 0.0, 0.2),
    "GOLD": (0.060, 0.130, -0.2, 0.3, 0.0),
}

P_CALM_TO_STRESS = 0.008
P_STRESS_TO_CALM = 0.04
STRESS_VOL_MULT = 2.5
# annualised, only while stressed; with ~17% of days stressed these pull the
# calm drifts above down to long-run log returns of roughly 8-10% for equity
STRESS_EQUITY_DRIFT = -0.30
STRESS_CREDIT_DRIFT = -0.20


@dataclass(frozen=True)
class MarketPath:
    prices: list[dict[str, Decimal]]  # prices[day][symbol], day 0 = start
    stressed: list[bool]  # stressed[day], for reporting


def simulate(seed: int, days: int) -> MarketPath:
    rng = random.Random(seed)
    dt = 1 / TRADING_DAYS
    log_px = {s: math.log(100.0) for s in PARAMS}
    prices = [_snap(log_px)]
    stressed = [False]
    in_stress = False

    for _ in range(days):
        flip = P_STRESS_TO_CALM if in_stress else P_CALM_TO_STRESS
        if rng.random() < flip:
            in_stress = not in_stress
        mult = STRESS_VOL_MULT if in_stress else 1.0
        shock = {k: rng.gauss(0, v * mult * math.sqrt(dt)) for k, v in FACTOR_VOL.items()}
        if in_stress:
            shock["equity"] += STRESS_EQUITY_DRIFT * dt
            shock["credit"] += STRESS_CREDIT_DRIFT * dt

        for s, (mu, vol, b_eq, b_rate, b_cr) in PARAMS.items():
            own = rng.gauss(0, vol * mult * math.sqrt(dt))
            # -rates shock: rates up means bond prices down
            r = mu * dt + b_eq * shock["equity"] - b_rate * shock["rates"] + b_cr * shock["credit"] + own
            log_px[s] += r
        prices.append(_snap(log_px))
        stressed.append(in_stress)

    return MarketPath(prices, stressed)


def _snap(log_px: dict[str, float]) -> dict[str, Decimal]:
    # simulation runs in float; everything that touches money is Decimal from here on
    return {s: Decimal(math.exp(v)).quantize(PRICE_STEP) for s, v in log_px.items()}
