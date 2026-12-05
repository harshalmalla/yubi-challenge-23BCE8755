"""Rebalancer agent: turns target weights into orders.

Targets are applied to the account value after today's withdrawal, so the
sells raise the cash the client is taking out. Sells come before buys:
the gate rejects buys while an account is over a limit, and buys need the
cash the sells release. Equity sells come first: the equity cap is the only
limit shared across assets, and a bond sell's fee can tip an account sitting
at that cap over it. Once equity is down to target, the other sells have room.
"""
from decimal import ROUND_DOWN, Decimal

from .ledger import Order, Side
from .market import ASSET_BY_SYMBOL
from .models import UNIT, AssetClass

DRIFT_BAND = Decimal("0.02")
MIN_TRADE = Decimal("1000")  # rupees; smaller orders cost more attention than they fix


def needs_rebalance(
    weights: dict[str, Decimal], target: dict[str, Decimal], has_flow: bool, in_breach: bool
) -> bool:
    if has_flow or in_breach:
        return True
    symbols = weights.keys() | target.keys()
    return any(abs(weights.get(s, Decimal(0)) - target.get(s, Decimal(0))) > DRIFT_BAND for s in symbols)


def plan(
    account: str,
    cash: Decimal,
    holdings: dict[str, Decimal],
    prices: dict[str, Decimal],
    target: dict[str, Decimal],
    withdrawal: Decimal = Decimal(0),
    min_trade: Decimal = MIN_TRADE,
) -> list[Order]:
    values = {s: q * prices[s] for s, q in holdings.items()}
    nav_after = cash + sum(values.values(), Decimal(0)) - withdrawal
    if nav_after <= 0:
        # client is taking everything out: sell it all
        return [Order(account, s, Side.SELL, q) for s, q in sorted(holdings.items())]

    sells, buys = [], []
    for s in sorted(values.keys() | target.keys()):
        gap = target.get(s, Decimal(0)) * nav_after - values.get(s, Decimal(0))
        # a position with no target (e.g. now excluded) is sold to zero, even if tiny
        exit_all = s in holdings and s not in target
        if abs(gap) < min_trade and not exit_all:
            continue
        if gap < 0:
            qty = holdings[s] if exit_all else min(_floor_units(-gap / prices[s]), holdings[s])
            if qty > 0:
                sells.append(Order(account, s, Side.SELL, qty))
        else:
            qty = _floor_units(gap / prices[s] / (1 + Decimal(ASSET_BY_SYMBOL[s].cost_bps) / 10_000))
            if qty > 0:
                buys.append(Order(account, s, Side.BUY, qty))
    sells.sort(key=lambda o: ASSET_BY_SYMBOL[o.symbol].asset_class is not AssetClass.EQUITY)
    return sells + buys


def _floor_units(x: Decimal) -> Decimal:
    return x.quantize(UNIT, rounding=ROUND_DOWN)
