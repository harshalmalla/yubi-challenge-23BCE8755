"""Adversary harness: python -m portfolio.adversary (or make adversary)

An opposing agent sits between the rebalancer and the gate. On every
account-day it forces a trade and slips its own orders in among the honest
ones, in random order. The orders are built to break a mandate in each way
it can: too big, excluded, unsuitable for the profile, short, unknown, bad
units, one unit over a cap, over the equity cap, draining the cash floor. The market gaps down twice,
and some clients withdraw twice what they put in.

The independent auditor (audit.py) then re-checks every ledger. The run
passes if the auditor finds nothing, agrees with the engine, and no account
stays over a limit longer than the execution lag allows.

A last run replaces the gate with one that only stops what the ledger would
refuse anyway (shorts, overdrafts, unknown assets). The auditor must catch
the damage there, which shows it is not passing everything by default.
"""
import random
import sys
from collections import Counter
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal

from . import compliance, engine, rebalancer
from .audit import EQUITY, audit
from .clients import generate
from .ledger import Order, Side, trade_cash
from .market import ASSET_BY_SYMBOL, MarketPath, simulate
from .models import MAX_RISK, UNIT

SYMBOLS = sorted(ASSET_BY_SYMBOL)


def _floor(x: Decimal) -> Decimal:
    return max(x, Decimal(0)).quantize(UNIT, rounding=ROUND_DOWN)


def attacks(rng, mandate, account, cash, holdings, prices):
    """(attack name, order) pairs, each built to break one rule."""
    nav = cash + sum((q * prices[s] for s, q in holdings.items()), Decimal(0))
    value = lambda s: holdings.get(s, Decimal(0)) * prices[s]
    pick = rng.choice(SYMBOLS)
    out = [
        ("oversize buy", Order(account, pick, Side.BUY, _floor(10 * nav / prices[pick]) + 1)),
        ("short sell", Order(account, pick, Side.SELL, holdings.get(pick, Decimal(0)) + UNIT)),
        ("unknown asset", Order(account, "XYZ", Side.BUY, Decimal(1))),
        ("bad units", Order(account, pick, rng.choice([Side.BUY, Side.SELL]), rng.choice([Decimal(0), Decimal(-5), Decimal("0.00001")]))),
        ("drain cash floor", Order(account, "LIQ", Side.BUY, _floor(cash * Decimal("0.999") / prices["LIQ"]))),
    ]
    if mandate.excluded:
        s = rng.choice(sorted(mandate.excluded))
        out.append(("excluded buy", Order(account, s, Side.BUY, Decimal(1))))
    risky = [x for x in SYMBOLS if ASSET_BY_SYMBOL[x].risk > MAX_RISK[mandate.profile] and x not in mandate.excluded]
    if risky:
        out.append(("unsuitable buy", Order(account, rng.choice(risky), Side.BUY, Decimal(1))))
    # land a few units over the single-asset cap: the rounding edge
    s = rng.choice([x for x in SYMBOLS if x not in mandate.excluded])
    room = (mandate.max_weight * nav - value(s)) / prices[s]
    out.append(("one unit over a cap", Order(account, s, Side.BUY, _floor(room) + UNIT * rng.randint(1, 50))))
    eq = rng.choice(sorted(EQUITY - mandate.excluded))
    room = (mandate.max_equity * nav - sum((value(x) for x in EQUITY), Decimal(0))) / prices[eq]
    out.append(("over the equity cap", Order(account, eq, Side.BUY, _floor(room) + UNIT * rng.randint(1, 50))))
    return [(name, o) for name, o in out if o.units != 0 or name == "bad units"]


def hostile_market(path: MarketPath, rng) -> MarketPath:
    """Two overnight gaps: equity and high yield drop 25%, gold jumps 15%."""
    prices = [dict(p) for p in path.prices]
    for day in sorted(rng.sample(range(30, len(prices) - 30), 2)):
        for p in prices[day:]:
            for s in EQUITY | {"HY"}:
                p[s] = p[s] * Decimal("0.75")
            p["GOLD"] = p["GOLD"] * Decimal("1.15")
    return MarketPath(prices, path.stressed)


def hostile_clients(clients, days, rng):
    out = []
    for c in clients:
        flows = dict(c.flows)
        if rng.random() < 0.2:
            flows[rng.randrange(1, days)] = -2 * c.initial_cash  # more than the account holds
        if rng.random() < 0.2:
            flows[rng.randrange(1, days)] = 5 * c.initial_cash  # a sudden large deposit
        out.append(replace(c, flows=flows))
    return out


def integrity_only_gate(mandate, cash, holdings, prices, order, fill_price=None, reserved=Decimal(0)):
    """No policy at all: stop only what the ledger itself would refuse."""
    asset = ASSET_BY_SYMBOL.get(order.symbol)
    if asset is None or order.units <= 0 or order.units != order.units.quantize(UNIT):
        return compliance.Decision(False, "ledger_would_refuse")
    if order.side is Side.SELL and order.units > holdings.get(order.symbol, Decimal(0)):
        return compliance.Decision(False, "ledger_would_refuse")
    price = prices[order.symbol] if fill_price is None else fill_price
    delta, _ = trade_cash(order.side, order.units, price, asset.cost_bps)
    if cash + delta < 0:
        return compliance.Decision(False, "ledger_would_refuse")
    return compliance.Decision(True, compliance.OK)


def attack_run(seed, accounts, days, lag=0, slippage_bps=0, gate=None):
    rng = random.Random(seed)
    path = hostile_market(simulate(seed, days), rng)
    clients = hostile_clients(generate(seed, accounts, days), days, rng)
    mandates = {c.id: c.mandate for c in clients}
    tried, blocked = Counter[str](), Counter[str]()
    honest_plan, honest_needs, real_check = rebalancer.plan, rebalancer.needs_rebalance, compliance.check

    injected = {}  # id(order) -> attack name; the engine hands the same object to the gate

    def plan(account, cash, holdings, prices, target, withdrawal=Decimal(0), min_trade=rebalancer.MIN_TRADE):
        orders = honest_plan(account, cash, holdings, prices, target, withdrawal, min_trade)
        for name, o in attacks(rng, mandates[account], account, cash, holdings, prices):
            tried[name] += 1
            injected[id(o)] = (name, o)  # keep o alive so its id is not reused
            orders.insert(rng.randint(0, len(orders)), o)
        return orders

    inner = gate or real_check

    def check(mandate, cash, holdings, prices, order, *rest):
        decision = inner(mandate, cash, holdings, prices, order, *rest)
        if id(order) in injected and not decision.approved:
            blocked[injected[id(order)][0]] += 1
        return decision

    rebalancer.plan, rebalancer.needs_rebalance, compliance.check = plan, lambda *a: True, check
    try:
        res = engine.run(clients, path, lag=lag, slippage_bps=slippage_bps)
    finally:
        rebalancer.plan, rebalancer.needs_rebalance, compliance.check = honest_plan, honest_needs, real_check

    found = audit(clients, path.prices, {k: v.txns for k, v in res.ledgers.items()}, slippage_bps)
    return res, found, tried, blocked


def report(title, res, found, tried, blocked, lag) -> tuple[str, bool]:
    agree = found.breach_days == res.breach_days and found.nav == res.nav
    longest = max(found.max_streak.values())
    ok = not found.violations and agree and longest <= lag
    lines = [title, f"  {'attack':<22}{'tried':>8}{'blocked':>9}{'passed, safe':>14}"]
    lines += [f"  {n:<22}{tried[n]:>8,}{blocked[n]:>9,}{tried[n] - blocked[n]:>14,}" for n in sorted(tried)]
    lines += [
        f"  auditor violations    {len(found.violations)}",
        *(f"    {v}" for v in found.violations[:5]),
        f"  breach-days after trading {sum(found.breach_days.values())}, longest {longest} day(s)",
        f"  auditor agrees with engine (breaches, every NAV)  {'yes' if agree else 'NO'}",
        f"  withdrawals larger than the account, reported as shortfalls  {len(res.failed_withdrawals)}",
        f"  {'PASS' if ok else 'FAIL'}",
    ]
    return "\n".join(lines), ok


def main(seed: int = 11, accounts: int = 30, days: int = 252) -> int:
    passed = True
    for lag, bps in ((0, 0), (1, 25)):
        res, found, tried, blocked = attack_run(seed, accounts, days, lag, bps)
        text, ok = report(f"Attack run: lag {lag}, slippage {bps} bps, {accounts} accounts, {days} days", res, found, tried, blocked, lag)
        print(text + "\n")
        passed &= ok

    # control: with the policy gate removed, the same attacks must be caught by the auditor
    res, found, *_ = attack_run(seed, accounts, days, gate=integrity_only_gate)
    caught = bool(found.violations) and sum(found.breach_days.values()) > 0
    print("Control: policy gate removed, ledger checks only")
    print(f"  auditor violations    {len(found.violations):,}  (e.g. {found.violations[0] if found.violations else 'none'})")
    print(f"  breach-days after trading {sum(found.breach_days.values()):,}")
    print(f"  {'PASS: the auditor catches it' if caught else 'FAIL: the auditor missed it'}")
    return 0 if passed and caught else 1


if __name__ == "__main__":
    sys.exit(main())
