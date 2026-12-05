"""Independent auditor: checks a finished run from its transactions alone.

It shares no logic with the ledger or the compliance gate. It rebuilds every
account from its transaction list, re-prices every fee, and re-checks every
mandate limit at every day's close, using its own code. If the gate, the
ledger or the engine had a bug, the two would disagree, and this reports it.

The only things it takes from the rest of the system are data: the asset
table (fee rates, which assets are equity), the prices and the clients.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal

from .market import ASSET_BY_SYMBOL
from .models import MAX_RISK, Client

PAISA = Decimal("0.01")
EQUITY = {s for s, a in ASSET_BY_SYMBOL.items() if a.asset_class.value == "equity"}


@dataclass
class Audit:
    violations: list[str] = field(default_factory=list)  # anything that must never happen
    breach_days: dict[str, int] = field(default_factory=dict)  # over a limit at a day's close
    max_streak: dict[str, int] = field(default_factory=dict)
    nav: dict[str, list[Decimal]] = field(default_factory=dict)


def audit(
    clients: list[Client],
    prices: list[dict[str, Decimal]],
    txns: dict[str, list],
    slippage_bps: int = 0,
) -> Audit:
    out = Audit()
    for c in clients:
        _account(c, prices, txns[c.id], slippage_bps, out)
    return out


def _account(c: Client, prices, txns, slippage_bps, out: Audit) -> None:
    by_day = defaultdict(list)
    for t in txns:
        by_day[t.day].append(t)
    cash, held = Decimal(0), defaultdict[str, Decimal](Decimal)
    out.breach_days[c.id] = out.max_streak[c.id] = 0
    out.nav[c.id] = []
    streak = 0
    bad = out.violations.append

    for day, close in enumerate(prices):
        for t in by_day.pop(day, []):
            where = f"{c.id} day {day} {t.kind} {t.symbol or ''}".rstrip()
            if t.kind in ("buy", "sell"):
                if t.symbol not in ASSET_BY_SYMBOL:
                    bad(f"{where}: unknown asset")
                    continue
                if t.units <= 0 or t.units != t.units.quantize(Decimal("0.0001")):
                    bad(f"{where}: bad units {t.units}")
                if abs(t.price / close[t.symbol] - 1) * 10_000 > slippage_bps + Decimal("0.0001"):
                    bad(f"{where}: price {t.price} is off the market price {close[t.symbol]}")
                gross = (t.units * t.price).quantize(PAISA, ROUND_HALF_EVEN)
                fee = (gross * ASSET_BY_SYMBOL[t.symbol].cost_bps / 10_000).quantize(PAISA, ROUND_HALF_EVEN)
                expect = -(gross + fee) if t.kind == "buy" else gross - fee
                if t.fee != fee or t.cash_delta != expect:
                    bad(f"{where}: cash {t.cash_delta} fee {t.fee}, expected {expect} fee {fee}")
                if t.kind == "buy" and t.symbol in c.mandate.excluded:
                    bad(f"{where}: bought an excluded asset")
                if t.kind == "buy" and ASSET_BY_SYMBOL[t.symbol].risk > MAX_RISK[c.mandate.profile]:
                    bad(f"{where}: unsuitable buy for a {c.mandate.profile} client")
                held[t.symbol] += t.units if t.kind == "buy" else -t.units
                if held[t.symbol] < 0:
                    bad(f"{where}: short position {held[t.symbol]}")
            elif t.kind not in ("deposit", "withdraw"):
                bad(f"{where}: unknown transaction kind")
            cash += t.cash_delta
            if cash < 0:
                bad(f"{where}: cash went negative ({cash})")

        nav = cash + sum((q * close[s] for s, q in held.items()), Decimal(0))
        out.nav[c.id].append(nav)
        over = nav > 0 and _over_a_limit(c, cash, held, close, nav)
        streak = streak + 1 if over else 0
        out.breach_days[c.id] += over
        out.max_streak[c.id] = max(out.max_streak[c.id], streak)

    for day in by_day:
        bad(f"{c.id}: transaction on day {day}, after the last price")


def _over_a_limit(c: Client, cash, held, close, nav) -> bool:
    m = c.mandate
    value = {s: q * close[s] for s, q in held.items() if q > 0}
    if any(s in m.excluded for s in value):
        return True
    if any(v > m.max_weight * nav for v in value.values()):
        return True
    if sum((v for s, v in value.items() if s in EQUITY), Decimal(0)) > m.max_equity * nav:
        return True
    return cash < m.min_cash * nav
