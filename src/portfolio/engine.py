"""Daily loop: flows -> strategy -> rebalancer -> compliance gate -> ledger."""
from dataclasses import dataclass, field
from decimal import Decimal

from . import compliance, rebalancer, strategy
from .ledger import Ledger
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


def run(clients: list[Client], path: MarketPath, active: bool = True) -> Result:
    """active=False is the buy-and-hold baseline: invest on day 0, then trade
    only to pay withdrawals, selling every holding pro rata."""
    ledgers = {c.id: Ledger(c.id, c.initial_cash) for c in clients}
    res = Result(ledgers, {c.id: [] for c in clients})
    res.market_breach_days = {c.id: 0 for c in clients}
    res.breach_days = {c.id: 0 for c in clients}

    risk_off = False
    for day, prices in enumerate(path.prices):
        seen = path.prices[: day + 1]  # the strategy never sees a later price
        risk_off = strategy.is_risk_off(seen, risk_off)
        vols = strategy.trailing_vols(seen, strategy.TILT_WINDOW)
        res.risk_off_days += risk_off
        res.risk_off_by_day.append(risk_off)
        res.breaches_by_day.append(0)
        for c in clients:
            _step(c, ledgers[c.id], day, prices, risk_off, vols, res, active)
    return res


def _step(
    c: Client,
    led: Ledger,
    day: int,
    prices: dict[str, Decimal],
    risk_off: bool,
    vols: dict[str, float] | None,
    res: Result,
    active: bool,
) -> None:
    flow = c.flows.get(day, Decimal(0))
    if flow > 0:
        led.deposit(day, flow)
    withdrawal = -flow if flow < 0 else Decimal(0)

    in_breach = bool(compliance.breaches(c.mandate, led.cash, led.holdings, prices))
    res.market_breach_days[c.id] += in_breach
    nav = led.value(prices)
    weights = {s: q * prices[s] / nav for s, q in led.holdings.items()} if nav > 0 else {}

    if active:
        target = strategy.targets(c.mandate, risk_off, vols)
        trade = day == 0 or rebalancer.needs_rebalance(weights, target, flow != 0, in_breach)
    else:
        # holding today's mix as the target turns a withdrawal into pro-rata sells
        target = strategy.targets(c.mandate, False) if day == 0 else weights
        trade = day == 0 or withdrawal > 0

    if trade:
        for order in rebalancer.plan(c.id, led.cash, led.holdings, prices, target, withdrawal):
            decision = compliance.check(c.mandate, led.cash, led.holdings, prices, order)
            if decision.approved:
                led.fill(day, order, prices[order.symbol], ASSET_BY_SYMBOL[order.symbol].cost_bps)
                res.approved_orders += 1
            else:
                res.rejections.append(Rejection(day, c.id, order.symbol, order.side.value, order.units, decision.reason))

    if withdrawal:
        paid = min(withdrawal, led.cash)
        if paid < withdrawal:
            res.failed_withdrawals.append((day, c.id, withdrawal - paid))
        if paid > 0:
            led.withdraw(day, paid)

    if compliance.breaches(c.mandate, led.cash, led.holdings, prices):
        res.breach_days[c.id] += 1
        res.breaches_by_day[day] += 1
    res.nav[c.id].append(led.value(prices))
