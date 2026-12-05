"""Compliance gate: the only path from a proposed order to the ledger.

Rule: a BUY is approved only if the account is fully compliant after it.
A SELL is approved if it does not go short and adds no breach the account
did not already have. A sell's fee lowers the account value, which can push
another position over its cap; a breach that is already there may remain,
so a breached account can still sell back into line. So trading can never
cause a breach (active breach). Market moves and withdrawals can still push
an account over a limit (passive breach); breaches() reports those so the
rebalancer can sell them down.

Cash the client is withdrawing today is reserved: every order is judged on
the state after that withdrawal is paid, so no order can spend it.

Suitability is checked on every buy, apart from the mandate: a client may
never buy a fund riskier than their profile allows (models.MAX_RISK), even
if their own mandate would let them.
"""
from dataclasses import dataclass
from decimal import Decimal

from .ledger import Order, Side, trade_cash
from .market import ASSET_BY_SYMBOL
from .models import MAX_RISK, AssetClass, Mandate, units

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
    fill_price: Decimal | None = None,
    reserved: Decimal = Decimal(0),
) -> Decision:
    """fill_price is what the order trades at (with slippage); holdings are
    still valued at prices. Defaults to prices[order.symbol]. reserved is
    cash promised to today's withdrawal."""
    asset = ASSET_BY_SYMBOL.get(order.symbol)
    if asset is None:
        return Decision(False, f"unknown_symbol {order.symbol}")
    if order.units <= 0 or units(order.units) != order.units:
        return Decision(False, f"bad_units {order.units}")

    held = holdings.get(order.symbol, Decimal(0))
    price = prices[order.symbol] if fill_price is None else fill_price
    delta, _ = trade_cash(order.side, order.units, price, asset.cost_bps)

    if order.side is Side.SELL:
        if order.units > held:
            return Decision(False, f"short_sell {order.symbol} {order.units} > held {held}")
        after = dict(holdings)
        after[order.symbol] = held - order.units
        before = _kinds(breaches(mandate, cash - reserved, holdings, prices))
        new = [b for b in breaches(mandate, cash + delta - reserved, after, prices) if _kind(b) not in before]
        if new:
            return Decision(False, new[0])
        return Decision(True, OK)

    if asset.risk > MAX_RISK[mandate.profile]:
        return Decision(False, f"unsuitable {order.symbol} risk {asset.risk} > {mandate.profile} limit {MAX_RISK[mandate.profile]}")
    if order.symbol in mandate.excluded:
        return Decision(False, f"excluded {order.symbol}")
    if cash + delta - reserved < 0:
        return Decision(False, f"insufficient_cash need {-delta} have {cash - reserved}")

    after = dict(holdings)
    after[order.symbol] = held + order.units
    problems = breaches(mandate, cash + delta - reserved, after, prices)
    if problems:
        return Decision(False, problems[0])
    return Decision(True, OK)


def _kind(problem: str) -> str:
    """'max_weight CORP 30.01% > 30.00%' -> 'max_weight CORP'; the numbers move."""
    name, _, rest = problem.partition(" ")
    return f"{name} {rest.split()[0]}" if name in ("max_weight", "excluded_holding") else name


def _kinds(problems: list[str]) -> set[str]:
    return {_kind(p) for p in problems}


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
