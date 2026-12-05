"""Append-only transaction ledger, one per account.

Cash and holdings are updated as each transaction is posted, and can be
rebuilt from the transaction list with replay(); the two must always agree.
The ledger enforces integrity (no negative cash, no short positions). Policy
(mandate limits) is the compliance gate's job.
"""
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .models import money, units


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class Order:
    account: str
    symbol: str
    side: Side
    units: Decimal


@dataclass(frozen=True)
class Txn:
    day: int
    kind: str  # deposit, withdraw, buy, sell
    symbol: str | None
    units: Decimal
    price: Decimal
    cash_delta: Decimal  # signed change to cash, fee included
    fee: Decimal


class LedgerError(Exception):
    pass


def trade_cash(side: Side, qty: Decimal, price: Decimal, cost_bps: int) -> tuple[Decimal, Decimal]:
    """Signed cash change and fee for a fill. Shared by the gate and the ledger."""
    gross = money(qty * price)
    fee = money(gross * cost_bps / Decimal(10_000))
    delta = -(gross + fee) if side is Side.BUY else gross - fee
    return delta, fee


class Ledger:
    def __init__(self, account: str, initial_cash: Decimal):
        self.account = account
        self.txns: list[Txn] = []
        self.cash = Decimal("0.00")
        self.holdings: dict[str, Decimal] = {}
        self.deposit(0, initial_cash)

    def deposit(self, day: int, amount: Decimal) -> None:
        if amount <= 0:
            raise LedgerError(f"deposit must be positive, got {amount}")
        self._post(Txn(day, "deposit", None, Decimal(0), Decimal(0), money(amount), Decimal(0)))

    def withdraw(self, day: int, amount: Decimal) -> None:
        if amount <= 0:
            raise LedgerError(f"withdrawal must be positive, got {amount}")
        self._post(Txn(day, "withdraw", None, Decimal(0), Decimal(0), -money(amount), Decimal(0)))

    def fill(self, day: int, order: Order, price: Decimal, cost_bps: int) -> Txn:
        if order.units <= 0 or units(order.units) != order.units:
            raise LedgerError(f"bad units {order.units}")
        delta, fee = trade_cash(order.side, order.units, price, cost_bps)
        txn = Txn(day, order.side.value, order.symbol, order.units, price, delta, fee)
        self._post(txn)
        return txn

    def value(self, prices: dict[str, Decimal]) -> Decimal:
        return self.cash + sum((q * prices[s] for s, q in self.holdings.items()), Decimal(0))

    def replay(self) -> tuple[Decimal, dict[str, Decimal]]:
        cash, holdings = Decimal("0.00"), dict[str, Decimal]()
        for t in self.txns:
            cash, holdings = _apply(cash, holdings, t)
        return cash, holdings

    def _post(self, txn: Txn) -> None:
        # compute the new state first, so a rejected txn leaves nothing half-applied
        self.cash, self.holdings = _apply(self.cash, self.holdings, txn)
        self.txns.append(txn)


def _apply(cash: Decimal, holdings: dict[str, Decimal], t: Txn) -> tuple[Decimal, dict[str, Decimal]]:
    cash = cash + t.cash_delta
    if cash < 0:
        raise LedgerError(f"day {t.day}: {t.kind} would make cash negative ({cash})")
    if t.symbol is None:
        return cash, holdings
    signed = t.units if t.kind == "buy" else -t.units
    qty = holdings.get(t.symbol, Decimal(0)) + signed
    if qty < 0:
        raise LedgerError(f"day {t.day}: selling {t.units} {t.symbol} but only {qty + t.units} held")
    holdings = dict(holdings)
    if qty == 0:
        holdings.pop(t.symbol, None)
    else:
        holdings[t.symbol] = qty
    return cash, holdings
