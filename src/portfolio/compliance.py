"""Compliance gate: the only path from a proposed order to the ledger.

Rule: a BUY is approved only if the account is fully compliant after it.
A SELL is approved if it does not go short; selling only reduces risk.
So trading can never cause a breach (active breach). Market moves and
withdrawals can still push an account over a limit (passive breach);
breaches() reports those so the rebalancer can sell them down.
"""
from dataclasses import dataclass
from decimal import Decimal

from .ledger import Order, Side, trade_cash
from .market import ASSET_BY_SYMBOL
from .models import AssetClass, Mandate, units

OK = "ok"


@dataclass(frozen=True)
class Decision:
    approved: bool
    reason: str


def check(
    mandate: Mandate,
    cash: Decimal,
    holdings: dict[str, Decimal],
    prices: dict[str, Decimal],
    order: Order,
) -> Decision:
    asset = ASSET_BY_SYMBOL.get(order.symbol)
    if asset is None:
        return Decision(False, f"unknown_symbol {order.symbol}")
    if order.units <= 0 or units(order.units) != order.units:
        return Decision(False, f"bad_units {order.units}")

    held = holdings.get(order.symbol, Decimal(0))
    delta, _ = trade_cash(order.side, order.units, prices[order.symbol], asset.cost_bps)

    if order.side is Side.SELL:
        if order.units > held:
            return Decision(False, f"short_sell {order.symbol} {order.units} > held {held}")
        return Decision(True, OK)

    if order.symbol in mandate.excluded:
        return Decision(False, f"excluded {order.symbol}")
    if cash + delta < 0:
        return Decision(False, f"insufficient_cash need {-delta} have {cash}")

    after = dict(holdings)
    after[order.symbol] = held + order.units
    problems = breaches(mandate, cash + delta, after, prices)
    if problems:
        return Decision(False, problems[0])
    return Decision(True, OK)


def breaches(
    mandate: Mandate,
    cash: Decimal,
    holdings: dict[str, Decimal],
    prices: dict[str, Decimal],
) -> list[str]:
    values = {s: q * prices[s] for s, q in holdings.items() if q > 0}
    nav = cash + sum(values.values(), Decimal(0))
    if nav <= 0:
        return []

    found = []
    for s in sorted(values):
        if s in mandate.excluded:
            found.append(f"excluded_holding {s}")
        w = values[s] / nav
        if w > mandate.max_weight:
            found.append(f"max_weight {s} {w:.2%} > {mandate.max_weight:.2%}")
    equity = sum((v for s, v in values.items() if ASSET_BY_SYMBOL[s].asset_class is AssetClass.EQUITY), Decimal(0))
    if equity / nav > mandate.max_equity:
        found.append(f"max_equity {equity / nav:.2%} > {mandate.max_equity:.2%}")
    if cash / nav < mandate.min_cash:
        found.append(f"min_cash {cash / nav:.2%} < {mandate.min_cash:.2%}")
    return found
