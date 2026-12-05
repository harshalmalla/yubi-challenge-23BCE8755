"""Daily loop: flows -> strategy -> rebalancer -> compliance gate -> ledger."""
from dataclasses import dataclass, field
from decimal import Decimal

from . import compliance, rebalancer, strategy
from .ledger import Ledger, Side
from .market import ASSET_BY_SYMBOL, MarketPath
from .models import Client


@dataclass(frozen=True)
class Rejection:
    day: int
    account: str
    symbol: str
    side: str
    units: Decimal
    reason: str


@dataclass
class Result:
    ledgers: dict[str, Ledger]
    nav: dict[str, list[Decimal]]  # account -> NAV at end of each day
    rejections: list[Rejection] = field(default_factory=list)
    market_breach_days: dict[str, int] = field(default_factory=dict)  # over a limit before trading
    breach_days: dict[str, int] = field(default_factory=dict)  # still over a limit after trading
    failed_withdrawals: list[tuple[int, str, Decimal]] = field(default_factory=list)
    risk_off_days: int = 0
    approved_orders: int = 0
    risk_off_by_day: list[bool] = field(default_factory=list)
    breaches_by_day: list[int] = field(default_factory=list)  # accounts over a limit after trading
    max_breach_streak: dict[str, int] = field(default_factory=dict)  # longest run of breach-days


def run(
    clients: list[Client], path: MarketPath, active: bool = True, lag: int = 0, slippage_bps: int = 0
) -> Result:
    """active=False is the buy-and-hold baseline: invest on day 0, then trade
    only to pay withdrawals, selling every holding pro rata.

    lag=1 decides on yesterday's prices and trades at today's. slippage_bps
    makes buys fill that much above today's price and sells below it.
    """
    ledgers = {c.id: Ledger(c.id, c.initial_cash) for c in clients}
    res = Result(ledgers, {c.id: [] for c in clients})
    res.market_breach_days = {c.id: 0 for c in clients}
    res.breach_days = {c.id: 0 for c in clients}
    res.max_breach_streak = {c.id: 0 for c in clients}
    streak = {c.id: 0 for c in clients}

    risk_off = False
    for day, prices in enumerate(path.prices):
        known = max(day - lag, 0)
        seen = path.prices[: known + 1]  # the strategy never sees a later price
        risk_off = strategy.is_risk_off(seen, risk_off)
        vols = strategy.trailing_vols(seen, strategy.TILT_WINDOW)
        res.risk_off_days += risk_off
        res.risk_off_by_day.append(risk_off)
        res.breaches_by_day.append(0)
        for c in clients:
            breached = _step(c, ledgers[c.id], day, prices, seen[-1], risk_off, vols, res, active, slippage_bps)
            streak[c.id] = streak[c.id] + 1 if breached else 0
            res.max_breach_streak[c.id] = max(res.max_breach_streak[c.id], streak[c.id])
    return res


def _step(
    c: Client,
    led: Ledger,
    day: int,
    prices: dict[str, Decimal],
    known: dict[str, Decimal],
    risk_off: bool,
    vols: dict[str, float] | None,
    res: Result,
    active: bool,
    slippage_bps: int = 0,
) -> bool:
    """One account-day. Decisions use `known` prices; trades fill at `prices`
    plus slippage. Returns whether the account ends the day over a limit."""
    flow = c.flows.get(day, Decimal(0))
    if flow > 0:
        led.deposit(day, flow)
    withdrawal = -flow if flow < 0 else Decimal(0)

    res.market_breach_days[c.id] += bool(compliance.breaches(c.mandate, led.cash, led.holdings, prices))
    in_breach = bool(compliance.breaches(c.mandate, led.cash, led.holdings, known))
    nav = led.value(known)
    weights = {s: q * known[s] / nav for s, q in led.holdings.items()} if nav > 0 else {}

    if active:
        target = strategy.targets(c.mandate, risk_off, vols)
        trade = day == 0 or rebalancer.needs_rebalance(weights, target, flow != 0, in_breach)
    else:
        # holding today's mix as the target turns a withdrawal into pro-rata sells
        target = strategy.targets(c.mandate, False) if day == 0 else weights
        trade = day == 0 or withdrawal > 0

    if trade:
        slip = Decimal(slippage_bps) / 10_000
        # on a breach day no trade is too small: a sliver over a cap must still go
        min_trade = Decimal(0) if in_breach else rebalancer.MIN_TRADE
        for order in rebalancer.plan(c.id, led.cash, led.holdings, known, target, withdrawal, min_trade):
            sign = 1 if order.side is Side.BUY else -1
            quote = prices.get(order.symbol)  # an unknown symbol is the gate's to reject
            fill = None if quote is None else quote * (1 + sign * slip)
            decision = compliance.check(c.mandate, led.cash, led.holdings, prices, order, fill, withdrawal)
            if decision.approved:
                assert fill is not None  # the gate rejects unknown symbols
                led.fill(day, order, fill, ASSET_BY_SYMBOL[order.symbol].cost_bps)
                res.approved_orders += 1
            else:
                res.rejections.append(Rejection(day, c.id, order.symbol, order.side.value, order.units, decision.reason))

    if withdrawal:
        paid = min(withdrawal, led.cash)
        if paid < withdrawal:
            res.failed_withdrawals.append((day, c.id, withdrawal - paid))
        if paid > 0:
            led.withdraw(day, paid)

    breached = bool(compliance.breaches(c.mandate, led.cash, led.holdings, prices))
    if breached:
        res.breach_days[c.id] += 1
        res.breaches_by_day[day] += 1
    res.nav[c.id].append(led.value(prices))
    return breached
