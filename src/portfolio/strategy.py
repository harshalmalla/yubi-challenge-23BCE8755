"""Strategy agent: decides target weights for an account.

Base allocation per risk profile, plus one tactical rule: when trailing
large-cap volatility is high, halve equity and high-yield and move the
money to government bonds and the liquid fund. Targets are then fitted
inside the client's mandate with a safety margin.
"""
import math
from decimal import ROUND_DOWN, Decimal

from .market import ASSET_BY_SYMBOL
from .models import AssetClass, Mandate

D = Decimal

BASE = {
    "conservative": {"LIQ": D("0.10"), "GSEC": D("0.35"), "CORP": D("0.25"), "LCAP": D("0.15"), "MCAP": D("0.05"), "GOLD": D("0.10")},
    "balanced": {"LIQ": D("0.05"), "GSEC": D("0.20"), "CORP": D("0.15"), "HY": D("0.05"), "LCAP": D("0.25"), "MCAP": D("0.15"), "SCAP": D("0.05"), "GOLD": D("0.10")},
    "aggressive": {"GSEC": D("0.08"), "CORP": D("0.07"), "HY": D("0.05"), "LCAP": D("0.30"), "MCAP": D("0.25"), "SCAP": D("0.20"), "GOLD": D("0.05")},
}
RISKY = {"LCAP", "MCAP", "SCAP", "HY"}
SAFE = ("GSEC", "LIQ")

VOL_WINDOW = 20
RISK_OFF_VOL = 0.30  # annualised; calm LCAP vol is ~17%, stressed ~40%
MARGIN = D("0.01")  # stay this far below every cap so drift and fees don't breach
CASH_BUFFER = D("0.01")  # cash held on top of the mandate minimum


def is_risk_off(history: list[dict[str, Decimal]]) -> bool:
    """history = prices up to and including today; never anything later."""
    if len(history) <= VOL_WINDOW:
        return False
    px = [float(day["LCAP"]) for day in history[-VOL_WINDOW - 1:]]
    rets = [math.log(b / a) for a, b in zip(px, px[1:])]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var * 252) > RISK_OFF_VOL


def targets(mandate: Mandate, risk_off: bool) -> dict[str, Decimal]:
    raw = dict(BASE[mandate.profile])
    if risk_off:
        moved = sum((raw[s] / 2 for s in RISKY if s in raw), D(0))
        for s in RISKY & raw.keys():
            raw[s] /= 2
        for s in SAFE:
            raw[s] = raw.get(s, D(0)) + moved / len(SAFE)
    return fit_to_mandate(raw, mandate)


def fit_to_mandate(raw: dict[str, Decimal], mandate: Mandate) -> dict[str, Decimal]:
    """Scale raw weights to the investable total while respecting every cap.

    Water-filling: scale up, clip whatever exceeds a cap, hand the excess to
    assets that still have room, repeat. Anything that fits nowhere stays as
    cash, which is always allowed.
    """
    w = {s: v for s, v in raw.items() if s not in mandate.excluded and v > 0}
    total = 1 - mandate.min_cash - CASH_BUFFER
    asset_cap = mandate.max_weight - MARGIN
    equity_cap = mandate.max_equity - MARGIN
    equity = {s for s in w if ASSET_BY_SYMBOL[s].asset_class is AssetClass.EQUITY}
    frozen: set[str] = set()

    for _ in range(20):
        free = {s: v for s, v in w.items() if s not in frozen}
        room = total - sum(w[s] for s in frozen)
        if not free or room <= 0:
            break
        scale = room / sum(free.values())
        for s in free:
            w[s] = free[s] * scale

        changed = False
        for s in free:
            if w[s] > asset_cap:
                w[s] = asset_cap
                frozen.add(s)
                changed = True
        eq = sum(w[s] for s in equity)
        if eq > equity_cap:
            for s in equity:
                w[s] = w[s] * equity_cap / eq
            frozen |= equity
            changed = True
        if not changed:
            break

    # round down so rounding can never lift a weight over its cap
    return {s: v.quantize(D("0.000001"), rounding=ROUND_DOWN) for s, v in w.items() if v > 0}
